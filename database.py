import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from fastapi import HTTPException

import security

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
BACKUP_DIR = BASE_DIR / "backups"
DB_PATH = DATA_DIR / "zyerp.db"

DATA_DIR.mkdir(exist_ok=True)
BACKUP_DIR.mkdir(exist_ok=True)

DEFAULT_VARIETIES = [
    ("稻花香2号", 0.55),
    ("中科发五水稻", 0.58),
    ("香7", 0.56),
    ("绥粳18", 0.62),
]

DEFAULT_STANDARDS = [
    ("GB/T19266-2024", "优质一等"),
    ("GB/T1354-2018", "一级"),
]

FIXED_SAMPLING_QTY = "2kg"


def guess_standard_basis(name):
    """兼容旧的无年份标准号，统一转换为完整执行标准。"""
    text = (name or "").strip().upper()
    if text in ("GB/T19266", "GB/T 19266"):
        return "GB/T19266-2024"
    if text in ("GB/T1354", "GB/T 1354"):
        return "GB/T1354-2018"
    return (name or "").strip()


def standard_full_name(standard, basis=""):
    """执行标准统一显示带年份的完整标准号。"""
    text = (standard or "").strip()
    norm = text.upper().replace(" ", "")
    if "19266" in norm:
        return "GB/T19266-2024"
    if "1354" in norm:
        return "GB/T1354-2018"
    basis_text = (basis or "").strip()
    if basis_text:
        return basis_text
    return guess_standard_basis(text)


def default_quality_grade_for_standard(name):
    """执行标准对应的默认质量等级。"""
    text = (name or "").strip().upper().replace(" ", "")
    if "19266" in text:
        return "优质一等"
    if "1354" in text:
        return "一级"
    return ""


def canonical_standard_name(conn, name):
    """把用户传入的旧标准号或别名归一到 standards 表中维护的完整执行标准。"""
    text = (name or "").strip()
    if not text:
        return ""
    try:
        row = conn.execute("SELECT name FROM standards WHERE name=?", (text,)).fetchone()
        if row is not None:
            return row["name"]
        full = standard_full_name(text)
        row = conn.execute("SELECT name FROM standards WHERE name=?", (full,)).fetchone()
        if row is not None:
            return row["name"]
        norm = text.upper().replace(" ", "")
        for item in conn.execute("SELECT name FROM standards ORDER BY id").fetchall():
            row_name = (item["name"] or "").strip()
            row_norm = row_name.upper().replace(" ", "")
            if "19266" in norm and "19266" in row_norm:
                return row_name
            if "1354" in norm and "1354" in row_norm:
                return row_name
    except sqlite3.OperationalError:
        pass
    return standard_full_name(text)


def standard_basis(conn, name):
    """执行标准统一以 standards 表的完整标准号为准。"""
    if conn is not None:
        return canonical_standard_name(conn, name)
    return standard_full_name(name)


def standard_quality_grade(conn, name, fallback=""):
    """质量等级统一读取 standards 表；未维护时回退到默认映射。"""
    canonical = canonical_standard_name(conn, name)
    row = conn.execute(
        "SELECT quality_grade FROM standards WHERE name=?", (canonical,)
    ).fetchone()
    if row is not None and (row["quality_grade"] or "").strip():
        return row["quality_grade"].strip()
    return (fallback or "").strip() or default_quality_grade_for_standard(canonical)


def ensure_standard_exists(conn, name):
    canonical = canonical_standard_name(conn, name)
    row = conn.execute("SELECT id FROM standards WHERE name=?", (canonical,)).fetchone()
    if row is None:
        raise HTTPException(status_code=400, detail="执行标准不存在，请先在系统管理维护执行标准")
    return row["id"]


def _ensure_standards(conn):
    """首次升级时初始化执行标准库，并把已有数据里出现过的标准补录进来。"""
    count = conn.execute("SELECT COUNT(*) AS c FROM standards").fetchone()["c"]
    now = now_str()
    if count == 0:
        for name, quality_grade in DEFAULT_STANDARDS:
            conn.execute(
                "INSERT OR IGNORE INTO standards(name, basis, quality_grade, created_at) VALUES (?, ?, ?, ?)",
                (name, name, quality_grade, now),
            )
    existing = {
        r["name"] for r in conn.execute("SELECT name FROM standards").fetchall()
    }
    tables = [
        "products",
        "production_records",
        "finished_lots",
        "inspection_reports",
        "order_items",
        "sales_records",
    ]
    for table in tables:
        try:
            rows = conn.execute(
                "SELECT DISTINCT standard FROM %s WHERE TRIM(COALESCE(standard, '')) <> ''" % table
            ).fetchall()
        except sqlite3.OperationalError:
            rows = []
        for row in rows:
            raw = (row["standard"] or "").strip()
            name = standard_full_name(raw)
            if name and name not in existing:
                conn.execute(
                    "INSERT INTO standards(name, basis, quality_grade, created_at) VALUES (?, ?, ?, ?)",
                    (name, name, default_quality_grade_for_standard(name), now),
                )
                existing.add(name)


