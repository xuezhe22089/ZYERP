# -*- coding: utf-8 -*-
"""备份保留与恢复边界回归测试（隔离临时数据库，不写正式 data）。

覆盖：
- 手动/安全备份使用独立前缀，不占用 30 份定时备份名额；
- 已有 30 份定时备份时恢复最旧一份，安全备份不会把待恢复源文件清理掉；
- 恢复后清空 sessions 并保留当前数据安全备份；
- 损坏/非 SQLite 备份被 400 拒绝；
- 自动备份只清理定时命名文件，不删手动/安全备份。
用法：
    $env:PYTHONIOENCODING='utf-8'
    D:\\ALL_project\\ZYERP\\.venv38\\Scripts\\python.exe tests\\test_backup_retention.py
"""
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import database  # noqa: E402
from fastapi import HTTPException  # noqa: E402

_passed = 0
_failed = []


def check(cond, label):
    global _passed
    if cond:
        _passed += 1
        print("  [OK] " + label)
    else:
        _failed.append(label)
        print("  [FAIL] " + label)


def main():
    work = Path(tempfile.mkdtemp(prefix="zyerp_backup_retention_"))
    old_db, old_data, old_backups = database.DB_PATH, database.DATA_DIR, database.BACKUP_DIR
    try:
        database.DATA_DIR = work / "data"
        database.BACKUP_DIR = work / "backups"
        database.DB_PATH = database.DATA_DIR / "zyerp.db"
        database.DATA_DIR.mkdir(parents=True)
        database.BACKUP_DIR.mkdir(parents=True)
        database.init_db()
        with database.tx() as conn:
            conn.execute(
                "INSERT INTO products(name, spec_kg, standard, eagle_mark, quality_grade, active, created_at) "
                "VALUES ('恢复前已有产品', 10, 'GB/T1354', 0, '一等', 1, '2026-12-27 00:00:00')"
            )

        # 生成一份有效基准备份（手动前缀）
        manual = database.backup_database(kind="manual")
        check(manual.exists() and manual.name.startswith("zyerp_manual_"),
              "手动备份使用独立前缀 zyerp_manual_")
        check(not database.BACKUP_NAME_RE.match(manual.name),
              "手动备份不匹配定时备份命名正则")

        # 构造 30 份定时备份，i=0 最旧
        base_ts = time.time() - 7200
        timed = []
        for i in range(30):
            name = "zyerp_20260101_%06d.db" % (i + 1)
            dest = database.BACKUP_DIR / name
            shutil.copy2(str(manual), str(dest))
            os.utime(str(dest), (base_ts + i * 60, base_ts + i * 60))
            timed.append(dest)
        oldest = timed[0]
        check(len([p for p in database.BACKUP_DIR.glob("zyerp_*.db")
                   if database.BACKUP_NAME_RE.match(p.name)]) == 30,
              "已构造 30 份定时备份")

        # 备份后新增数据，用于验证恢复到旧备份时被回滚
        with database.tx() as conn:
            conn.execute(
                "INSERT INTO products(name, spec_kg, standard, eagle_mark, quality_grade, active, created_at) "
                "VALUES ('恢复后应消失产品', 10, 'GB/T1354', 0, '一等', 1, '2026-12-27 00:00:01')"
            )
            conn.execute(
                "INSERT INTO sessions(token, user_id, expires_at, created_at) "
                "VALUES ('old-token', 1, '2099-01-01 00:00:00', '2026-12-27 00:00:00')"
            )

        result = database.restore_backup(oldest.name)
        check(oldest.exists(), "恢复最旧备份后源备份文件仍然存在（未被安全备份清理）")
        check(result["restored"] == oldest.name, "返回的 restored 为选中的最旧备份")
        safety = database.BACKUP_DIR / result["safety_backup"]
        check(safety.exists() and safety.name.startswith("zyerp_safety_"),
              "恢复前安全备份使用独立前缀且存在")
        with database.connect() as conn:
            names = {r["name"] for r in conn.execute("SELECT name FROM products").fetchall()}
            sessions = conn.execute("SELECT COUNT(*) AS c FROM sessions").fetchone()["c"]
        check("恢复前已有产品" in names and "恢复后应消失产品" not in names,
              "恢复后数据回到备份时点")
        check(sessions == 0, "恢复后 sessions 被清空")

        # 手动/安全备份不占定时备份名额
        manual2 = database.backup_database(kind="manual")
        timed_count = len([p for p in database.BACKUP_DIR.glob("zyerp_*.db")
                           if database.BACKUP_NAME_RE.match(p.name)])
        check(timed_count == 30 and manual2.exists() and safety.exists(),
              "新增手动/安全备份不占用 30 份定时备份名额")

        # 自动备份只清理定时命名文件
        auto = database.backup_database(kind="auto")
        remaining = [p for p in database.BACKUP_DIR.glob("zyerp_*.db")
                     if database.BACKUP_NAME_RE.match(p.name)]
        check(auto.exists() and len(remaining) == 30 and not oldest.exists(),
              "自动备份保留 30 份定时备份并清理最旧定时文件")
        check(manual.exists() and manual2.exists() and safety.exists(),
              "自动清理不删除手动备份与安全备份")

        # 损坏/非 SQLite 文件被拒绝
        bad = database.BACKUP_DIR / "zyerp_bad_test.db"
        bad.write_bytes(b"not a sqlite database")
        status = None
        try:
            database.restore_backup(bad.name)
        except HTTPException as exc:
            status = exc.status_code
        check(status == 400, "损坏备份被 400 拒绝")
        check(database.DB_PATH.exists(), "损坏备份拒绝后当前库仍存在")
    finally:
        database.DB_PATH, database.DATA_DIR, database.BACKUP_DIR = old_db, old_data, old_backups
        shutil.rmtree(str(work), ignore_errors=True)

    print("\nBACKUP RETENTION: %d passed, %d failed" % (_passed, len(_failed)))
    if _failed:
        print("FAILED CHECKS:")
        for item in _failed:
            print("  - " + item)
    return 0 if not _failed else 1


if __name__ == "__main__":
    sys.exit(main())
