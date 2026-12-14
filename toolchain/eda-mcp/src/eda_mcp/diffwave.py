# 作者：vick 邮箱：ykun@yk9811.com

"""N 份波形的首分歧定位（本地 WaveSource，FST/VCD）。

回归调试第一入口：给同一设计的多份波形（典型是 pass/fail 两份），找出第一个
不再一致的时刻与最早分歧的信号——最早分歧者才是嫌疑人。

口径：
- 信号对齐：默认以第一份文件的信号表为准；某信号在 >=2 份文件里存在才参与，
  缺失/位宽不符/无公共窗口一律报不可比较，绝不返回“相同”；
- 值比较：四值位串字面比较（x/z 参与，两个 x 视为一致），实数按数值；
- 时间：先按各文件 timescale 归一到公共最小单位，不能无损失归一则显式报错；
- 时钟模式：先核对各文件公共窗口内沿序列，不一致报首个失配沿；一致才在该沿比较。
"""

import fnmatch
from typing import Dict, List, Optional, Sequence, Tuple

__all__ = ["compare_sources"]

def _norm_value(raw):
    if raw is None:
        return ("n", None)
    text = str(raw).strip().lower()
    if text.startswith("r"):
        try:
            return ("r", round(float(text[1:]), 12))
        except ValueError:
            return ("b", text)
    if text.startswith("b"):
        return ("b", text[1:].replace("_", ""))
    return ("b", text)


def _value_at(changes, tick, sample="post"):
    """取采样值：post=<= tick 最近值；pre=严格早于 tick 的最近值（沿前快照）。"""
    best = None
    for time, value in changes:
        if (time <= tick if sample == "post" else time < tick):
            best = value
        else:
            break
    return best