def _unify_stands_and_grades(conn):
    """把历史无年份标准号升级为完整标准号，并统一由 standards 表维护质量等级。"""
    rows = conn.execute("SELECT * FROM standards ORDER BY id").fetchall()
    if not rows:
        return
    grade_col = "quality_grade" in _table_columns(conn, "standards")
    entries = []
    merged_grades = {}
    for row in rows:
        old_name = (row["name"] or "").strip()
        if not old_name:
            continue
        basis = (row["basis"] or "").strip()
        new_name = standard_full_name(old_name, basis)
        existing_grade = (row["quality_grade"] or "").strip() if grade_col else ""
        grade = existing_grade or default_quality_grade_for_standard(new_name)
        entries.append((row["id"], old_name, new_name, grade))
        if grade and not merged_grades.get(new_name):
            merged_grades[new_name] = grade

    keepers = {}
    for row_id, old_name, new_name, grade in entries:
        if new_name not in keepers or old_name == new_name:
            keepers[new_name] = row_id
        elif keepers[new_name] is not None:
            keep_row_id = keepers[new_name]
            # 保留质量等级非空的记录作为主记录
            keep_entry = [e for e in entries if e[0] == keep_row_id][0]
            if not keep_entry[3] and grade:
                keepers[new_name] = row_id

    all_tables = [
        "products",
        "production_records",
        "finished_lots",
        "inspection_reports",
        "order_items",
        "sales_records",
    ]
    for row_id, old_name, new_name, grade in entries:
        if old_name != new_name:
            for table in all_tables:
                conn.execute(
                    "UPDATE %s SET standard=? WHERE standard=?" % table, (new_name, old_name)
                )
    for new_name in keepers:
        grade = merged_grades.get(new_name, "")
        conn.execute(
            "UPDATE inspection_reports SET inspection_basis=? WHERE standard=?", (new_name, new_name)
        )
        if grade:
            for table in ("products", "production_records", "finished_lots", "inspection_reports"):
                conn.execute(
                    "UPDATE %s SET quality_grade=? WHERE standard=?" % table, (grade, new_name)
                )

    keep_ids = set(keepers.values())
    for row_id, _, _, _ in entries:
        if row_id not in keep_ids:
            conn.execute("DELETE FROM standards WHERE id=?", (row_id,))
    for new_name, row_id in keepers.items():
        grade = merged_grades.get(new_name, "")
        conn.execute(
            "UPDATE standards SET name=?, basis=?, quality_grade=? WHERE id=?",
            (new_name, new_name, grade, row_id),
        )


# 系统配置字段唯一维护位置：key、界面显示名、默认值。
# 默认值为 None 表示首次建库不预置该键，仅在用户保存后写入数据库。
SETTINGS_FIELDS = [
    ("company_name", "公司名称", "五常市志盈米业有限公司"),
    ("default_quality_manager", "默认质量负责人", "许国庆"),
    ("default_buyer", "默认采购员", "李明"),
    ("default_handler", "默认经手人", "许国庆"),
    ("default_keeper", "默认保管员", "李顺志"),
    ("inspection_verifier", "进货查验验证人员", "许国庆"),
    ("inspection_inspector", "检验人员", "李顺志"),
    ("inspection_approver", "出厂检验批准人", "许国庆"),
    ("default_sampling_place", "默认抽样地点", "成品库"),
    ("retention_sampler", "留样人（产品留样台账）", None),
    ("retention_keeper", "保管人（产品留样台账）", None),
    ("stock_warn_raw_tons", "原粮预警阈值（吨，空为不启用）", ""),
    ("stock_warn_finished_tons", "成品预警阈值（吨，空为不启用）", ""),
]
SETTINGS_EDITABLE_KEYS = tuple(item[0] for item in SETTINGS_FIELDS)
SETTINGS_DEFAULTS = {
    key: default for key, _label, default in SETTINGS_FIELDS if default is not None
}
DEFAULT_SETTINGS = dict(SETTINGS_DEFAULTS)


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today_str():
    return datetime.now().strftime("%Y-%m-%d")


