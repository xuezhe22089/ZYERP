# -*- coding: utf-8 -*-
import math
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException

import database
from auth import get_current_user, require_roles
from schemas import (CustomerIn, CustomerUpdateIn, ProductBatchIn, ProductIn, ProductUpdateIn, StandardIn,
                     StandardUpdateIn, VarietyIn, VarietyUpdateIn)

router = APIRouter()

@router.get("/api/raw-varieties")
def list_raw_varieties(include_inactive: int = 0, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员", "生产员", "入库员"])
    conn = database.connect()
    try:
        sql = "SELECT * FROM raw_varieties"
        if not include_inactive:
            sql += " WHERE active=1"
        sql += " ORDER BY id"
        out = []
        for r in conn.execute(sql).fetchall():
            d = dict(r)
            d["active"] = bool(d["active"])
            out.append(d)
        return out
    finally:
        conn.close()


def _validate_yield_rate(rate):
    if rate is None:
        return
    if not (0 < float(rate) <= 1):
        raise HTTPException(status_code=400, detail="出米率需在 0 到 1 之间")


@router.post("/api/raw-varieties")
def create_raw_variety(payload: VarietyIn, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="请填写品种名称")
    _validate_yield_rate(payload.yield_rate)
    with database.tx() as conn:
        exists = conn.execute("SELECT id FROM raw_varieties WHERE name=?", (name,)).fetchone()
        if exists is not None:
            raise HTTPException(status_code=400, detail="品种名称已存在")
        cur = conn.execute(
            "INSERT INTO raw_varieties(name, yield_rate, active) VALUES (?, ?, 1)",
            (name, round(float(payload.yield_rate), 4)),
        )
        row = conn.execute("SELECT * FROM raw_varieties WHERE id=?", (cur.lastrowid,)).fetchone()
        database.log_action(conn, user, "新增原粮品种", name)
    result = dict(row)
    result["active"] = bool(result["active"])
    return {"ok": True, "variety": result}


@router.put("/api/raw-varieties/{variety_id}")
def update_raw_variety(variety_id: int, payload: VarietyUpdateIn, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    with database.tx() as conn:
        target = conn.execute("SELECT * FROM raw_varieties WHERE id=?", (variety_id,)).fetchone()
        if target is None:
            raise HTTPException(status_code=404, detail="品种不存在")
        new_name = target["name"]
        if payload.name is not None:
            new_name = payload.name.strip()
            if not new_name:
                raise HTTPException(status_code=400, detail="请填写品种名称")
        new_rate = target["yield_rate"]
        if payload.yield_rate is not None:
            _validate_yield_rate(payload.yield_rate)
            new_rate = round(float(payload.yield_rate), 4)
        new_active = 1 if payload.active is None else (1 if payload.active else 0)

        if payload.name is not None:
            dup = conn.execute(
                "SELECT id FROM raw_varieties WHERE name=? AND id<>?", (new_name, target["id"])
            ).fetchone()
            if dup is not None:
                raise HTTPException(status_code=400, detail="品种名称已存在")

        conn.execute(
            "UPDATE raw_varieties SET name=?, yield_rate=?, active=? WHERE id=?",
            (new_name, new_rate, new_active, target["id"]),
        )
        database.log_action(conn, user, "修改原粮品种", new_name)
        row = conn.execute("SELECT * FROM raw_varieties WHERE id=?", (target["id"],)).fetchone()
    result = dict(row)
    result["active"] = bool(result["active"])
    return {"ok": True, "variety": result}


@router.get("/api/standards")
def list_standards(user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员", "生产员"])
    conn = database.connect()
    try:
        rows = conn.execute(
            """SELECT s.*,
                      (SELECT COUNT(*) FROM products p WHERE p.standard=s.name) AS product_count,
                      (SELECT COUNT(*) FROM production_records WHERE standard=s.name) +
                      (SELECT COUNT(*) FROM finished_lots WHERE standard=s.name) +
                      (SELECT COUNT(*) FROM inspection_reports WHERE standard=s.name) +
                      (SELECT COUNT(*) FROM order_items WHERE standard=s.name) +
                      (SELECT COUNT(*) FROM sales_records WHERE standard=s.name) AS record_count
               FROM standards s ORDER BY s.id"""
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@router.post("/api/standards")
def create_standard(payload: StandardIn, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    name = database.standard_full_name(payload.name.strip(), payload.basis.strip())
    if not name:
        raise HTTPException(status_code=400, detail="请填写执行标准")
    if len(name) > 50:
        raise HTTPException(status_code=400, detail="执行标准不能超过 50 个字")
    quality_grade = payload.quality_grade.strip() or database.default_quality_grade_for_standard(name) or "优质一等"
    with database.tx() as conn:
        exists = conn.execute("SELECT id FROM standards WHERE name=?", (name,)).fetchone()
        if exists is not None:
            raise HTTPException(status_code=400, detail="执行标准已存在")
        cur = conn.execute(
            "INSERT INTO standards(name, basis, quality_grade, created_at) VALUES (?, ?, ?, ?)",
            (name, name, quality_grade, database.now_str()),
        )
        database.log_action(conn, user, "新增执行标准", "%s（%s）" % (name, quality_grade))
        row = conn.execute("SELECT * FROM standards WHERE id=?", (cur.lastrowid,)).fetchone()
    return {"ok": True, "standard": dict(row)}


@router.put("/api/standards/{standard_id}")
def update_standard(standard_id: int, payload: StandardUpdateIn, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    with database.tx() as conn:
        target = conn.execute("SELECT * FROM standards WHERE id=?", (standard_id,)).fetchone()
        if target is None:
            raise HTTPException(status_code=404, detail="执行标准不存在")
        old_name = target["name"]
        old_grade = (target["quality_grade"] or "").strip() or database.default_quality_grade_for_standard(old_name)
        candidate_name = old_name if payload.name is None else payload.name.strip()
        if not candidate_name:
            raise HTTPException(status_code=400, detail="请填写执行标准")
        new_name = database.standard_full_name(candidate_name, payload.basis.strip() if payload.basis else "")
        if len(new_name) > 50:
            raise HTTPException(status_code=400, detail="执行标准不能超过 50 个字")
        if payload.quality_grade is not None:
            new_grade = payload.quality_grade.strip()
        else:
            new_grade = old_grade
        if not new_grade:
            new_grade = database.default_quality_grade_for_standard(new_name) or "优质一等"

        if new_name != old_name:
            dup = conn.execute(
                "SELECT id FROM standards WHERE name=? AND id<>?", (new_name, target["id"])
            ).fetchone()
            if dup is not None:
                raise HTTPException(status_code=400, detail="执行标准已存在")

        counts = {}
        if new_name != old_name:
            for table in (
                "products",
                "production_records",
                "finished_lots",
                "inspection_reports",
                "order_items",
                "sales_records",
            ):
                cur = conn.execute(
                    "UPDATE %s SET standard=? WHERE standard=?" % table,
                    (new_name, old_name),
                )
                counts[table] = cur.rowcount
            cur = conn.execute(
                "UPDATE inspection_reports SET inspection_basis=? WHERE standard=?",
                (new_name, new_name),
            )
            counts["inspection_basis"] = cur.rowcount
        if new_grade != old_grade or new_name != old_name:
            for table in ("products", "production_records", "finished_lots", "inspection_reports"):
                cur = conn.execute(
                    "UPDATE %s SET quality_grade=? WHERE standard=?" % table,
                    (new_grade, new_name),
                )
                counts["grade_" + table] = cur.rowcount
        conn.execute(
            "UPDATE standards SET name=?, basis=?, quality_grade=? WHERE id=?",
            (new_name, new_name, new_grade, target["id"]),
        )
        detail = "%s（%s）" % (old_name, old_grade)
        if new_name != old_name or new_grade != old_grade:
            detail += " -> %s（%s），全局同步" % (new_name, new_grade)
        database.log_action(conn, user, "修改执行标准", detail)
        row = conn.execute("SELECT * FROM standards WHERE id=?", (target["id"],)).fetchone()
    return {"ok": True, "standard": dict(row), "updated": counts}


@router.get("/api/products")
def list_products(include_inactive: int = 0, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员", "生产员"])
    conn = database.connect()
    try:
        sql = "SELECT * FROM products"
        if not include_inactive:
            sql += " WHERE active=1"
        sql += " ORDER BY name, spec_kg"
        out = []
        for r in conn.execute(sql).fetchall():
            d = dict(r)
            d["eagle_mark"] = bool(d["eagle_mark"])
            d["active"] = bool(d["active"])
            d["spec_jin"] = round(float(d["spec_kg"]) * 2, 2)
            out.append(d)
        return out
    finally:
        conn.close()


@router.post("/api/products")
def create_product(payload: ProductIn, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="请填写产品名称")
    raw_standard = payload.standard.strip() or "GB/T1354-2018"
    with database.tx() as conn:
        standard = database.canonical_standard_name(conn, raw_standard)
        if not standard:
            raise HTTPException(status_code=400, detail="请选择执行标准")
        database.ensure_standard_exists(conn, standard)
        quality_grade = database.standard_quality_grade(conn, standard, payload.quality_grade.strip())
        exists = conn.execute(
            "SELECT id FROM products WHERE name=? AND spec_kg=?", (name, round(payload.spec_kg, 2))
        ).fetchone()
        if exists is not None:
            raise HTTPException(status_code=400, detail="同名称同规格的产品已存在")
        conn.execute(
            """INSERT INTO products(name, spec_kg, standard, eagle_mark, quality_grade, active, created_at)
               VALUES (?, ?, ?, ?, ?, 1, ?)""",
            (
                name,
                round(payload.spec_kg, 2),
                standard,
                1 if payload.eagle_mark else 0,
                quality_grade,
                database.now_str(),
            ),
        )
        database.log_action(conn, user, "新增产品", "%s %skg" % (name, payload.spec_kg))
    return {"ok": True}


@router.post("/api/products/batch")
def create_products_batch(payload: ProductBatchIn, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="请填写产品名称")
    specs = []
    seen = set()
    for raw_value in payload.spec_kg_list:
        try:
            spec = round(float(raw_value), 2)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="规格必须是数字")
        if not math.isfinite(spec) or spec <= 0:
            raise HTTPException(status_code=400, detail="规格必须大于 0")
        if spec in seen:
            raise HTTPException(status_code=400, detail="同一产品重量不能重复：%gkg" % spec)
        seen.add(spec)
        specs.append(spec)
    if not specs:
        raise HTTPException(status_code=400, detail="请至少填写一个重量")
    if len(specs) > 6:
        raise HTTPException(status_code=400, detail="最多只能录入 6 个重量")
    raw_standard = payload.standard.strip() or "GB/T1354-2018"
    with database.tx() as conn:
        standard = database.canonical_standard_name(conn, raw_standard)
        if not standard:
            raise HTTPException(status_code=400, detail="请选择执行标准")
        database.ensure_standard_exists(conn, standard)
        quality_grade = database.standard_quality_grade(conn, standard, payload.quality_grade.strip())
        placeholders = ",".join("?" for _ in specs)
        duplicates = conn.execute(
            "SELECT spec_kg FROM products WHERE name=? AND spec_kg IN (%s) ORDER BY spec_kg" % placeholders,
            [name] + specs,
        ).fetchall()
        if duplicates:
            existing = "、".join("%gkg" % row["spec_kg"] for row in duplicates)
            raise HTTPException(status_code=400, detail="同名称同规格的产品已存在：%s" % existing)
        now = database.now_str()
        created = []
        for spec in specs:
            cur = conn.execute(
                """INSERT INTO products(name, spec_kg, standard, eagle_mark, quality_grade, active, created_at)
                   VALUES (?, ?, ?, ?, ?, 1, ?)""",
                (
                    name,
                    spec,
                    standard,
                    1 if payload.eagle_mark else 0,
                    quality_grade,
                    now,
                ),
            )
            created.append({
                "id": cur.lastrowid,
                "name": name,
                "spec_kg": spec,
                "spec_jin": round(spec * 2, 2),
                "standard": standard,
                "eagle_mark": bool(payload.eagle_mark),
                "quality_grade": quality_grade,
                "active": True,
            })
        database.log_action(
            conn, user, "新增产品",
            "%s %s（共 %d 个规格）" % (
                name, "、".join("%gkg" % spec for spec in specs), len(specs),
            ),
        )
    return {"ok": True, "products": created}


@router.put("/api/products/{product_id}")
def update_product(product_id: int, payload: ProductUpdateIn, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    with database.tx() as conn:
        target = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
        if target is None:
            raise HTTPException(status_code=404, detail="产品不存在")
        new_name = target["name"]
        if payload.name is not None:
            new_name = payload.name.strip()
            if not new_name:
                raise HTTPException(status_code=400, detail="请填写产品名称")
        new_spec = target["spec_kg"]
        if payload.spec_kg is not None:
            if payload.spec_kg <= 0:
                raise HTTPException(status_code=400, detail="规格必须大于 0")
            new_spec = round(float(payload.spec_kg), 2)
        new_standard = target["standard"]
        if payload.standard is not None:
            raw_standard = payload.standard.strip()
            if not raw_standard:
                raise HTTPException(status_code=400, detail="请选择执行标准")
            new_standard = database.canonical_standard_name(conn, raw_standard)
            database.ensure_standard_exists(conn, new_standard)
        else:
            new_standard = database.canonical_standard_name(conn, new_standard)
        new_eagle = target["eagle_mark"]
        if payload.eagle_mark is not None:
            new_eagle = 1 if payload.eagle_mark else 0
        standard_grade = database.standard_quality_grade(conn, new_standard)
        if standard_grade:
            new_grade = standard_grade
        elif payload.quality_grade is not None:
            new_grade = payload.quality_grade.strip() or "优质一等"
        else:
            new_grade = target["quality_grade"]
        new_active = target["active"]
        if payload.active is not None:
            new_active = 1 if payload.active else 0

        dup = conn.execute(
            "SELECT id FROM products WHERE name=? AND spec_kg=? AND id<>?",
            (new_name, new_spec, target["id"]),
        ).fetchone()
        if dup is not None:
            raise HTTPException(status_code=400, detail="同名称同规格的产品已存在")

        conn.execute(
            """UPDATE products SET name=?, spec_kg=?, standard=?, eagle_mark=?, quality_grade=?, active=?
               WHERE id=?""",
            (new_name, new_spec, new_standard, new_eagle, new_grade, new_active, target["id"]),
        )
        # 产品资料是主数据：同步当前库存批次与生产记录的产品字段；
        # 历史出库单/销售记录/检验报告保留当时快照，不随主数据改写。
        conn.execute(
            """UPDATE finished_lots SET product_name=?, spec_kg=?, standard=?, eagle_mark=?, quality_grade=?
               WHERE product_id=?""",
            (new_name, new_spec, new_standard, new_eagle, new_grade, target["id"]),
        )
        conn.execute(
            """UPDATE production_records SET product_name=?, spec_kg=?, standard=?, eagle_mark=?, quality_grade=?
               WHERE product_id=?""",
            (new_name, new_spec, new_standard, new_eagle, new_grade, target["id"]),
        )
        database.log_action(conn, user, "修改产品", "%s %skg" % (new_name, new_spec))
        row = conn.execute("SELECT * FROM products WHERE id=?", (target["id"],)).fetchone()
    result = dict(row)
    result["eagle_mark"] = bool(result["eagle_mark"])
    result["active"] = bool(result["active"])
    result["spec_jin"] = round(float(result["spec_kg"]) * 2, 2)
    return {"ok": True, "product": result}


def _customer_dict(row):
    data = dict(row)
    data["active"] = bool(data["active"])
    return data


@router.get("/api/customers")
def list_customers(include_inactive: int = 0, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员", "出库员"])
    # 停用客户只允许管理员在管理列表查看；出库员固定只取启用客户。
    if (user.get("role") or "") != "管理员":
        include_inactive = 0
    conn = database.connect()
    try:
        sql = "SELECT * FROM customers"
        if not include_inactive:
            sql += " WHERE active=1"
        sql += " ORDER BY id"
        return [_customer_dict(r) for r in conn.execute(sql).fetchall()]
    finally:
        conn.close()


@router.post("/api/customers")
def create_customer(payload: CustomerIn, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    name = payload.name.strip()
    sales_region = payload.sales_region.strip()
    if not name:
        raise HTTPException(status_code=400, detail="请填写客户名称")
    if not sales_region:
        raise HTTPException(status_code=400, detail="请填写销售地区")
    with database.tx() as conn:
        exists = conn.execute(
            "SELECT id FROM customers WHERE sales_region=? AND name=?",
            (sales_region, name),
        ).fetchone()
        if exists is not None:
            raise HTTPException(status_code=400, detail="该销售地区下已存在同名客户")
        cur = conn.execute(
            """INSERT INTO customers
               (name, sales_region, contact, phone, address, remark, active, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                name,
                sales_region,
                payload.contact.strip(),
                payload.phone.strip(),
                payload.address.strip(),
                payload.remark.strip(),
                1 if payload.active else 0,
                database.now_str(),
            ),
        )
        database.log_action(conn, user, "新增客户", "%s（%s）" % (name, sales_region))
        row = conn.execute("SELECT * FROM customers WHERE id=?", (cur.lastrowid,)).fetchone()
    return {"ok": True, "customer": _customer_dict(row)}


@router.put("/api/customers/{customer_id}")
def update_customer(customer_id: int, payload: CustomerUpdateIn, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    with database.tx() as conn:
        target = conn.execute("SELECT * FROM customers WHERE id=?", (customer_id,)).fetchone()
        if target is None:
            raise HTTPException(status_code=404, detail="客户不存在")
        new_name = target["name"]
        if payload.name is not None:
            new_name = payload.name.strip()
            if not new_name:
                raise HTTPException(status_code=400, detail="请填写客户名称")
        new_region = target["sales_region"]
        if payload.sales_region is not None:
            new_region = payload.sales_region.strip()
            if not new_region:
                raise HTTPException(status_code=400, detail="请填写销售地区")
        new_contact = target["contact"]
        if payload.contact is not None:
            new_contact = payload.contact.strip()
        new_phone = target["phone"]
        if payload.phone is not None:
            new_phone = payload.phone.strip()
        new_address = target["address"]
        if payload.address is not None:
            new_address = payload.address.strip()
        new_remark = target["remark"]
        if payload.remark is not None:
            new_remark = payload.remark.strip()
        new_active = target["active"]
        if payload.active is not None:
            new_active = 1 if payload.active else 0

        dup = conn.execute(
            "SELECT id FROM customers WHERE sales_region=? AND name=? AND id<>?",
            (new_region, new_name, target["id"]),
        ).fetchone()
        if dup is not None:
            raise HTTPException(status_code=400, detail="该销售地区下已存在同名客户")

        conn.execute(
            """UPDATE customers
               SET name=?, sales_region=?, contact=?, phone=?, address=?, remark=?, active=?
               WHERE id=?""",
            (
                new_name, new_region, new_contact, new_phone,
                new_address, new_remark, new_active, target["id"],
            ),
        )
        database.log_action(conn, user, "修改客户", "%s（%s）" % (new_name, new_region))
        row = conn.execute("SELECT * FROM customers WHERE id=?", (target["id"],)).fetchone()
    return {"ok": True, "customer": _customer_dict(row)}