def compare_sources(sources, signals=None, signal_filter=None, clock=None,
                    start=None, end=None, max_report=50,
                    edge="posedge", sample="post"):
    """N 份 WaveSource 的首分歧（方案 §7.5）；时间单位先归一，不返回“相同”当不可比。

    返回 status=ok/not_comparable；not_comparable 带 reason 与 detail。
    - 信号缺失、位宽不符、无公共时间范围 → not_comparable，不返回“相同”；
    - 时钟模式先核对各文件沿序列，不一致报 first_mismatch_edge；
    - 所有文件时间先按 timescale 归一到公共最小单位，不能无精度损失归一则报错。
    """
    if len(sources) < 2:
        return {"status": "not_comparable", "reason": "need_two_files",
                "detail": "至少需要两份波形"}
    labels = [getattr(src, "path", getattr(src, "format", "?")) for src in sources]
    scales = [src.timescale for src in sources]
    target_fs = min(scale.tick_fs for scale in scales)
    factors = []
    for scale in scales:
        if (scale.tick_fs / target_fs).denominator != 1:
            return {"status": "not_comparable", "reason": "time_unit_not_convertible",
                    "detail": "时间单位无法无精度损失归一：%s" % scale.label()}
        factors.append(int(scale.tick_fs / target_fs))

    first = sources[0]
    base = first.signals()
    if signals:
        candidates = [name for name in signals]
    else:
        candidates = [sig.hier for sig in base]
    if signal_filter:
        import fnmatch
        pat = signal_filter if any(ch in signal_filter for ch in "*?[") else "*%s*" % signal_filter
        candidates = [name for name in candidates
                      if fnmatch.fnmatch(name, pat)
                      or fnmatch.fnmatch(name.rsplit(".", 1)[-1], pat)]
    if clock and clock not in candidates:
        candidates = [clock] + candidates
    if not candidates:
        return {"status": "not_comparable", "reason": "no_signals",
                "detail": "没有可比较的信号（filter/signals 为空）"}

    for name in candidates:
        present = []
        widths = set()
        for index, src in enumerate(sources):
            hit = None
            for sig in src.signals():
                if sig.hier == name:
                    hit = sig
                    break
            present.append(hit is not None)
            if hit is not None:
                widths.add(hit.width)
        if not all(present):
            missing_in = labels[present.index(False)] if False in present else "?"
            return {"status": "not_comparable", "reason": "signal_missing",
                    "detail": "信号 %s 不在 %s 里" % (name, missing_in)}
        if len(widths) > 1:
            return {"status": "not_comparable", "reason": "width_mismatch",
                    "detail": "信号 %s 位宽不一致：%s" % (name, sorted(widths))}

    starts = [src.info().get("start_time") for src in sources]
    ends = [src.info().get("end_time") for src in sources]
    if any(item is None for item in starts) or any(item is None for item in ends):
        return {"status": "not_comparable", "reason": "no_time_bounds",
                "detail": "无法取得公共时间范围"}
    common_start = max(int(start) * factor for start, factor in zip(starts, factors))
    common_end = min((int(item) + 1) * factor for item, factor in zip(ends, factors))
    if start is not None:
        common_start = max(common_start, int(start))
    if end is not None:
        common_end = min(common_end, int(end))
    if common_end <= common_start:
        return {"status": "not_comparable", "reason": "no_common_window",
                "detail": "没有公共时间范围（[%s, %s)）" % (common_start, common_end)}

    changes_by_file = {}
    for index, src in enumerate(sources):
        for name in candidates:
            wave = src.wave([name], 0, None)[0]
            changes_by_file.setdefault(name, []).append(
                [(tick * factors[index], value) for tick, value in wave.changes])

    edges = None
    if clock:
        edge_sets = []
        if edge not in ("posedge", "negedge"):
            return {"status": "not_comparable", "reason": "bad_edge",
                    "detail": "diff 时钟沿方向只能是 posedge/negedge：%r" % edge}
        for index, src in enumerate(sources):
            wave = src.wave([clock], 0, None)[0]
            from .sampling import find_edges
            # 先归一到公共时间基准，再严格按 [start,end) 过滤：find_edges 的窗口
            # 用整数 native tick，窗口边界不是 factor 整数倍时会带进窗口外的沿。
            normalized = [tick * factors[index] for tick, _pre, _post in
                          find_edges(wave.changes, common_start // factors[index],
                                     (common_end // factors[index]) + 1, edge)]
            edge_sets.append([tick for tick in normalized
                              if common_start <= tick < common_end])
        edges = edge_sets[0]
        for index, other in enumerate(edge_sets[1:], 1):
            mismatch = None
            for tick, compare_tick in zip(edges, other):
                if tick != compare_tick:
                    mismatch = (tick, compare_tick)
                    break
            if mismatch is None and len(edges) != len(other):
                mismatch = (edges[min(len(edges), len(other)):][:1] or [None])[0], \
                    (other[min(len(edges), len(other)):][:1] or [None])[0]
            if mismatch is not None:
                return {"status": "not_comparable", "reason": "clock_edge_mismatch",
                        "first_mismatch_edge": mismatch,
                        "detail": "时钟沿序列不一致：%s vs %s" % (labels[0], labels[index])}
        # 时钟模式：公共窗口内没有任何有效沿时没有可比点，必须显式报未比较，
        # 不能因为“没有找到分歧”就返回相同。
        if not edges:
            return {"status": "not_comparable", "reason": "no_valid_edges",
                    "detail": "公共窗口 [%s, %s) 内没有有效 %s 沿，未比较"
                              % (common_start, common_end, edge)}

    if edges is not None:
        times = edges
    else:
        # 事件模式：公共窗口起点的 post 值也要纳入比较（此前没有跳变就漏比）。
        # 显式窗口是 [start,end)：起点纳入，end 及其后事件排除。
        times = sorted({common_start} | {
            tick for items in changes_by_file.values() for per in items
            for tick, _v in per if common_start <= tick < common_end})

    rows = []
    compared = 0
    skipped = 0
    for name in candidates:
        per_file = changes_by_file[name]
        compared += 1
        first_diff = None
        for tick in times:
            keys = [_norm_value(_value_at(per_file[index], tick, sample))
                    for index in range(len(sources))]
            if len(set(keys)) > 1:
                first_diff = tick
                break
        if first_diff is None:
            continue
        values = [_value_at(per_file[index], first_diff, sample)
                  for index in range(len(sources))]
        rows.append({"hier": name, "time": first_diff, "values": values})
    rows.sort(key=lambda row: row["time"])
    groups = None
    if rows and len(sources) > 2:
        top = rows[0]
        clusters = {}
        for index, value in enumerate(top["values"]):
            clusters.setdefault(_norm_value(value), []).append(index)
        if len(clusters) > 1:
            groups = {"signal": top["hier"], "time": top["time"],
                      "clusters": [{"files": idx, "value": top["values"][idx[0]]}
                                   for idx in clusters.values()]}
    return {
        "status": "ok",
        "files": labels,
        "window": {"start": common_start, "end": common_end},
        "clock": clock,
        "edge": edge if clock else None,
        "sample": sample if clock else None,
        "compared": compared,
        "skipped": skipped,
        "first_divergence": rows[0]["time"] if rows else None,
        "diverging_signals": len(rows),
        "signals": rows[:max_report],
        "truncated_report": len(rows) > max_report,
        "groups": groups,
    }