def connect():
    conn = sqlite3.connect(str(DB_PATH), timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def tx():
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL DEFAULT '',
    salt TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS operation_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    user_id INTEGER,
    username TEXT,
    role TEXT,
    action TEXT NOT NULL,
    detail TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS raw_varieties (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    yield_rate REAL NOT NULL,
    active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS standards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    basis TEXT NOT NULL DEFAULT '',
    quality_grade TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    spec_kg REAL NOT NULL,
    standard TEXT NOT NULL DEFAULT 'GB/T1354-2018',
    eagle_mark INTEGER NOT NULL DEFAULT 0,
    quality_grade TEXT NOT NULL DEFAULT '优质一等',
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    UNIQUE(name, spec_kg)
);

CREATE TABLE IF NOT EXISTS customers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    sales_region TEXT NOT NULL,
    contact TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    remark TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    UNIQUE(sales_region, name)
);

CREATE TABLE IF NOT EXISTS raw_lots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    variety_id INTEGER NOT NULL REFERENCES raw_varieties(id),
    batch_date TEXT NOT NULL,
    batch_no TEXT NOT NULL UNIQUE,
    qty_in REAL NOT NULL DEFAULT 0,
    qty_used REAL NOT NULL DEFAULT 0,
    qty_scrapped REAL NOT NULL DEFAULT 0,
    qty_remaining REAL NOT NULL DEFAULT 0,
    total_cost REAL NOT NULL DEFAULT 0,
    avg_price REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    UNIQUE(variety_id, batch_date)
);

CREATE TABLE IF NOT EXISTS raw_scrap_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    raw_lot_id INTEGER NOT NULL REFERENCES raw_lots(id),
    qty REAL NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT '有效',
    created_by INTEGER,
    created_by_name TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    reverted_by INTEGER,
    reverted_by_name TEXT NOT NULL DEFAULT '',
    reverted_at TEXT NOT NULL DEFAULT '',
    revert_reason TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS weigh_tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_no TEXT NOT NULL UNIQUE,
    inbound_date TEXT NOT NULL,
    variety_id INTEGER NOT NULL,
    farmer_name TEXT NOT NULL,
    id_card TEXT,
    phone TEXT,
    address TEXT,
    gross_weight REAL NOT NULL,
    tare_weight REAL NOT NULL,
    net_weight REAL NOT NULL,
    unit_price REAL NOT NULL,
    amount REAL NOT NULL,
    manager TEXT,
    handler TEXT,
    buyer TEXT,
    remark TEXT,
    raw_lot_id INTEGER,
    split_group TEXT,
    split_car_no INTEGER,
    split_car_total INTEGER,
    voided INTEGER NOT NULL DEFAULT 0,
    void_reason TEXT NOT NULL DEFAULT '',
    voided_at TEXT NOT NULL DEFAULT '',
    voided_by_name TEXT NOT NULL DEFAULT '',
    created_by INTEGER,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS raw_inspection_results (
    weigh_ticket_id INTEGER PRIMARY KEY REFERENCES weigh_tickets(id) ON DELETE CASCADE,
    appearance TEXT NOT NULL DEFAULT '正常',
    impurity REAL NOT NULL DEFAULT 0,
    moisture REAL NOT NULL DEFAULT 0,
    brown_rice_rate REAL NOT NULL DEFAULT 0,
    head_rice_rate REAL NOT NULL DEFAULT 0,
    yellow_kernel REAL NOT NULL DEFAULT 0,
    mixed_rate REAL NOT NULL DEFAULT 0,
    outer_brown REAL NOT NULL DEFAULT 0,
    result TEXT NOT NULL DEFAULT '合格',
    conclusion TEXT NOT NULL DEFAULT '',
    created_by INTEGER,
    created_by_name TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS production_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    seq INTEGER NOT NULL,
    batch_no TEXT NOT NULL UNIQUE,
    production_date TEXT NOT NULL,
    product_id INTEGER NOT NULL,
    product_name TEXT NOT NULL,
    spec_kg REAL NOT NULL,
    standard TEXT NOT NULL,
    eagle_mark INTEGER NOT NULL DEFAULT 0,
    quality_grade TEXT NOT NULL,
    finished_tons REAL NOT NULL,
    quality_manager TEXT,
    remark TEXT,
    business_status TEXT NOT NULL DEFAULT '正常',
    status_reason TEXT NOT NULL DEFAULT '',
    status_at TEXT NOT NULL DEFAULT '',
    status_by_name TEXT NOT NULL DEFAULT '',
    created_by INTEGER,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS production_raw_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    production_id INTEGER NOT NULL REFERENCES production_records(id) ON DELETE CASCADE,
    line_no INTEGER NOT NULL,
    usage_group INTEGER NOT NULL DEFAULT 1,
    raw_variety_id INTEGER NOT NULL,
    raw_variety_name TEXT NOT NULL,
    yield_rate REAL NOT NULL,
    raw_lot_id INTEGER NOT NULL,
    raw_batch_date TEXT,
    raw_batch_no TEXT,
    ratio_percent REAL,
    input_qty REAL NOT NULL,
    raw_used_tons REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS finished_lots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    production_id INTEGER NOT NULL,
    product_id INTEGER NOT NULL,
    product_name TEXT NOT NULL,
    spec_kg REAL NOT NULL,
    batch_no TEXT NOT NULL UNIQUE,
    production_date TEXT NOT NULL,
    standard TEXT NOT NULL,
    eagle_mark INTEGER NOT NULL DEFAULT 0,
    quality_grade TEXT NOT NULL,
    qty_in REAL NOT NULL,
    qty_remaining REAL NOT NULL,
    inspection_status TEXT NOT NULL DEFAULT '待检',
    latest_report_id INTEGER,
    lot_status TEXT NOT NULL DEFAULT '正常',
    status_reason TEXT NOT NULL DEFAULT '',
    status_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_no TEXT NOT NULL UNIQUE,
    sales_region TEXT NOT NULL,
    customer_name TEXT NOT NULL,
    contact TEXT,
    phone TEXT,
    order_date TEXT NOT NULL,
    handler TEXT,
    keeper TEXT,
    remark TEXT,
    total_weight REAL NOT NULL DEFAULT 0,
    total_amount REAL NOT NULL DEFAULT 0,
    voided INTEGER NOT NULL DEFAULT 0,
    void_reason TEXT NOT NULL DEFAULT '',
    voided_at TEXT NOT NULL DEFAULT '',
    voided_by_name TEXT NOT NULL DEFAULT '',
    created_by INTEGER,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS order_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    product_id INTEGER,
    product_name TEXT NOT NULL,
    finished_lot_id INTEGER NOT NULL,
    batch_no TEXT NOT NULL,
    spec_jin REAL NOT NULL,
    bags REAL NOT NULL,
    unit_price REAL NOT NULL,
    weight_tons REAL NOT NULL,
    amount REAL NOT NULL,
    standard TEXT NOT NULL,
    eagle_mark INTEGER NOT NULL DEFAULT 0,
    inspection_report_id INTEGER,
    remark TEXT
);

