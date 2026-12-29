# -*- coding: utf-8 -*-
"""批量新增产品（同名多重量）专项回归。

离屏 PyQt5 + 隔离临时副本/临时数据库，不写正式 data。
用法：
    $env:QT_QPA_PLATFORM='offscreen'
    D:\\ALL_project\\ZYERP\\.venv38\\Scripts\\python.exe tests\\test_product_batch_add.py
"""
import os
import shutil
import socket
import sys
import tempfile
import traceback

os.environ["QT_QPA_PLATFORM"] = "offscreen"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY_FILES = ["version.py", "main.py", "common.py", "auth.py", "schemas.py", "database.py", "inspection_api.py", "excel_export.py", "security.py", "run_server.py", "print_screenshot.py"]
DIRS = ["static", "desktop", "templates", "api", "services"]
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


def copy_project(work):
    for name in PY_FILES:
        shutil.copy2(os.path.join(ROOT, name), os.path.join(work, name))
    for name in DIRS:
        shutil.copytree(os.path.join(ROOT, name), os.path.join(work, name),
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for name in ("data", "backups", "out"):
        os.makedirs(os.path.join(work, name), exist_ok=True)


def free_port(start=8260, end=8300):
    for port in range(start, end):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", port))
            s.close()
            return port
        except OSError:
            s.close()
    raise RuntimeError("no free port")


def main():
    work = tempfile.mkdtemp(prefix="zyerp_product_batch_")
    copy_project(work)
    port = free_port()
    os.chdir(work)
    sys.path.insert(0, work)
    errors = []
    try:
        from PyQt5.QtCore import QTimer
        from PyQt5.QtWidgets import QApplication, QLineEdit, QPushButton

        import desktop.app as dapp
        from desktop.api_client import ApiError
        from desktop.pages.settings_page import _parse_product_spec_texts
        from desktop.widgets import dialogs as _dlg

        _dlg.info = lambda *a, **k: None
        _dlg.warn = lambda *a, **k: None
        _dlg.error = lambda *a, **k: errors.append(a)
        _dlg.confirm = lambda *a, **k: True
        _dlg.prompt_text = lambda *a, **k: ""

        # 解析函数：忽略空输入、拦截非法/重复/全空/超过6个重量
        check(_parse_product_spec_texts(["5", "", " 10 ", "7.5"]) == [5.0, 10.0, 7.5],
              "桌面端重量解析忽略空白输入并保留有值重量")
        for texts, keyword in (
            (["", "  "], "至少填写一个重量"),
            (["5", "5.0"], "不能重复"),
            (["5.004", "5.00"], "不能重复"),
            (["0"], "大于 0"),
            (["-2"], "大于 0"),
            (["abc"], "必须是数字"),
            (["1", "2", "3", "4", "5", "6", "7"], "最多只能录入"),
        ):
            msg = ""
            try:
                _parse_product_spec_texts(texts)
            except ValueError as exc:
                msg = str(exc)
            check(keyword in msg, "重量校验：%s" % keyword)

        ctx = dapp.build_context([], start_server=True, port=port)
        try:
            ctx.api.login("admin", "admin123")

            def products_named(name):
                rows = ctx.api.get("/api/products", params={"include_inactive": 1}) or []
                return [p for p in rows if p.get("name") == name]

            def expect_error(method, path, payload):
                try:
                    getattr(ctx.api, method)(path, payload)
                except ApiError as exc:
                    return exc
                return None

            # 批量接口：多重量一次创建，其他资料共用
            res = ctx.api.post("/api/products/batch", {
                "name": "批量测试米",
                "spec_kg_list": [5, 10, 7.5],
                "standard": "GB/T19266",
                "eagle_mark": True,
                "quality_grade": "优质一等",
            })
            batch_rows = products_named("批量测试米")
            check(res.get("ok") is True and len(res.get("products") or []) == 3
                  and len(batch_rows) == 3, "批量接口一次创建同名三个重量产品")
            check(sorted(round(float(p["spec_kg"]), 2) for p in batch_rows) == [5.0, 7.5, 10.0]
                  and len({p["id"] for p in batch_rows}) == 3,
                  "批量创建的不同重量产品拥有独立 ID")
            check(all(p["eagle_mark"] and p["standard"] == batch_rows[0]["standard"]
                      and p["quality_grade"] == batch_rows[0]["quality_grade"]
                      and abs(float(p["spec_jin"]) - round(float(p["spec_kg"]) * 2, 2)) < 1e-9
                      for p in batch_rows), "批量创建产品共用标准、鹰标和质量等级")

            # 批量接口：空列表、重复重量、非正数、超过上限拦截
            exc = expect_error("post", "/api/products/batch", {
                "name": "批量空重量", "spec_kg_list": [], "standard": "GB/T19266",
            })
            check(exc is not None and exc.status == 400 and "至少填写一个重量" in exc.message
                  and not products_named("批量空重量"), "批量接口拦截空重量列表")
            exc = expect_error("post", "/api/products/batch", {
                "name": "批量重复重量", "spec_kg_list": [5, 5.0], "standard": "GB/T19266",
            })
            check(exc is not None and exc.status == 400 and "不能重复" in exc.message
                  and not products_named("批量重复重量"), "批量接口拦截同一批重复重量")
            exc = expect_error("post", "/api/products/batch", {
                "name": "批量非法重量", "spec_kg_list": [0], "standard": "GB/T19266",
            })
            check(exc is not None and exc.status == 400 and "大于 0" in exc.message
                  and not products_named("批量非法重量"), "批量接口拦截非正数重量")
            exc = expect_error("post", "/api/products/batch", {
                "name": "批量超限重量", "spec_kg_list": [1, 2, 3, 4, 5, 6, 7], "standard": "GB/T19266",
            })
            check(exc is not None and exc.status == 400 and "最多只能录入 6 个重量" in exc.message
                  and not products_named("批量超限重量"), "批量接口拦截超过 6 个重量")

            # 批量接口：与已有同重量冲突时整批回滚
            ctx.api.post("/api/products/batch", {
                "name": "批量冲突米", "spec_kg_list": [5],
                "standard": "GB/T19266", "eagle_mark": False, "quality_grade": "优质一等",
            })
            exc = expect_error("post", "/api/products/batch", {
                "name": "批量冲突米", "spec_kg_list": [5, 10],
                "standard": "GB/T19266", "eagle_mark": False, "quality_grade": "优质一等",
            })
            conflict_rows = products_named("批量冲突米")
            check(exc is not None and exc.status == 400 and "同名称同规格的产品已存在" in exc.message
                  and [round(float(p["spec_kg"]), 2) for p in conflict_rows] == [5.0],
                  "批量接口遇到已有重量冲突时整批回滚")

            win = dapp.open_main_window(ctx)
            win.show()
            ctx.app.processEvents()
            win.switch_module("settings", force=True)
            page = win.current_page()
            page.refresh()
            ctx.app.processEvents()

            # 电脑端新增产品弹窗：最多点击 5 次增加重量，空白重量不录入
            def drive_add_dialog():
                dlg = QApplication.activeModalWidget()
                if dlg is None:
                    check(False, "电脑端新增产品弹窗已打开")
                    return
                edits = dlg.findChildren(QLineEdit)
                weight_edits = [e for e in edits if "留空不录入" in e.placeholderText()]
                name_edits = [e for e in edits if not e.isReadOnly()
                              and "留空不录入" not in e.placeholderText()]
                add_btn = next((b for b in dlg.findChildren(QPushButton)
                                if "添加重量" in b.text()), None)
                check(len(weight_edits) == 1 and add_btn is not None and add_btn.isEnabled(),
                      "电脑端新增产品默认 1 个重量输入框和添加按钮")
                for _ in range(8):
                    if add_btn is not None:
                        add_btn.click()
                weight_edits = [e for e in dlg.findChildren(QLineEdit)
                                if "留空不录入" in e.placeholderText()]
                check(len(weight_edits) == 6 and add_btn is not None and not add_btn.isEnabled(),
                      "电脑端添加重量最多点击 5 次并禁用按钮")
                name_edits[0].setText("电脑端批量米")
                weight_edits[0].setText("5")
                weight_edits[1].setText("10")
                weight_edits[2].setText("")
                weight_edits[3].setText("7.5")
                dlg.accept()

            errors[:] = []
            QTimer.singleShot(0, drive_add_dialog)
            page._add_product_dialog()
            ctx.app.processEvents()
            desktop_rows = products_named("电脑端批量米")
            check(not errors and sorted(round(float(p["spec_kg"]), 2) for p in desktop_rows) == [5.0, 7.5, 10.0],
                  "电脑端新增产品弹窗按填写的重量批量创建并忽略空白重量")
            check(all(p["name"] == "电脑端批量米" for p in desktop_rows),
                  "电脑端批量创建的产品共用同一名称")
            check(any(r.get("name") == "电脑端批量米" for r in page._products),
                  "电脑端新增批量产品后刷新产品列表")

            # 编辑产品弹窗保持单重量，不出现添加重量按钮
            edit_row = desktop_rows[0]
            def inspect_edit_dialog():
                dlg = QApplication.activeModalWidget()
                if dlg is None:
                    check(False, "电脑端编辑产品弹窗已打开")
                    return
                has_add = any("添加重量" in b.text() for b in dlg.findChildren(QPushButton))
                check(not has_add, "电脑端编辑产品弹窗不显示添加重量按钮")
                dlg.reject()

            QTimer.singleShot(0, inspect_edit_dialog)
            check(page._product_dialog(edit_row) is None, "电脑端编辑产品弹窗取消后不提交")

            # 网页端新增产品表单结构检查
            with open(os.path.join(work, "static", "admin.html"), "r", encoding="utf-8") as fh:
                admin_html = fh.read()
            check('id="pSpecRows"' in admin_html and 'id="addWeightBtn"' in admin_html
                  and "重量为空的输入框不会录入" in admin_html,
                  "网页端新增产品表单包含多重量输入区和添加重量按钮")
            check("MAX_PRODUCT_WEIGHT_ADDS = 5" in admin_html
                  and "spec_kg_list: specs" in admin_html
                  and "/api/products/batch" in admin_html
                  and "resetProductWeightInputs" in admin_html,
                  "网页端表单限制新增 5 次、忽略空重量并调用批量接口")
        finally:
            try:
                win.close()
            except Exception:
                pass
            try:
                if getattr(ctx, "stop_backend", None):
                    ctx.stop_backend()
            except Exception:
                pass
    except Exception:
        traceback.print_exc()
        _failed.append("异常")
    finally:
        try:
            shutil.rmtree(work, ignore_errors=True)
        except Exception:
            pass

    print("\nPRODUCT BATCH ADD: %d passed, %d failed" % (_passed, len(_failed)))
    return 1 if _failed else 0


if __name__ == "__main__":
    sys.exit(main())
