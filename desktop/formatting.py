# -*- coding: utf-8 -*-
"""桌面端共用的数值格式化函数，保持各页面原有显示精度和容错行为。"""
import math


def to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def fmt_qty2(value):
    """两位小数数量显示（入库、库存、生产页面）。"""
    return "%.2f" % to_float(value)


def fmt_three_trim(value):
    """最多三位小数并去除末尾零，非法值原样返回（检验、出库页面）。"""
    try:
        return ("%.3f" % float(value)).rstrip("0").rstrip(".")
    except (TypeError, ValueError):
        return str(value if value is not None else "")


def fmt_trim_number(value):
    """去除无意义小数尾零，整数不带 .0（产品规格显示）。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value if value is not None else "")
    if not math.isfinite(number):
        return str(value)
    if number == int(number):
        return str(int(number))
    return ("%.3f" % number).rstrip("0").rstrip(".")


def fmt_two(value):
    """两位小数显示，非法值原样返回（重量、金额字段）。"""
    try:
        return "%.2f" % float(value)
    except (TypeError, ValueError):
        return str(value if value is not None else "")