CREATE TABLE IF NOT EXISTS sales_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    seq INTEGER NOT NULL,
    order_id INTEGER NOT NULL,
    order_no TEXT NOT NULL,
    product_name TEXT NOT NULL,
    batch_no TEXT,
    eagle_mark TEXT NOT NULL,
    standard TEXT NOT NULL,
    spec_jin REAL NOT NULL,
    bags REAL NOT NULL,
    sales_region TEXT NOT NULL,
    customer_name TEXT NOT NULL,
    address TEXT,
    contact TEXT,
    phone TEXT,
    finished_lot_id INTEGER,
    inspection_report_id INTEGER,
    remark TEXT,
    voided INTEGER NOT NULL DEFAULT 0,
    void_reason TEXT NOT NULL DEFAULT '',
    voided_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scrap_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_type TEXT NOT NULL,
    action TEXT NOT NULL DEFAULT 'scrap',
    target_id INTEGER NOT NULL,
    frozen_qty REAL NOT NULL DEFAULT 0,
    target_no TEXT NOT NULL DEFAULT '',
    target_summary TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    applicant_id INTEGER NOT NULL,
    applicant_name TEXT NOT NULL DEFAULT '',
    applicant_username TEXT NOT NULL DEFAULT '',
    applicant_role TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT '待审批',
    reviewer_id INTEGER,
    reviewer_name TEXT NOT NULL DEFAULT '',
    review_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    reviewed_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS stock_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    item_type TEXT NOT NULL,
    item_id INTEGER,
    item_name TEXT NOT NULL,
    batch_no TEXT,
    change_type TEXT NOT NULL,
    direction TEXT NOT NULL,
    qty REAL NOT NULL,
    source_type TEXT,
    source_id INTEGER,
    source_no TEXT,
    operator TEXT,
    remark TEXT,
    reversal_of_id INTEGER
);

