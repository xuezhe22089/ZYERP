# -*- coding: utf-8 -*-
"""检斤单拆分（拆车）纯逻辑模块。

规则与旧版演示工作簿 VBA（模块1.bas）核对一致：
- 以 0.01 吨为最小单位（整数分）拆分，避免浮点误差；
- 单车净重上限 40.00 吨；总吨数不超过 40 吨时不拆分；
- 前 n-1 车在「给后续车辆留足至少 0.01 吨」的区间内随机分配，最后一车取余数；
- 总数量（吨）和总金额（元）都是实际值，同时固定；皮重不参与重量和金额；
- 重量按 0.01 吨整数拆分，每车最多 40.00 吨，最后一车取余数；
- 前 n-1 车按标准吨价算金额，最后一车金额 = 总金额 - 前面累计金额；
- 最后一车单价 = 最后一车金额 ÷ 最后一车重量，用最后一车单价吸收尾差，
  保证各车重量合计等于总数量、各车金额合计等于总金额；
- 总价款必须为正数，且足够覆盖前面各车按标准吨价计算的金额；否则在返回结果的
  error 字段给出原因，调用方不得展示或保存该清单；
- 皮重取两位小数，最小/最大填反自动交换，下限不大于 0 时修正为 0.01；
  同批各车皮重互不重复，并避开同日已用皮重；最多尝试 800 次。

本模块不依赖 PyQt5，便于离屏单测。兼容 Python 3.8。
"""

import random
from typing import List, Optional, Sequence

MAX_CAR_TONS = 40.00
FEN_PER_TON = 100
MAX_CAR_FEN = int(MAX_CAR_TONS * FEN_PER_TON)
MAX_TARE_ATTEMPTS = 800
TARE_EPS = 1e-6


def _as_float(value):
    """宽松转 float；None/空串/非数字返回 None。"""
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _round2(value):
    return round(float(value) + 0.0, 2)


def split_count(total_tons):
    """返回拆分车辆数；总吨数不超过 40 吨时返回 1（不拆分）。"""
    total = _as_float(total_tons)
    if total is None or total <= 0:
        return 0
    total_fen = int(round(total * FEN_PER_TON))
    if total_fen <= MAX_CAR_FEN:
        return 1
    return (total_fen + MAX_CAR_FEN - 1) // MAX_CAR_FEN


def gen_split_weights(total_tons, n, rng=None):
    """按 0.01 吨整数单位生成各车重量（吨），返回长度 n 的列表。

    每车 0.01~40.00 吨，合计精确等于总吨数；最后一车为余数。
    """
    if n <= 0:
        return []
    rng = rng or random.Random()
    total_fen = int(round(float(total_tons) * FEN_PER_TON))
    weights_fen = []
    rem = total_fen
    for i in range(1, n):
        lo = rem - MAX_CAR_FEN * (n - i)
        if lo < 1:
            lo = 1
        hi = rem - (n - i)
        if hi > MAX_CAR_FEN:
            hi = MAX_CAR_FEN
        if hi < lo:
            hi = lo
        pick = lo + int(rng.random() * (hi - lo + 1))
        if pick > hi:
            pick = hi
        if pick < lo:
            pick = lo
        weights_fen.append(pick)
        rem -= pick
    weights_fen.append(rem)
    return [fen / float(FEN_PER_TON) for fen in weights_fen]


def normalize_tare_range(tare_min, tare_max):
    """规范化皮重范围。

    返回 (lo, hi) 或 None（最小/最大任一为空或非数字时，皮重全部为 0）。
    填反自动交换；下限不大于 0 时修正为 0.01。
    """
    lo = _as_float(tare_min)
    hi = _as_float(tare_max)
    if lo is None or hi is None:
        return None
    if lo > hi:
        lo, hi = hi, lo
    if lo <= 0:
        lo = 0.01
    return _round2(lo), _round2(hi)


def _tare_in_list(tare, used):
    for old in used:
        if abs(float(old) - tare) < TARE_EPS:
            return True
    return False


