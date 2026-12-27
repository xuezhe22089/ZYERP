# -*- coding: utf-8 -*-
"""波次 0 基线测试 E：SQLite 并发 / 锁 / 回滚 / 备份恢复。

所有数据库与 HTTP 操作均在 tests/audit/harness.py 提供的临时副本中进行，
不触碰源码 data/、dist/、ZYERP_work/、e2e_work/。

运行：
    .\.venv38\Scripts\python.exe tests\audit\test_sqlite_concurrency.py
"""
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))

import harness  # noqa: E402

MARKER = "AGENT_E_JSON:"


# ---------------------------------------------------------------- 通用工具


def _fresh_work(prefix="zyerp_agentE_"):
    work = Path(tempfile.mkdtemp(prefix=prefix))
    harness.copy_project(work)
    return work


def _run_copy_script(work, script):
    proc = subprocess.run(
        [sys.executable, "-c", script, str(work)],
        cwd=str(work),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    stdout = proc.stdout.decode("utf-8", "replace")
    stderr = proc.stderr.decode("utf-8", "replace")
    if proc.returncode != 0:
        raise AssertionError(
            "子进程失败 rc=%s\nstdout:\n%s\nstderr:\n%s"
            % (proc.returncode, stdout, stderr)
        )
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            return json.loads(line[len(MARKER):])
    raise AssertionError(
        "子进程未输出结果标记 rc=%s\nstdout:\n%s\nstderr:\n%s"
        % (proc.returncode, stdout, stderr)
    )


def _today():
    return datetime.now().strftime("%Y-%m-%d")


def _db_path(work):
    return Path(work) / "data" / "zyerp.db"


def _db_query(work, sql, params=()):
    conn = sqlite3.connect(str(_db_path(work)), timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def _db_one(work, sql, params=()):
    rows = _db_query(work, sql, params)
    return rows[0] if rows else None


def _db_scalar(work, sql, params=()):
    row = _db_one(work, sql, params)
    if row is None:
        return None
    return list(row.values())[0]


SNAPSHOT_TABLES = [
    "users",
    "sessions",
    "settings",
    "raw_varieties",
    "products",
    "raw_lots",
    "raw_scrap_records",
    "weigh_tickets",
    "production_records",
    "production_raw_usage",
    "finished_lots",
    "orders",
    "order_items",
    "sales_records",
    "scrap_requests",
    "stock_ledger",
    "operation_logs",
    "inspection_reports",
]


def _db_snapshot(work):
    """关键表行数 + 原粮库存合计 + 流水合计，用于比较失败操作前后无半提交。"""
    snap = {}
    for table in SNAPSHOT_TABLES:
        snap["count:" + table] = int(
            _db_scalar(work, "SELECT COUNT(*) FROM %s" % table)
        )
    row = _db_one(
        work,
        """SELECT COALESCE(SUM(qty_in), 0) AS qty_in,
                  COALESCE(SUM(qty_used), 0) AS qty_used,
                  COALESCE(SUM(qty_scrapped), 0) AS qty_scrapped,
                  COALESCE(SUM(qty_remaining), 0) AS qty_remaining,
                  COALESCE(SUM(total_cost), 0) AS total_cost
           FROM raw_lots""",
    )
    snap["raw_lots_sums"] = [
        round(float(row["qty_in"]), 3),
        round(float(row["qty_used"]), 3),
        round(float(row["qty_scrapped"]), 3),
        round(float(row["qty_remaining"]), 3),
        round(float(row["total_cost"]), 3),
    ]
    ledger = _db_one(
        work,
        "SELECT COUNT(*) AS c, COALESCE(SUM(qty), 0) AS s FROM stock_ledger",
    )
    snap["stock_ledger"] = [int(ledger["c"]), round(float(ledger["s"]), 3)]
    return snap


def _first_variety_id(admin):
    status, _headers, body = admin.get("/api/raw-varieties")
    assert status == 200, "GET /api/raw-varieties status=%s body=%r" % (status, body)
    assert isinstance(body, list) and body, "原粮品种为空: %r" % (body,)
    return int(body[0]["id"])


def _create_raw_inbound(admin, variety_id, farmer="并发测试农户", gross=48.0, tare=10.0, unit_price=2.0):
    payload = {
        "inbound_date": _today(),
        "variety_id": variety_id,
        "farmer_name": farmer,
        "gross_weight": gross,
        "tare_weight": tare,
        "unit_price": unit_price,
    }
    status, _headers, body = admin.post("/api/raw/inbound", payload)
    assert status == 200, "创建原粮入库失败 status=%s body=%r" % (status, body)
    assert isinstance(body, dict) and body.get("ok") is True, "入库响应异常: %r" % (body,)
    return body


def _make_client(app, username=None, password=None):
    client = app.client()
    if username is None:
        status, _headers, body = client.login()
    else:
        status, _headers, body = client.login(username, password)
    assert status == 200, "登录 %s 失败 status=%s body=%r" % (
        username or harness.ADMIN_USERNAME, status, body
    )
    return client


def _concurrent_post(clients, path, payload):
    """多个独立 Client 用 Barrier 同时 POST 同一路径，返回各自 (status, headers, body)。"""
    n = len(clients)
    barrier = threading.Barrier(n)
    results = [None] * n

    def worker(idx):
        try:
            barrier.wait(timeout=20)
            results[idx] = clients[idx].post(path, payload, timeout=60)
        except Exception as exc:  # 客户端异常也记录下来，交给断言判断
            results[idx] = (None, {}, "%s: %s" % (type(exc).__name__, exc))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(90)
    return results


def _assert_one_success_one_client_error(results, label):
    statuses = [r[0] for r in results]
    ok = [s for s in statuses if s == 200]
    assert len(ok) == 1, "%s 应恰好一个成功，实际状态: %r" % (label, statuses)
    assert all(s in (200, 400) for s in statuses), (
        "%s 出现非预期状态（成功 200 / 业务拒绝 400）: %r" % (label, statuses)
    )


# ---------------------------------------------------------------- 1. 连接与事务


CONNECTION_TX_SCRIPT = r"""
import inspect, json, sqlite3, sys
sys.path.insert(0, sys.argv[1])
import database

database.init_db()

def query(sql, params=()):
    c = sqlite3.connect(str(database.DB_PATH), timeout=10)
    c.row_factory = sqlite3.Row
    try:
        return c.execute(sql, params).fetchall()
    finally:
        c.close()

def scalar(sql, params=()):
    rows = query(sql, params)
    return list(rows[0])[0] if rows else None

# 新连接 PRAGMA
conn = database.connect()
try:
    journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    foreign_keys = conn.execute("PRAGMA foreign_keys").fetchone()[0]
finally:
    conn.close()

raw_conn = sqlite3.connect(str(database.DB_PATH))
try:
    raw_foreign_keys = raw_conn.execute("PRAGMA foreign_keys").fetchone()[0]
finally:
    raw_conn.close()

tx_source = inspect.getsource(database.tx)

# 准备探针表
setup = database.connect()
try:
    setup.execute("CREATE TABLE IF NOT EXISTS tx_probe (id INTEGER PRIMARY KEY AUTOINCREMENT, val TEXT NOT NULL)")
    setup.commit()
finally:
    setup.close()

# tx() 异常回滚
rollback_raised = False
try:
    with database.tx() as c:
        c.execute("INSERT INTO tx_probe(val) VALUES ('rollback')")
        raise RuntimeError("boom")
except RuntimeError:
    rollback_raised = True
after_rollback = scalar("SELECT COUNT(*) FROM tx_probe")

# tx() 正常退出提交
with database.tx() as c:
    c.execute("INSERT INTO tx_probe(val) VALUES ('commit')")
after_commit = scalar("SELECT COUNT(*) FROM tx_probe")

# 外键约束生效
fk_error = ""
try:
    with database.tx() as c:
        c.execute(
            "INSERT INTO raw_lots(variety_id, batch_date, batch_no, created_at) "
            "VALUES (999999, '2026-01-01', 'fk-probe', '2026-01-01 00:00:00')"
        )
except sqlite3.IntegrityError as exc:
    fk_error = str(exc)
fk_rows = scalar("SELECT COUNT(*) FROM raw_lots WHERE batch_no='fk-probe'")

# tx() 行为验证 BEGIN IMMEDIATE：进入 tx 后尚未写任何数据，另一连接短超时应立即 locked
ctx = database.tx()
holder_conn = ctx.__enter__()
holder_conn.execute("INSERT INTO tx_probe(val) VALUES ('held')")
immediate_lock_error = ""
other = sqlite3.connect(str(database.DB_PATH), timeout=0.2)
try:
    try:
        other.execute("BEGIN IMMEDIATE")
        other.rollback()
    except sqlite3.OperationalError as exc:
        immediate_lock_error = str(exc)
finally:
    other.close()
ctx.__exit__(None, None, None)
after_hold = scalar("SELECT COUNT(*) FROM tx_probe WHERE val='held'")

# tx() 结束后锁释放，新事务可正常进入
with database.tx() as c:
    c.execute("INSERT INTO tx_probe(val) VALUES ('after-lock')")
after_lock_release = scalar("SELECT COUNT(*) FROM tx_probe WHERE val='after-lock'")

print("AGENT_E_JSON:" + json.dumps({
    "journal_mode": journal_mode,
    "foreign_keys": foreign_keys,
    "raw_foreign_keys": raw_foreign_keys,
    "tx_source_has_begin_immediate": "BEGIN IMMEDIATE" in tx_source,
    "rollback_raised": rollback_raised,
    "after_rollback": after_rollback,
    "after_commit": after_commit,
    "fk_error": fk_error,
    "fk_rows": fk_rows,
    "immediate_lock_error": immediate_lock_error,
    "after_hold": after_hold,
    "after_lock_release": after_lock_release,
}, ensure_ascii=False))
"""


def test_database_connection_and_tx():
    work = _fresh_work()
    try:
        data = _run_copy_script(work, CONNECTION_TX_SCRIPT)

        # WAL 模式（基线实际值记录在 data 中，若变化会直接报错）
        assert data["journal_mode"].lower() == "wal", (
            "PRAGMA journal_mode=%r，预期 wal" % (data["journal_mode"],)
        )
        # database.connect() 新连接开启外键；原生 sqlite3 连接默认关闭
        assert data["foreign_keys"] == 1, (
            "database.connect() PRAGMA foreign_keys=%r，预期 1" % (data["foreign_keys"],)
        )
        assert data["raw_foreign_keys"] == 0, (
            "原生 sqlite3 连接 foreign_keys 预期默认 0，实际 %r" % (data["raw_foreign_keys"],)
        )
        assert data["fk_error"] and "FOREIGN KEY" in data["fk_error"].upper(), (
            "外键约束未生效: %r" % (data["fk_error"],)
        )
        assert data["fk_rows"] == 0, "外键失败插入却留下了行: %r" % (data["fk_rows"],)

        # tx() 回滚与提交
        assert data["rollback_raised"] is True, "tx() 未将异常继续抛出"
        assert data["after_rollback"] == 0, (
            "tx() 异常后未回滚，tx_probe 行数=%r" % (data["after_rollback"],)
        )
        assert data["after_commit"] == 1, (
            "tx() 正常退出未提交，tx_probe 行数=%r" % (data["after_commit"],)
        )

        # BEGIN IMMEDIATE：静态与行为双重验证
        assert data["tx_source_has_begin_immediate"] is True, (
            "database.tx() 源码未包含 BEGIN IMMEDIATE"
        )
        assert "locked" in (data["immediate_lock_error"] or "").lower(), (
            "持有 tx() 时另一连接 BEGIN IMMEDIATE 应立即 locked，实际: %r"
            % (data["immediate_lock_error"],)
        )
        assert data["after_hold"] == 1, "tx() 退出时未提交 holder 数据: %r" % (data["after_hold"],)
        assert data["after_lock_release"] == 1, (
            "tx() 退出后写锁未释放，后续事务写入失败: %r" % (data["after_lock_release"],)
        )
    finally:
        shutil.rmtree(str(work), ignore_errors=True)


# ---------------------------------------------------------------- 2. 直接数据库并发


CONCURRENT_DB_SCRIPT = r"""
import json, sqlite3, sys, threading
sys.path.insert(0, sys.argv[1])
import database

database.init_db()

setup = database.connect()
try:
    setup.execute("CREATE TABLE IF NOT EXISTS conc_counter (name TEXT PRIMARY KEY, n INTEGER NOT NULL)")
    setup.execute("CREATE TABLE IF NOT EXISTS conc_unique (k TEXT UNIQUE)")
    setup.execute("INSERT OR REPLACE INTO conc_counter(name, n) VALUES ('a', 0)")
    setup.execute("DELETE FROM conc_unique")
    setup.commit()
finally:
    setup.close()

N = 6
M = 8
barrier = threading.Barrier(N)
errors = []
lock = threading.Lock()

def increment_worker():
    try:
        barrier.wait(timeout=20)
        for _ in range(M):
            with database.tx() as c:
                row = c.execute("SELECT n FROM conc_counter WHERE name='a'").fetchone()
                c.execute("UPDATE conc_counter SET n=? WHERE name='a'", (int(row["n"]) + 1,))
    except Exception as exc:
        with lock:
            errors.append("%s: %s" % (type(exc).__name__, exc))

threads = [threading.Thread(target=increment_worker) for _ in range(N)]
for t in threads:
    t.start()
for t in threads:
    t.join(90)
alive = [t.is_alive() for t in threads]

conn = sqlite3.connect(str(database.DB_PATH), timeout=10)
conn.row_factory = sqlite3.Row
try:
    final_n = int(conn.execute("SELECT n FROM conc_counter WHERE name='a'").fetchone()["n"])
finally:
    conn.close()

# 唯一约束并发插入同一 key：恰好 1 个成功，其余 IntegrityError
N2 = 6
barrier2 = threading.Barrier(N2)
unique_success = []
unique_conflicts = []
unique_other = []

def unique_worker(idx):
    try:
        barrier2.wait(timeout=20)
        with database.tx() as c:
            c.execute("INSERT INTO conc_unique(k) VALUES ('same')")
        with lock:
            unique_success.append(idx)
    except sqlite3.IntegrityError as exc:
        with lock:
            unique_conflicts.append(str(exc))
    except Exception as exc:
        with lock:
            unique_other.append("%s: %s" % (type(exc).__name__, exc))

threads2 = [threading.Thread(target=unique_worker, args=(i,)) for i in range(N2)]
for t in threads2:
    t.start()
for t in threads2:
    t.join(90)
alive2 = [t.is_alive() for t in threads2]

conn = sqlite3.connect(str(database.DB_PATH), timeout=10)
try:
    unique_rows = conn.execute("SELECT COUNT(*) FROM conc_unique").fetchone()[0]
finally:
    conn.close()

print("AGENT_E_JSON:" + json.dumps({
    "expected_n": N * M,
    "final_n": final_n,
    "errors": errors,
    "alive": alive,
    "unique_success": len(unique_success),
    "unique_conflicts": len(unique_conflicts),
    "unique_other": unique_other,
    "unique_rows": unique_rows,
    "alive2": alive2,
}, ensure_ascii=False))
"""


def test_direct_db_concurrency():
    work = _fresh_work()
    try:
        data = _run_copy_script(work, CONCURRENT_DB_SCRIPT)

        assert not any(data["alive"]) and not any(data["alive2"]), (
            "并发线程未在超时内结束: %r / %r" % (data["alive"], data["alive2"])
        )
        assert data["errors"] == [], "并发 tx() 出现异常: %r" % (data["errors"],)
        assert data["final_n"] == data["expected_n"], (
            "并发计数出现丢失更新: final_n=%r expected=%r"
            % (data["final_n"], data["expected_n"])
        )
        assert data["unique_other"] == [], (
            "唯一约束并发出现非 IntegrityError 异常: %r" % (data["unique_other"],)
        )
        assert data["unique_success"] == 1, (
            "唯一 key 并发插入应恰好 1 个成功，实际 %r" % (data["unique_success"],)
        )
        assert data["unique_conflicts"] == 5, (
            "唯一 key 并发冲突数预期 5，实际 %r" % (data["unique_conflicts"],)
        )
        assert data["unique_rows"] == 1, (
            "唯一表最终行数预期 1，实际 %r" % (data["unique_rows"],)
        )
    finally:
        shutil.rmtree(str(work), ignore_errors=True)


# ---------------------------------------------------------------- 3. HTTP 并发作废同一检斤单


def test_http_concurrent_void_same_weigh_ticket():
    with harness.RunningApp() as app:
        admin = app.admin_client()
        variety_id = _first_variety_id(admin)
        created = _create_raw_inbound(admin, variety_id, farmer="并发作废农户")
        ticket_id = int(created["ticket_id"])
        lot_id = int(created["raw_lot_id"])
        net_weight = float(created["net_weight"])
        assert abs(net_weight - 38.0) < 1e-6, "测试净重异常: %r" % (net_weight,)

        clients = [_make_client(app), _make_client(app)]
        results = _concurrent_post(
            clients,
            "/api/raw/inbound/%d/void" % ticket_id,
            {"reason": "并发作废测试"},
        )
        _assert_one_success_one_client_error(results, "并发作废同一检斤单")

        ticket = _db_one(app.work, "SELECT * FROM weigh_tickets WHERE id=?", (ticket_id,))
        assert int(ticket["voided"]) == 1, "检斤单 voided=%r" % (ticket["voided"],)
        assert ticket["void_reason"] == "并发作废测试", (
            "作废原因异常: %r" % (ticket["void_reason"],)
        )

        lot = _db_one(app.work, "SELECT * FROM raw_lots WHERE id=?", (lot_id,))
        assert abs(float(lot["qty_in"])) < 1e-6, "作废后 qty_in=%r" % (lot["qty_in"],)
        assert abs(float(lot["qty_remaining"])) < 1e-6, (
            "作废后 qty_remaining=%r" % (lot["qty_remaining"],)
        )
        assert abs(float(lot["total_cost"])) < 1e-6, (
            "作废后 total_cost=%r" % (lot["total_cost"],)
        )

        reversals = _db_scalar(
            app.work,
            "SELECT COUNT(*) FROM stock_ledger WHERE source_type='weigh_ticket_void' AND source_id=?",
            (ticket_id,),
        )
        assert reversals == 1, "出现重复冲回流水，条数=%r" % (reversals,)
        ledger_count = _db_scalar(app.work, "SELECT COUNT(*) FROM stock_ledger")
        assert ledger_count == 2, "原粮流水应为入库+冲回共 2 条，实际=%r" % (ledger_count,)
        direction = _db_query(
            app.work,
            """SELECT direction, COALESCE(SUM(qty), 0) AS qty
               FROM stock_ledger WHERE item_type='raw' AND item_id=?
               GROUP BY direction""",
            (lot_id,),
        )
        sums = {r["direction"]: round(float(r["qty"]), 3) for r in direction}
        assert sums.get("in") == round(net_weight, 3) and sums.get("out") == round(net_weight, 3), (
            "原粮流水方向合计不一致: %r" % (sums,)
        )
        log_count = _db_scalar(
            app.work,
            "SELECT COUNT(*) FROM operation_logs WHERE action='作废原粮检斤单'",
        )
        assert log_count == 1, "作废操作日志应 1 条，实际=%r" % (log_count,)


# ---------------------------------------------------------------- 4a. HTTP 并发回退同一原粮报废


def test_http_concurrent_raw_scrap_revert():
    with harness.RunningApp() as app:
        admin = app.admin_client()
        variety_id = _first_variety_id(admin)
        created = _create_raw_inbound(admin, variety_id, farmer="并发回退农户")
        lot_id = int(created["raw_lot_id"])

        status, _headers, body = admin.post(
            "/api/raw/scraps",
            {"raw_lot_id": lot_id, "qty": 5, "reason": "并发回退测试报废"},
        )
        assert status == 200, "创建原粮报废失败 status=%s body=%r" % (status, body)
        scrap_id = int(body["scrap_id"])
        lot = _db_one(app.work, "SELECT * FROM raw_lots WHERE id=?", (lot_id,))
        assert abs(float(lot["qty_remaining"]) - 33.0) < 1e-6, (
            "报废后 qty_remaining=%r" % (lot["qty_remaining"],)
        )
        assert abs(float(lot["qty_scrapped"]) - 5.0) < 1e-6, (
            "报废后 qty_scrapped=%r" % (lot["qty_scrapped"],)
        )

        clients = [_make_client(app), _make_client(app)]
        results = _concurrent_post(
            clients,
            "/api/raw/scraps/%d/revert" % scrap_id,
            {"reason": "并发回退测试"},
        )
        _assert_one_success_one_client_error(results, "并发回退同一原粮报废")

        lot = _db_one(app.work, "SELECT * FROM raw_lots WHERE id=?", (lot_id,))
        assert abs(float(lot["qty_remaining"]) - 38.0) < 1e-6, (
            "重复解冻/回退后 qty_remaining=%r（预期 38.0）" % (lot["qty_remaining"],)
        )
        assert abs(float(lot["qty_scrapped"])) < 1e-6, (
            "回退后 qty_scrapped=%r" % (lot["qty_scrapped"],)
        )
        scrap = _db_one(app.work, "SELECT * FROM raw_scrap_records WHERE id=?", (scrap_id,))
        assert scrap["status"] == "已回退", "报废记录状态=%r" % (scrap["status"],)

        revert_ledger = _db_scalar(
            app.work,
            "SELECT COUNT(*) FROM stock_ledger WHERE source_type='raw_scrap_revert' AND source_id=?",
            (scrap_id,),
        )
        assert revert_ledger == 1, "报废回退流水应 1 条，实际=%r" % (revert_ledger,)
        direction = _db_query(
            app.work,
            """SELECT direction, COALESCE(SUM(qty), 0) AS qty
               FROM stock_ledger WHERE item_type='raw' AND item_id=?
               GROUP BY direction""",
            (lot_id,),
        )
        sums = {r["direction"]: round(float(r["qty"]), 3) for r in direction}
        assert sums.get("in") == 43.0 and sums.get("out") == 5.0, (
            "原粮流水方向合计不一致（入库 38 + 回退 5，出 5）: %r" % (sums,)
        )
        log_count = _db_scalar(
            app.work,
            "SELECT COUNT(*) FROM operation_logs WHERE action='原粮报废回退'",
        )
        assert log_count == 1, "原粮报废回退日志应 1 条，实际=%r" % (log_count,)


# ---------------------------------------------------------------- 4b. HTTP 并发报废申请 提交/审批/驳回


def test_http_concurrent_scrap_request_flow():
    with harness.RunningApp() as app:
        admin = app.admin_client()
        variety_id = _first_variety_id(admin)
        created = _create_raw_inbound(admin, variety_id, farmer="并发申请农户")
        lot_id = int(created["raw_lot_id"])

        status, _headers, body = admin.post(
            "/api/products",
            {"name": "E并发测试大米", "spec_kg": 10, "standard": "GB/T1354-2018"},
        )
        assert status == 200, "创建产品失败 status=%s body=%r" % (status, body)
        products = admin.get("/api/products")[2]
        product_id = int([p for p in products if p["name"] == "E并发测试大米"][0]["id"])

        prod_password = "pass1234"
        status, _headers, body = admin.post(
            "/api/users",
            {
                "username": "e_prod",
                "display_name": "E生产员",
                "password": prod_password,
                "role": "生产员",
            },
        )
        assert status == 200, "创建生产员失败 status=%s body=%r" % (status, body)

        def create_production():
            status, _headers, body = admin.post(
                "/api/production",
                {
                    "product_id": product_id,
                    "production_date": _today(),
                    "finished_tons": 5,
                    "usages": [
                        {
                            "raw_variety_id": variety_id,
                            "raw_lot_id": lot_id,
                            "input_qty": 6,
                        }
                    ],
                },
            )
            assert status == 200, "创建生产记录失败 status=%s body=%r" % (status, body)
            return body

        prod1 = create_production()
        production_id = int(prod1["production_id"])
        finished_lot_id = int(prod1["finished_lot_id"])

        # --- 并发提交同一生产报废申请：只允许一个待审批申请、只冻结一次
        prod_clients = [
            _make_client(app, "e_prod", prod_password),
            _make_client(app, "e_prod", prod_password),
        ]
        results = _concurrent_post(
            prod_clients,
            "/api/scrap-requests",
            {
                "request_type": "production",
                "action": "scrap",
                "target_id": production_id,
                "reason": "并发报废申请",
            },
        )
        _assert_one_success_one_client_error(results, "并发提交同一报废申请")
        success_body = [r[2] for r in results if r[0] == 200][0]
        request_id = int(success_body["id"])

        pending = _db_query(
            app.work,
            "SELECT * FROM scrap_requests WHERE request_type='production' AND target_id=?",
            (production_id,),
        )
        assert len(pending) == 1, "同一生产记录应只有 1 条报废申请，实际=%r" % (len(pending),)
        assert pending[0]["status"] == "待审批", "申请状态=%r" % (pending[0]["status"],)
        assert abs(float(pending[0]["frozen_qty"]) - 5.0) < 1e-6, (
            "冻结数量=%r" % (pending[0]["frozen_qty"],)
        )
        lot = _db_one(app.work, "SELECT * FROM finished_lots WHERE id=?", (finished_lot_id,))
        assert abs(float(lot["qty_remaining"])) < 1e-6, (
            "冻结后 qty_remaining=%r" % (lot["qty_remaining"],)
        )

        # --- 并发审批同一申请：只执行一次报废
        admin_clients = [_make_client(app), _make_client(app)]
        results = _concurrent_post(
            admin_clients,
            "/api/scrap-requests/%d/approve" % request_id,
            {},
        )
        _assert_one_success_one_client_error(results, "并发审批同一报废申请")
        req_row = _db_one(app.work, "SELECT * FROM scrap_requests WHERE id=?", (request_id,))
        assert req_row["status"] == "已批准", "审批后申请状态=%r" % (req_row["status"],)
        rec = _db_one(
            app.work,
            "SELECT * FROM production_records WHERE id=?",
            (production_id,),
        )
        assert rec["business_status"] == "已报废", (
            "审批后生产记录状态=%r" % (rec["business_status"],)
        )
        lot = _db_one(app.work, "SELECT * FROM finished_lots WHERE id=?", (finished_lot_id,))
        assert lot["lot_status"] == "已报废", "成品批次状态=%r" % (lot["lot_status"],)
        assert abs(float(lot["qty_remaining"])) < 1e-6, (
            "报废后 qty_remaining=%r" % (lot["qty_remaining"],)
        )
        scrap_ledger = _db_query(
            app.work,
            """SELECT qty FROM stock_ledger
               WHERE source_type='production_scrap' AND source_id=? AND change_type='生产报废'""",
            (production_id,),
        )
        assert len(scrap_ledger) == 1, "生产报废流水应 1 条，实际=%r" % (len(scrap_ledger),)
        assert abs(float(scrap_ledger[0]["qty"]) - 5.0) < 1e-6, (
            "生产报废流水数量=%r" % (scrap_ledger[0]["qty"],)
        )

        # --- 第二条生产记录：并发驳回同一申请，只解冻一次
        prod2 = create_production()
        production_id2 = int(prod2["production_id"])
        finished_lot_id2 = int(prod2["finished_lot_id"])
        prod_client = _make_client(app, "e_prod", prod_password)
        status, _headers, body = prod_client.post(
            "/api/scrap-requests",
            {
                "request_type": "production",
                "action": "scrap",
                "target_id": production_id2,
                "reason": "并发驳回申请",
            },
        )
        assert status == 200, "创建第二条报废申请失败 status=%s body=%r" % (status, body)
        request_id2 = int(body["id"])
        lot2 = _db_one(app.work, "SELECT * FROM finished_lots WHERE id=?", (finished_lot_id2,))
        assert abs(float(lot2["qty_remaining"])) < 1e-6, (
            "第二条申请冻结后 qty_remaining=%r" % (lot2["qty_remaining"],)
        )

        admin_clients = [_make_client(app), _make_client(app)]
        results = _concurrent_post(
            admin_clients,
            "/api/scrap-requests/%d/reject" % request_id2,
            {"reason": "并发驳回"},
        )
        _assert_one_success_one_client_error(results, "并发驳回同一报废申请")
        req_row2 = _db_one(app.work, "SELECT * FROM scrap_requests WHERE id=?", (request_id2,))
        assert req_row2["status"] == "已驳回", "驳回后申请状态=%r" % (req_row2["status"],)
        lot2 = _db_one(app.work, "SELECT * FROM finished_lots WHERE id=?", (finished_lot_id2,))
        assert abs(float(lot2["qty_remaining"]) - 5.0) < 1e-6, (
            "重复解冻后 qty_remaining=%r（预期 5.0）" % (lot2["qty_remaining"],)
        )
        reject_logs = _db_scalar(
            app.work,
            "SELECT COUNT(*) FROM operation_logs WHERE action='驳回报废申请'",
        )
        assert reject_logs == 1, "驳回报废申请日志应 1 条，实际=%r" % (reject_logs,)


# ---------------------------------------------------------------- 5. 失败回滚（API）


def test_api_failure_no_partial_commit():
    with harness.RunningApp() as app:
        admin = app.admin_client()
        variety_id = _first_variety_id(admin)
        created = _create_raw_inbound(admin, variety_id, farmer="失败回滚农户")
        ticket_id = int(created["ticket_id"])
        lot_id = int(created["raw_lot_id"])

        # 1) 缺少作废原因
        snap0 = _db_snapshot(app.work)
        status, _headers, body = admin.post(
            "/api/raw/inbound/%d/void" % ticket_id, {"reason": "   "}
        )
        assert status == 400, "空原因作废应 400，实际 %s body=%r" % (status, body)
        snap_after = _db_snapshot(app.work)
        assert snap_after == snap0, "空原因作废后数据发生变化:\n%r\n%r" % (snap0, snap_after)

        # 2) 批次存在有效报废记录时作废检斤单 -> 事务内 400，应无半提交
        status, _headers, body = admin.post(
            "/api/raw/scraps",
            {"raw_lot_id": lot_id, "qty": 5, "reason": "用于阻止作废"},
        )
        assert status == 200, "创建原粮报废失败 status=%s body=%r" % (status, body)
        scrap_id = int(body["scrap_id"])
        snap1 = _db_snapshot(app.work)
        status, _headers, body = admin.post(
            "/api/raw/inbound/%d/void" % ticket_id, {"reason": "带报废作废"}
        )
        assert status == 400, "存在有效报废时作废应 400，实际 %s body=%r" % (status, body)
        snap_after = _db_snapshot(app.work)
        assert snap_after == snap1, "作废失败后出现半提交:\n%r\n%r" % (snap1, snap_after)

        # 3) 报废数量超过可用库存 -> 400，无半提交
        status, _headers, body = admin.post(
            "/api/raw/scraps",
            {"raw_lot_id": lot_id, "qty": 100, "reason": "超量报废"},
        )
        assert status == 400, "超量报废应 400，实际 %s body=%r" % (status, body)
        snap_after = _db_snapshot(app.work)
        assert snap_after == snap1, "超量报废失败后出现半提交:\n%r\n%r" % (snap1, snap_after)

        # 4) 回退成功一次后，重复回退 -> 400，无半提交
        status, _headers, body = admin.post(
            "/api/raw/scraps/%d/revert" % scrap_id, {"reason": "正常回退"}
        )
        assert status == 200, "首次回退失败 status=%s body=%r" % (status, body)
        snap2 = _db_snapshot(app.work)
        status, _headers, body = admin.post(
            "/api/raw/scraps/%d/revert" % scrap_id, {"reason": "重复回退"}
        )
        assert status == 400, "重复回退应 400，实际 %s body=%r" % (status, body)
        snap_after = _db_snapshot(app.work)
        assert snap_after == snap2, "重复回退失败后出现半提交:\n%r\n%r" % (snap2, snap_after)

        # 5) 作废成功一次后，重复作废 -> 400，无半提交
        status, _headers, body = admin.post(
            "/api/raw/inbound/%d/void" % ticket_id, {"reason": "正常作废"}
        )
        assert status == 200, "首次作废失败 status=%s body=%r" % (status, body)
        snap3 = _db_snapshot(app.work)
        status, _headers, body = admin.post(
            "/api/raw/inbound/%d/void" % ticket_id, {"reason": "重复作废"}
        )
        assert status == 400, "重复作废应 400，实际 %s body=%r" % (status, body)
        snap_after = _db_snapshot(app.work)
        assert snap_after == snap3, "重复作废失败后出现半提交:\n%r\n%r" % (snap3, snap_after)

        # 6) 非法状态：审批不存在的报废申请 -> 404，无半提交
        status, _headers, body = admin.post("/api/scrap-requests/999999/approve", {})
        assert status == 404, "审批不存在申请应 404，实际 %s body=%r" % (status, body)
        snap_after = _db_snapshot(app.work)
        assert snap_after == snap3, "非法审批失败后出现半提交:\n%r\n%r" % (snap3, snap_after)

        # 最终关键状态：批次库存与流水完全冲平
        lot = _db_one(app.work, "SELECT * FROM raw_lots WHERE id=?", (lot_id,))
        assert abs(float(lot["qty_in"])) < 1e-6 and abs(float(lot["qty_remaining"])) < 1e-6, (
            "最终批次库存未归零: %r" % (lot,)
        )
        assert abs(float(lot["total_cost"])) < 1e-6, "最终批次成本未归零: %r" % (lot["total_cost"],)


# ---------------------------------------------------------------- 6. 备份 / 恢复一致性


BACKUP_RESTORE_SCRIPT = r"""
import json, os, sqlite3, sys
sys.path.insert(0, sys.argv[1])
import database
from fastapi import HTTPException

database.init_db()

with database.tx() as conn:
    conn.execute(
        "INSERT INTO raw_varieties(name, yield_rate, active) VALUES ('备份测试品种', 0.6, 1)"
    )
    conn.execute(
        "INSERT INTO sessions(token, user_id, expires_at, created_at) "
        "VALUES ('backup-probe-token', 1, '2099-01-01 00:00:00', '2026-01-01 00:00:00')"
    )

dest = database.backup_database(kind="manual")
backup_path = str(dest)
work_abs = os.path.normcase(os.path.realpath(sys.argv[1]))
backup_inside = os.path.normcase(os.path.realpath(backup_path)).startswith(work_abs)

bconn = sqlite3.connect(backup_path)
try:
    integrity = bconn.execute("PRAGMA integrity_check").fetchone()[0]
    tables = sorted(
        r[0] for r in bconn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    )
    backup_variety = bconn.execute(
        "SELECT COUNT(*) FROM raw_varieties WHERE name='备份测试品种'"
    ).fetchone()[0]
finally:
    bconn.close()

# 备份后改动临时库，验证恢复可还原
with database.tx() as conn:
    conn.execute("DELETE FROM raw_varieties WHERE name='备份测试品种'")
    conn.execute("UPDATE settings SET value='changed' WHERE key='company_name'")

bad_status = None
try:
    database.restore_backup("../zyerp.db")
except HTTPException as exc:
    bad_status = exc.status_code

missing_status = None
try:
    database.restore_backup("not_exists_999.db")
except HTTPException as exc:
    missing_status = exc.status_code

restore_result = database.restore_backup(os.path.basename(backup_path))

conn = sqlite3.connect(str(database.DB_PATH))
conn.row_factory = sqlite3.Row
try:
    restored_variety = conn.execute(
        "SELECT COUNT(*) FROM raw_varieties WHERE name='备份测试品种'"
    ).fetchone()[0]
    company = conn.execute(
        "SELECT value FROM settings WHERE key='company_name'"
    ).fetchone()[0]
    sessions = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
finally:
    conn.close()

safety_path = database.BACKUP_DIR / restore_result["safety_backup"]
safety_exists = safety_path.exists()
safety_integrity = ""
if safety_exists:
    sconn = sqlite3.connect(str(safety_path))
    try:
        safety_integrity = sconn.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        sconn.close()

# 自动备份保留份数（keep=2）
for _ in range(3):
    database.backup_database(keep=2, kind="auto")
auto_files = sorted(
    p.name
    for p in database.BACKUP_DIR.glob("zyerp_*.db")
    if database.BACKUP_NAME_RE.match(p.name)
)

print("AGENT_E_JSON:" + json.dumps({
    "db_path": str(database.DB_PATH),
    "backup_path": backup_path,
    "backup_inside": backup_inside,
    "integrity": integrity,
    "has_users": "users" in tables,
    "has_settings": "settings" in tables,
    "backup_variety": backup_variety,
    "bad_status": bad_status,
    "missing_status": missing_status,
    "restore_result": restore_result,
    "restored_variety": restored_variety,
    "company": company,
    "sessions": sessions,
    "safety_exists": safety_exists,
    "safety_integrity": safety_integrity,
    "list_count": len(database.list_backups()),
    "auto_files": auto_files,
}, ensure_ascii=False))
"""


def test_backup_and_restore_consistency():
    work = _fresh_work()
    try:
        data = _run_copy_script(work, BACKUP_RESTORE_SCRIPT)

        work_norm = str(Path(work).resolve()).lower().replace("\\", "/")
        for key in ("db_path", "backup_path"):
            path_norm = str(Path(data[key]).resolve()).lower().replace("\\", "/")
            assert path_norm.startswith(work_norm), (
                "%s 不在临时副本内: %r" % (key, data[key])
            )
        assert data["backup_inside"] is True, "备份文件写到了临时副本之外"
        assert data["integrity"] == "ok", "备份文件完整性检查失败: %r" % (data["integrity"],)
        assert data["has_users"] and data["has_settings"], (
            "备份文件缺少 users/settings 表: has_users=%r has_settings=%r"
            % (data["has_users"], data["has_settings"])
        )
        assert data["backup_variety"] == 1, (
            "备份文件缺少备份前数据: %r" % (data["backup_variety"],)
        )

        assert data["bad_status"] == 400, (
            "路径穿越备份名应 400，实际 %r" % (data["bad_status"],)
        )
        assert data["missing_status"] == 404, (
            "不存在备份应 404，实际 %r" % (data["missing_status"],)
        )
        assert data["restored_variety"] == 1, (
            "恢复后未还原备份前数据: %r" % (data["restored_variety"],)
        )
        assert data["company"] == "五常市志盈米业有限公司", (
            "恢复后 settings 未还原: %r" % (data["company"],)
        )
        assert data["sessions"] == 0, (
            "恢复后旧会话未清空: %r" % (data["sessions"],)
        )
        assert data["safety_exists"] is True, "恢复前未生成 safety 备份"
        assert data["safety_integrity"] == "ok", (
            "safety 备份完整性检查失败: %r" % (data["safety_integrity"],)
        )
        assert data["list_count"] >= 2, (
            "备份列表应至少包含 manual + safety，实际 %r" % (data["list_count"],)
        )
        assert len(data["auto_files"]) == 2, (
            "auto 备份 keep=2 后应保留 2 份，实际 %r" % (data["auto_files"],)
        )
    finally:
        shutil.rmtree(str(work), ignore_errors=True)


# ---------------------------------------------------------------- 运行入口


def main():
    tests = [
        ("database_connection_and_tx", test_database_connection_and_tx),
        ("direct_db_concurrency", test_direct_db_concurrency),
        ("http_concurrent_void_same_weigh_ticket", test_http_concurrent_void_same_weigh_ticket),
        ("http_concurrent_raw_scrap_revert", test_http_concurrent_raw_scrap_revert),
        ("http_concurrent_scrap_request_flow", test_http_concurrent_scrap_request_flow),
        ("api_failure_no_partial_commit", test_api_failure_no_partial_commit),
        ("backup_and_restore_consistency", test_backup_and_restore_consistency),
    ]
    failed = 0
    started = time.time()
    for name, fn in tests:
        t0 = time.time()
        try:
            fn()
            print("PASS %s (%.2fs)" % (name, time.time() - t0))
        except Exception as exc:
            failed += 1
            print("FAIL %s (%.2fs): %s: %s" % (
                name, time.time() - t0, type(exc).__name__, exc
            ))
    total = len(tests)
    print("SUMMARY test_sqlite_concurrency: %d/%d passed, %d failed, %.2fs" % (
        total - failed, total, failed, time.time() - started
    ))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