CREATE TABLE IF NOT EXISTS inspection_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_no TEXT NOT NULL UNIQUE,
    finished_lot_id INTEGER NOT NULL,
    production_id INTEGER NOT NULL,
    product_id INTEGER NOT NULL,
    product_name TEXT NOT NULL,
    spec_kg REAL NOT NULL,
    batch_no TEXT NOT NULL,
    production_date TEXT NOT NULL,
    standard TEXT NOT NULL DEFAULT '',
    quality_grade TEXT NOT NULL DEFAULT '',
    inspection_category TEXT NOT NULL DEFAULT '出厂检验',
    sampling_method TEXT NOT NULL DEFAULT '随机',
    sampler TEXT NOT NULL DEFAULT '',
    sampling_place TEXT NOT NULL DEFAULT '成品库',
    sampling_date TEXT NOT NULL DEFAULT '',
    sampling_qty TEXT NOT NULL DEFAULT '',
    sampling_base TEXT NOT NULL DEFAULT '',
    inspector TEXT NOT NULL DEFAULT '',
    inspection_basis TEXT NOT NULL DEFAULT '',
    conclusion TEXT NOT NULL DEFAULT '',
    report_status TEXT NOT NULL DEFAULT '草稿',
    result TEXT NOT NULL DEFAULT '待定',
    approver TEXT NOT NULL DEFAULT '',
    issue_date TEXT NOT NULL DEFAULT '',
    void_reason TEXT NOT NULL DEFAULT '',
    voided_at TEXT NOT NULL DEFAULT '',
    voided_by_name TEXT NOT NULL DEFAULT '',
    created_by INTEGER,
    created_by_name TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS inspection_report_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id INTEGER NOT NULL REFERENCES inspection_reports(id) ON DELETE CASCADE,
    line_no INTEGER NOT NULL,
    item_name TEXT NOT NULL,
    unit TEXT NOT NULL DEFAULT '',
    requirement TEXT NOT NULL DEFAULT '',
    measured_value TEXT NOT NULL DEFAULT '',
    conclusion TEXT NOT NULL DEFAULT ''
);
"""


def _table_columns(conn, table):
    return {r["name"] for r in conn.execute("PRAGMA table_info(%s)" % table).fetchall()}


def _migrate(conn):
    """老库平滑迁移：缺列则 ALTER，建索引，回填历史数据，幂等可重复执行。"""
    cols = _table_columns(conn, "standards")
    if "quality_grade" not in cols:
        conn.execute("ALTER TABLE standards ADD COLUMN quality_grade TEXT NOT NULL DEFAULT ''")

    cols = _table_columns(conn, "finished_lots")
    if "inspection_status" not in cols:
        conn.execute("ALTER TABLE finished_lots ADD COLUMN inspection_status TEXT NOT NULL DEFAULT '待检'")
    if "latest_report_id" not in cols:
        conn.execute("ALTER TABLE finished_lots ADD COLUMN latest_report_id INTEGER")

    cols = _table_columns(conn, "weigh_tickets")
    if "split_group" not in cols:
        conn.execute("ALTER TABLE weigh_tickets ADD COLUMN split_group TEXT")
    if "split_car_no" not in cols:
        conn.execute("ALTER TABLE weigh_tickets ADD COLUMN split_car_no INTEGER")
    if "split_car_total" not in cols:
        conn.execute("ALTER TABLE weigh_tickets ADD COLUMN split_car_total INTEGER")

    cols = _table_columns(conn, "order_items")
    if "inspection_report_id" not in cols:
        conn.execute("ALTER TABLE order_items ADD COLUMN inspection_report_id INTEGER")

    cols = _table_columns(conn, "production_raw_usage")
    if "ratio_percent" not in cols:
        conn.execute("ALTER TABLE production_raw_usage ADD COLUMN ratio_percent REAL")
    if "usage_group" not in cols:
        conn.execute("ALTER TABLE production_raw_usage ADD COLUMN usage_group INTEGER NOT NULL DEFAULT 1")
        conn.execute("UPDATE production_raw_usage SET usage_group=line_no")

    cols = _table_columns(conn, "sales_records")
    if "finished_lot_id" not in cols:
        conn.execute("ALTER TABLE sales_records ADD COLUMN finished_lot_id INTEGER")
    if "inspection_report_id" not in cols:
        conn.execute("ALTER TABLE sales_records ADD COLUMN inspection_report_id INTEGER")
    if "voided" not in cols:
        conn.execute("ALTER TABLE sales_records ADD COLUMN voided INTEGER NOT NULL DEFAULT 0")
    if "void_reason" not in cols:
        conn.execute("ALTER TABLE sales_records ADD COLUMN void_reason TEXT NOT NULL DEFAULT ''")
    if "voided_at" not in cols:
        conn.execute("ALTER TABLE sales_records ADD COLUMN voided_at TEXT NOT NULL DEFAULT ''")

    cols = _table_columns(conn, "raw_lots")
    if "qty_scrapped" not in cols:
        conn.execute("ALTER TABLE raw_lots ADD COLUMN qty_scrapped REAL NOT NULL DEFAULT 0")

    cols = _table_columns(conn, "weigh_tickets")
    if "voided" not in cols:
        conn.execute("ALTER TABLE weigh_tickets ADD COLUMN voided INTEGER NOT NULL DEFAULT 0")
    if "void_reason" not in cols:
        conn.execute("ALTER TABLE weigh_tickets ADD COLUMN void_reason TEXT NOT NULL DEFAULT ''")
    if "voided_at" not in cols:
        conn.execute("ALTER TABLE weigh_tickets ADD COLUMN voided_at TEXT NOT NULL DEFAULT ''")
    if "voided_by_name" not in cols:
        conn.execute("ALTER TABLE weigh_tickets ADD COLUMN voided_by_name TEXT NOT NULL DEFAULT ''")

    cols = _table_columns(conn, "production_records")
    if "business_status" not in cols:
        conn.execute("ALTER TABLE production_records ADD COLUMN business_status TEXT NOT NULL DEFAULT '正常'")
    if "status_reason" not in cols:
        conn.execute("ALTER TABLE production_records ADD COLUMN status_reason TEXT NOT NULL DEFAULT ''")
    if "status_at" not in cols:
        conn.execute("ALTER TABLE production_records ADD COLUMN status_at TEXT NOT NULL DEFAULT ''")
    if "status_by_name" not in cols:
        conn.execute("ALTER TABLE production_records ADD COLUMN status_by_name TEXT NOT NULL DEFAULT ''")

    cols = _table_columns(conn, "finished_lots")
    if "lot_status" not in cols:
        conn.execute("ALTER TABLE finished_lots ADD COLUMN lot_status TEXT NOT NULL DEFAULT '正常'")
    if "status_reason" not in cols:
        conn.execute("ALTER TABLE finished_lots ADD COLUMN status_reason TEXT NOT NULL DEFAULT ''")
    if "status_at" not in cols:
        conn.execute("ALTER TABLE finished_lots ADD COLUMN status_at TEXT NOT NULL DEFAULT ''")

    cols = _table_columns(conn, "orders")
    if "voided" not in cols:
        conn.execute("ALTER TABLE orders ADD COLUMN voided INTEGER NOT NULL DEFAULT 0")
    if "void_reason" not in cols:
        conn.execute("ALTER TABLE orders ADD COLUMN void_reason TEXT NOT NULL DEFAULT ''")
    if "voided_at" not in cols:
        conn.execute("ALTER TABLE orders ADD COLUMN voided_at TEXT NOT NULL DEFAULT ''")
    if "voided_by_name" not in cols:
        conn.execute("ALTER TABLE orders ADD COLUMN voided_by_name TEXT NOT NULL DEFAULT ''")

    cols = _table_columns(conn, "stock_ledger")
    if "reversal_of_id" not in cols:
        conn.execute("ALTER TABLE stock_ledger ADD COLUMN reversal_of_id INTEGER")

    cols = _table_columns(conn, "inspection_reports")
    if "voided_at" not in cols:
        conn.execute("ALTER TABLE inspection_reports ADD COLUMN voided_at TEXT NOT NULL DEFAULT ''")
    if "voided_by_name" not in cols:
        conn.execute("ALTER TABLE inspection_reports ADD COLUMN voided_by_name TEXT NOT NULL DEFAULT ''")

    cols = _table_columns(conn, "scrap_requests")
    if "action" not in cols:
        conn.execute("ALTER TABLE scrap_requests ADD COLUMN action TEXT NOT NULL DEFAULT 'scrap'")
    if "frozen_qty" not in cols:
        conn.execute("ALTER TABLE scrap_requests ADD COLUMN frozen_qty REAL NOT NULL DEFAULT 0")

    indexes = [
        "CREATE INDEX IF NOT EXISTS idx_finished_lots_production ON finished_lots(production_id)",
        "CREATE INDEX IF NOT EXISTS idx_order_items_lot ON order_items(finished_lot_id)",
        "CREATE INDEX IF NOT EXISTS idx_order_items_report ON order_items(inspection_report_id)",
        "CREATE INDEX IF NOT EXISTS idx_sales_lot ON sales_records(finished_lot_id)",
        "CREATE INDEX IF NOT EXISTS idx_sales_report ON sales_records(inspection_report_id)",
        "CREATE INDEX IF NOT EXISTS idx_inspection_reports_lot ON inspection_reports(finished_lot_id)",
        "CREATE INDEX IF NOT EXISTS idx_inspection_report_items_report ON inspection_report_items(report_id)",
        "CREATE INDEX IF NOT EXISTS idx_raw_scrap_lot ON raw_scrap_records(raw_lot_id, status)",
        "CREATE INDEX IF NOT EXISTS idx_weigh_tickets_lot ON weigh_tickets(raw_lot_id)",
        "CREATE INDEX IF NOT EXISTS idx_weigh_tickets_split_group ON weigh_tickets(split_group)",
        "CREATE INDEX IF NOT EXISTS idx_orders_voided ON orders(voided)",
        "CREATE INDEX IF NOT EXISTS idx_sales_order ON sales_records(order_id)",
        "CREATE INDEX IF NOT EXISTS idx_scrap_requests_target ON scrap_requests(request_type, target_id, status)",
        "CREATE INDEX IF NOT EXISTS idx_scrap_requests_status ON scrap_requests(status)",
    ]
    for sql in indexes:
        conn.execute(sql)

    conn.execute(
        "UPDATE finished_lots SET inspection_status='待检' WHERE inspection_status IS NULL OR inspection_status=''"
    )
    rows = conn.execute(
        """SELECT fl.id AS lot_id,
                  (SELECT ir.id FROM inspection_reports ir
                   WHERE ir.finished_lot_id=fl.id AND ir.report_status='已签发'
                   ORDER BY ir.id DESC LIMIT 1) AS report_id,
                  (SELECT ir.result FROM inspection_reports ir
                   WHERE ir.finished_lot_id=fl.id AND ir.report_status='已签发'
                   ORDER BY ir.id DESC LIMIT 1) AS report_result
           FROM finished_lots fl WHERE fl.latest_report_id IS NULL"""
    ).fetchall()
    for row in rows:
        if row["report_id"]:
            conn.execute(
                "UPDATE finished_lots SET latest_report_id=?, inspection_status=? WHERE id=?",
                (row["report_id"], row["report_result"] or "待检", row["lot_id"]),
            )
    conn.execute(
        """UPDATE sales_records SET finished_lot_id=(
               SELECT oi.finished_lot_id FROM order_items oi
               WHERE oi.order_id=sales_records.order_id AND oi.batch_no=sales_records.batch_no
               LIMIT 1)
           WHERE finished_lot_id IS NULL"""
    )
    conn.execute(
        """UPDATE sales_records SET inspection_report_id=(
               SELECT fl.latest_report_id FROM finished_lots fl
               WHERE fl.id=sales_records.finished_lot_id)
           WHERE inspection_report_id IS NULL AND finished_lot_id IS NOT NULL"""
    )
    conn.execute(
        """UPDATE stock_ledger SET batch_no=(
               SELECT u.raw_batch_no FROM production_raw_usage u
               WHERE u.production_id=stock_ledger.source_id
                 AND u.raw_lot_id=stock_ledger.item_id LIMIT 1)
           WHERE source_type='production' AND change_type='生产领用'
             AND EXISTS (
                 SELECT 1 FROM production_raw_usage u
                 WHERE u.production_id=stock_ledger.source_id
                   AND u.raw_lot_id=stock_ledger.item_id
                   AND stock_ledger.batch_no=u.raw_batch_date)"""
    )


def init_db():
    conn = connect()
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA_SQL)
        _migrate(conn)
        _unify_stands_and_grades(conn)
        _ensure_standards(conn)

        for name, rate in DEFAULT_VARIETIES:
            row = conn.execute("SELECT id FROM raw_varieties WHERE name=?", (name,)).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO raw_varieties(name, yield_rate, active) VALUES (?, ?, 1)",
                    (name, rate),
                )
            # 品种已存在时不改 yield_rate，避免覆盖用户调整过的出米率

        for key, value in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)",
                (key, value),
            )

        user_count = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
        if user_count == 0:
            salt, password_hash = security.hash_password("admin123")
            conn.execute(
                """INSERT INTO users(username, display_name, salt, password_hash, role, enabled, created_at)
                   VALUES (?, ?, ?, ?, ?, 1, ?)""",
                ("admin", "管理员", salt, password_hash, "管理员", now_str()),
            )

        conn.commit()
    finally:
        conn.close()


# 定时自动备份命名：zyerp_YYYYMMDD_HHMMSS[.idx].db；pre_v2 等手动备份不在清理范围
BACKUP_NAME_RE = re.compile(r"^zyerp_\d{8}_\d{6}(?:_\d+)?\.db$")


def backup_database(keep=30, kind="auto"):
    """在线备份 SQLite 数据库到 backups 目录。

    kind=auto 使用定时备份命名并只保留最近 keep 份；
    manual/safety 使用独立前缀，不占用定时备份名额，也不触发自动清理。
    """
    BACKUP_DIR.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    prefix = {"auto": "zyerp", "manual": "zyerp_manual", "safety": "zyerp_safety"}.get(kind, "zyerp")
    dest = BACKUP_DIR / ("%s_%s.db" % (prefix, stamp))
    # 同一秒多次备份时避免覆盖
    idx = 1
    while dest.exists():
        dest = BACKUP_DIR / ("%s_%s_%d.db" % (prefix, stamp, idx))
        idx += 1
    src = connect()
    dst = sqlite3.connect(str(dest))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    if kind == "auto":
        files = sorted(
            (p for p in BACKUP_DIR.glob("zyerp_*.db") if BACKUP_NAME_RE.match(p.name)),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for old in files[keep:]:
            try:
                old.unlink()
            except OSError:
                pass
    return dest


def list_backups():
    """列出 backups 目录下所有 zyerp_*.db（含 pre_v2 手动备份），按时间倒序。"""
    BACKUP_DIR.mkdir(exist_ok=True)
    out = []
    for p in BACKUP_DIR.glob("zyerp_*.db"):
        st = p.stat()
        out.append(
            {
                "name": p.name,
                "size": st.st_size,
                "mtime": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                "ts": st.st_mtime,
            }
        )
    out.sort(key=lambda x: x["ts"], reverse=True)
    return out


def db_info():
    """当前数据库路径、大小、数据/备份目录与最近备份时间。"""
    backups = list_backups()
    return {
        "db_path": str(DB_PATH),
        "db_size": DB_PATH.stat().st_size if DB_PATH.exists() else 0,
        "data_dir": str(DATA_DIR),
        "backup_dir": str(BACKUP_DIR),
        "last_backup": backups[0]["mtime"] if backups else "",
    }


def restore_backup(filename):
    """先校验并做安全备份，再用 sqlite3 backup API 把指定备份覆盖写回当前库。

    恢复成功后清空会话表并执行迁移，保证旧会话失效、旧版本备份也能补齐新列。
    """
    if (
        not filename
        or "/" in filename
        or "\\" in filename
        or ".." in filename
        or filename != os.path.basename(filename)
        or not filename.lower().endswith(".db")
    ):
        raise HTTPException(status_code=400, detail="备份文件名不合法")
    src = BACKUP_DIR / filename
    if not src.exists():
        raise HTTPException(status_code=404, detail="备份文件不存在")
    check = None
    try:
        check = sqlite3.connect(str(src))
        integrity = check.execute("PRAGMA integrity_check").fetchone()
        if not integrity or str(integrity[0]).lower() != "ok":
            raise HTTPException(status_code=400, detail="备份文件完整性校验失败")
        tables = {r[0] for r in check.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "users" not in tables or "settings" not in tables:
            raise HTTPException(status_code=400, detail="不是有效的 ZYERP 备份文件")
    except sqlite3.DatabaseError:
        raise HTTPException(status_code=400, detail="备份文件不是有效的 SQLite 数据库")
    finally:
        if check is not None:
            check.close()
    safety = backup_database(kind="safety")
    if not src.exists():
        raise HTTPException(status_code=400, detail="备份文件在恢复前已不存在")
    sconn = sqlite3.connect(str(src))
    dconn = sqlite3.connect(str(DB_PATH))
    try:
        try:
            sconn.backup(dconn)
            try:
                dconn.execute("DELETE FROM sessions")
                dconn.commit()
            except sqlite3.OperationalError:
                pass
        except Exception:
            # 覆盖过程中失败时用安全备份回滚当前库，避免半恢复状态
            try:
                dconn.rollback()
            except sqlite3.Error:
                pass
            rconn = sqlite3.connect(str(safety))
            try:
                rconn.backup(dconn)
            finally:
                rconn.close()
            raise
    finally:
        dconn.close()
        sconn.close()
    init_db()
    return {"restored": filename, "safety_backup": safety.name}


def log_action(conn, user, action, detail="", ts=None):
    conn.execute(
        "INSERT INTO operation_logs(ts, user_id, username, role, action, detail) VALUES (?, ?, ?, ?, ?, ?)",
        (
            ts or now_str(),
            user["id"] if user else None,
            user["username"] if user else "system",
            user["role"] if user else "-",
            action,
            detail or "",
        ),
    )
