# 作者：vick 邮箱：ykun@yk9811.com

"""纯波形状态转移（方案 §7.6）：从 join.py 抽出的无 NPI、无驱动值版本。

- 不给 clock：按状态寄存器原始值变序列报告，sampling=value_change；
- 给 clock：只在指定沿采样，sampling=clock_edge（沿口径复用 sampling.find_edges，§7.3.1）；
- 输出 from/to/count/first_time；x/z 原样显示并单独计数；不做 enum 映射、不推断可达性。
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from .sampling import find_edges, pre_post, window
from .wave_source import WaveSource

__all__ = ["state_transitions"]


def _display(value: Optional[str]) -> str:
    return "missing" if value is None else value


def state_transitions(source: WaveSource, signal: str,
                      clock: Optional[str] = None, edge: Optional[str] = None,
                      start: Optional[int] = None, end: Optional[int] = None,
                      limit: int = 200, sample: str = "post") -> dict:
    """返回状态转移表与汇总；signal 不存在抛 KeyError，x/z 单独计数。

    §7.3.1：不给 clock 时拒绝显式 --edge；给 clock 时 edge 缺省 posedge，
    sample=post（沿后快照）或 pre（沿前快照），与 extract 共用同一实现。
    """
    if sample not in ("pre", "post"):
        raise ValueError("sample 只能是 pre/post：%r" % sample)
    if not clock and edge is not None:
        raise ValueError("没有 --clock 时不能指定 --edge（只有时钟沿才有沿参数）")
    effective_edge = edge or "posedge"
    if effective_edge not in ("posedge", "negedge"):
        raise ValueError("edge 只能是 posedge/negedge：%r" % effective_edge)
    begin, finish = window(source, start, end)
    wave = source.wave([signal], 0, None)[0]
    if not wave.found:
        raise KeyError("波形里没有状态信号：%s" % signal)
    if clock:
        clock_wave = source.wave([clock], 0, None)[0]
        if not clock_wave.found:
            raise KeyError("波形里没有时钟：%s" % clock)
        edges = [tick for tick, _pre, _post in
                 find_edges(clock_wave.changes, begin, finish, effective_edge)]
        samples: List[Tuple[int, Optional[str]]] = []
        for tick in edges:
            pre, post = pre_post(wave.changes, tick)
            samples.append((tick, post if sample == "post" else pre))
        sampling = "clock_edge"
    else:
        samples = [(tick, value) for tick, value in wave.changes
                   if begin <= tick < finish]
        sampling = "value_change"

    transitions: Dict[Tuple[str, str], dict] = {}
    for index in range(1, len(samples)):
        previous = _display(samples[index - 1][1])
        current = _display(samples[index][1])
        if previous == current:
            continue
        key = (previous, current)
        if key not in transitions:
            transitions[key] = {"from": previous, "to": current, "count": 0,
                                "first_time": samples[index][0]}
        transitions[key]["count"] += 1
    rows = sorted(transitions.values(), key=lambda row: row["first_time"])
    x_entries = sum(1 for row in rows
                    if any(ch in row["from"] + row["to"] for ch in "xz"))
    truncated = len(rows) > limit
    return {
        "signal": wave.resolved or signal,
        "sampling": sampling,
        "edge": effective_edge if clock else None,
        "sample": sample if clock else None,
        "clock": clock,
        "window": {"start": begin, "end": finish},
        "changes": len(wave.changes),
        "transitions": rows[:limit],
        "count": len(transitions),
        "x_entries": x_entries,
        "truncated": truncated,
        "skip_note": "首末状态缺前值时不造转移；x/z 原样显示，不推断可达性",
    }