def gen_split_tares(n, tare_min, tare_max, used_tares=None, rng=None):
    """生成本批各车皮重（吨，两位小数）。

    - 最小/最大任一为空或非数字：全部返回 0；
    - 避开同批已生成皮重与 used_tares 中同日已用皮重；
    - 单车最多尝试 MAX_TARE_ATTEMPTS 次，仍失败时按 VBA 行为回退为范围内随机值。
    """
    if n <= 0:
        return []
    rng = rng or random.Random()
    t_range = normalize_tare_range(tare_min, tare_max)
    if t_range is None:
        return [0.0] * n
    lo, hi = t_range
    used = [float(x) for x in (used_tares or [])]
    tares = []
    for _ in range(n):
        picked = None
        for _attempt in range(MAX_TARE_ATTEMPTS):
            t = _round2(lo + rng.random() * (hi - lo))
            if t < lo:
                t = lo
            if t > hi:
                t = hi
            if _tare_in_list(t, tares) or _tare_in_list(t, used):
                continue
            picked = t
            break
        if picked is None:
            picked = _round2(lo + rng.random() * (hi - lo))
            if picked < lo:
                picked = lo
            if picked > hi:
                picked = hi
        tares.append(picked)
        used.append(picked)
    return tares


def build_split(total_tons, ton_price, tare_min=None, tare_max=None,
                used_tares=None, rng=None, total_amount=None):
    """生成完整拆分清单。

    参数:
        total_tons: 总数量（吨）
        ton_price: 标准吨价（元/吨）
        tare_min/tare_max: 皮重范围（吨，两位小数）
        used_tares: 同日已用皮重列表
        rng: 可注入的随机源（需提供 random() 方法），便于固定种子单测
        total_amount: 实际总金额（元）。传入时以它为准，最后一车金额补差；
            未传入时按总数量乘吨价计算（兼容旧调用）

    返回 dict:
        {
          "n": 车辆数,
          "total_tons": 总吨数,
          "ton_price": 标准吨价,
          "total_amount": 总金额（元）,
          "cars": [{"car_no", "tare", "weight", "unit_price", "amount"}, ...]
        }
    总数量不超过 40 吨时仍返回单车清单（n=1，不拆车），由调用方判断是否展示。
    """
    total = _as_float(total_tons)
    if total is None or total <= 0:
        return {"n": 0, "total_tons": 0.0, "ton_price": 0.0,
                "total_amount": 0.0, "cars": []}
    price = _as_float(ton_price)
    if price is None or price < 0:
        price = 0.0
    n = int(split_count(total))
    weights = gen_split_weights(total, n, rng=rng)
    tares = gen_split_tares(n, tare_min, tare_max, used_tares=used_tares, rng=rng)
    requested_amount = _as_float(total_amount)
    if requested_amount is not None and requested_amount <= 0:
        return {"n": 0, "total_tons": round(total, 3), "ton_price": round(price, 2),
                "total_amount": round(requested_amount, 2), "cars": [],
                "error": "总价款必须大于 0"}
    if requested_amount is not None and price <= 0:
        return {"n": 0, "total_tons": round(total, 3), "ton_price": round(price, 2),
                "total_amount": round(requested_amount, 2), "cars": [],
                "error": "标准吨价必须大于 0"}
    if requested_amount is not None:
        total_amount_value = round(requested_amount, 2)
    else:
        total_amount_value = round(total * price, 2)

    cars = []
    acc = 0.0
    for i, weight in enumerate(weights):
        if i < n - 1:
            amount = round(weight * price, 2)
            unit_price = round(price, 2)
        else:
            amount = round(total_amount_value - acc, 2)
            unit_price = round(amount / weight, 4) if weight else 0.0
        acc = round(acc + amount, 2)
        cars.append({
            "car_no": i + 1,
            "tare": tares[i],
            "weight": round(weight, 3),
            "unit_price": unit_price,
            "amount": amount,
        })
    result = {
        "n": n,
        "total_tons": round(total, 3),
        "ton_price": round(price, 2),
        "total_amount": total_amount_value,
        "cars": cars,
    }
    if requested_amount is not None and cars[-1]["amount"] <= 0:
        result["error"] = (
            "总价款过低：最后一车金额为 %.2f，请检查总价款或标准吨价" % cars[-1]["amount"]
        )
    return result


def car_gross(weight, tare):
    """毛重 = 净重 + 皮重。"""
    return round(float(weight) + float(tare or 0.0), 3)
