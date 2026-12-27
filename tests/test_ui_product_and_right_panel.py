# -*- coding: utf-8 -*-
"""产品搜索下拉与右侧栏双击回归测试（离屏 PyQt5，不依赖服务/网络）。

用法：
    python tests\\test_ui_product_and_right_panel.py
"""
import os
import sys

os.environ["QT_QPA_PLATFORM"] = "offscreen"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from PyQt5.QtWidgets import QApplication

from desktop.widgets.product_combo import ProductCombo
from desktop.widgets.right_panel import RightPanel

_passed = [0]
_failed = [0]


def check(cond, label):
    if cond:
        _passed[0] += 1
        print("  [OK] " + label)
    else:
        _failed[0] += 1
        print("  [FAIL] " + label)


def make_products():
    return [
        {"id": 1, "name": "五常稻花香2号", "spec_kg": 10, "spec_jin": 20,
         "standard": "GB/T19266", "eagle_mark": True, "quality_grade": "一等"},
        {"id": 2, "name": "珍珠米", "spec_kg": 25, "spec_jin": 50,
         "standard": "GB/T1354", "eagle_mark": False, "quality_grade": "二等"},
        {"id": 3, "name": "糯米", "spec_kg": 5, "spec_jin": 10,
         "standard": "GB/T1354", "eagle_mark": False, "quality_grade": "一等"},
    ]


def displayed_products(combo):
    out = []
    for i in range(combo.count()):
        out.append(combo.itemData(i))
    return out


def test_product_combo(app):
    products = make_products()
    combo = ProductCombo()
    received = []
    combo.product_changed.connect(lambda p: received.append(p))

    combo.set_products(products)
    app.processEvents()
    cur = combo.current_product()
    check(combo.count() == 3, "set_products 后显示 3 个产品")
    check(isinstance(cur, dict) and cur.get("id") == 1, "set_products 后 current_product 为第一个产品")

    # 输入关键字过滤
    combo.setEditText("珍珠")
    app.processEvents()
    shown = displayed_products(combo)
    check(combo.count() == 1 and all("珍珠" in p.get("name", "") for p in shown),
          "输入关键字“珍珠”后下拉只显示匹配项")
    check(combo.currentText() == "珍珠", "输入关键字后编辑框保留输入文本")
    cur = combo.current_product()
    check(cur is None or cur.get("id") != 1,
          "输入关键字过滤后 current_product 不返回不匹配的旧产品")

    # 从下拉选择过滤后的匹配项（索引 0 从未选中变为选中）
    combo.setCurrentIndex(0)
    app.processEvents()
    cur = combo.current_product()
    check(isinstance(cur, dict) and cur.get("id") == 2 and cur.get("name") == "珍珠米",
          "从下拉选择过滤项后 current_product 为珍珠米")
    check(bool(received) and received[-1].get("id") == 2 and received[-1].get("name") == "珍珠米",
          "从下拉选择过滤项后 product_changed 收到珍珠米")

    # 多匹配时选择非首项
    received.clear()
    combo.setEditText("米")
    app.processEvents()
    shown_names = [p.get("name") for p in displayed_products(combo)]
    check(combo.count() == 2 and set(shown_names) == {"珍珠米", "糯米"},
          "输入关键字“米”后过滤出含米的匹配产品")
    target_idx = [i for i in range(combo.count()) if combo.itemData(i).get("id") == 3][0]
    combo.setCurrentIndex(target_idx)
    app.processEvents()
    cur = combo.current_product()
    check(isinstance(cur, dict) and cur.get("id") == 3 and cur.get("name") == "糯米",
          "过滤结果中选择非首项后 current_product 正确")
    check(len(received) == 1 and received[-1].get("id") == 3,
          "过滤结果中选择非首项后 product_changed 收到正确产品")

    # 选中后编辑框回显不应重新触发过滤清空选择
    combo.setEditText(combo.itemText(target_idx))
    app.processEvents()
    check(combo.current_product() is not None and combo.current_product().get("id") == 3,
          "选中项显示文本回写编辑框不会破坏当前选择")

    # 清空文本恢复全部产品
    combo.setEditText("")
    app.processEvents()
    check(combo.count() == 3, "清空文本后恢复显示全部 3 个产品")
    check(combo.currentText() == "", "清空文本后编辑框为空")

    # set_product_id 选中指定产品
    combo.set_product_id(2)
    app.processEvents()
    cur = combo.current_product()
    check(isinstance(cur, dict) and cur.get("id") == 2 and cur.get("name") == "珍珠米",
          "set_product_id 选中指定产品")
    check("珍珠米" in combo.currentText(), "set_product_id 后编辑框显示指定产品文本")

    # 过滤状态下 set_product_id 也能恢复完整列表并选中
    combo.setEditText("糯米")
    app.processEvents()
    combo.set_product_id(1)
    app.processEvents()
    cur = combo.current_product()
    check(combo.count() == 3 and isinstance(cur, dict) and cur.get("id") == 1,
          "过滤状态下 set_product_id 恢复全部产品并选中指定 id")

    combo.deleteLater()
    app.processEvents()


def test_right_panel(app):
    panel = RightPanel()
    rows = [
        {"batch_no": "B001", "variety": "稻花香", "qty": 1.5},
        {"batch_no": "B002", "variety": "珍珠米", "qty": 2.0},
        {"batch_no": "B003", "variety": "糯米", "qty": 3.5},
    ]
    columns = [
        {"key": "batch_no", "title": "批次号"},
        {"key": "variety", "title": "品种"},
        {"key": "qty", "title": "数量"},
    ]
    activated = []
    table = panel.add_table("可用原粮批次", rows, columns, on_activate=lambda r: activated.append(r))
    check(table.rowCount() == 3 and table.columnCount() == 3, "add_table 正确填充行与列")

    try:
        table.cellDoubleClicked.emit(1, 0)
        app.processEvents()
        err = None
    except Exception as exc:  # noqa: BLE001
        err = exc
    check(err is None, "cellDoubleClicked 不抛 AttributeError 等异常")
    check(len(activated) == 1 and activated[0] is rows[1],
          "双击第 2 行回调收到 rows[1]")

    # 越界行不回调
    for bad_row in (-1, 3, 99):
        table.cellDoubleClicked.emit(bad_row, 0)
    app.processEvents()
    check(len(activated) == 1, "越界行双击不触发回调")

    # 可点击列表 itemDoubleClicked 行为保持正确
    list_activated = []
    widget = panel.add_clickable_list(
        "最近批次", rows, lambda r: r.get("batch_no", ""),
        on_activate=lambda r: list_activated.append(r),
    )
    widget.itemDoubleClicked.emit(widget.item(2))
    app.processEvents()
    check(len(list_activated) == 1 and list_activated[0].get("batch_no") == rows[2]["batch_no"],
          "add_clickable_list 双击条目回调收到对应行")

    panel.deleteLater()
    app.processEvents()


def main():
    app = QApplication.instance() or QApplication([])
    print("[ProductCombo]")
    test_product_combo(app)
    print("[RightPanel]")
    test_right_panel(app)
    total = _passed[0] + _failed[0]
    print("\n%s: %d/%d passed, %d failed" % (
        "ALL PASSED" if _failed[0] == 0 else "FAILED", _passed[0], total, _failed[0]))
    return 0 if _failed[0] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
