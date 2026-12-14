# 作者：vick 邮箱：ykun@yk9811.com

"""共享采样器（方案 §7.3.1）：只实现一次，extract/diff/fsm 后续共用。

规则：
- 内部一律整数 tick + 明确 timescale；窗口 [t0, t1)，t1 省略时包含最后一个事件；
- `pre(t)` = 严格早于 t 的最后值；`post(t)` = 不晚于 t 的最后值（先存 pre 快照，再应用
  同刻全部事件得到 post，不按信号遍历次序取中间态）；无历史值标 missing，不补 0；
- 只认时钟 pre→post 为 0→1（posedge）或 1→0（negedge）；初始化/未知过渡/同刻净零不计沿；
- `sample` 默认 post，`valid_sample` 默认 pre；valid=0 跳过，valid 的 x/z 与无历史值分开计数。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from .wave_source import Timescale, WaveSource

_ZERO = {"b0"}
_ONE = {"b1"}


@dataclass
class SampleConfig:
    edge: str = "posedge"
    sample: str = "post"
    valid_sample: str = "pre"
    valid: Optional[str] = None

    def semantics(self, timescale: Timescale) -> str:
        gate = ("valid_%s" % self.valid_sample) if self.valid else "no_valid"
        return "clock_edge:%s data:%s %s timescale:%s" % (
            self.edge, self.sample, gate, timescale.label())


def _is_zero(value) -> bool:
    return value in _ZERO


def _is_one(value) -> bool:
    return value in _ONE


def _histories(source: WaveSource, names: Sequence[str]) -> Dict[str, List[Tuple[int, str]]]:
    """每个信号的全量值变（含窗口前历史）；同刻事件按文件顺序保留。"""
    history = {}
    for name in names:
        # 用 wave() 的 seed + 窗口值变拼回全量历史：从 0 开始取，保证 pre(t) 有据可查。
        wave = source.wave([name], 0, None)[0]
        if not wave.found:
            raise KeyError("波形里没有信号：%s" % name)
        items = []
        for tick, value in wave.changes:
            items.append((tick, value))
        history[name] = items
    return history


def pre_post(history: Sequence[Tuple[int, str]], tick: int) -> Tuple[Optional[str], Optional[str]]:
    """(严格早于 tick 的最后值, 不晚于 tick 的最后值)；同刻多事件以最后一个为 post。"""
    pre = None
    post = None
    for time, value in history:
        if time < tick:
            pre = value
        if time <= tick:
            post = value
    return pre, post


def find_edges(history: Sequence[Tuple[int, str]], t0: int, t1: int,
               edge: str = "posedge") -> List[Tuple[int, str, str]]:
    """[(tick, pre, post)]：只认 0→1 / 1→0，初始化/未知/同刻净零不计。"""
    times = sorted({time for time, _value in history if t0 <= time < t1})
    edges = []
    for tick in times:
        pre, post = pre_post(history, tick)
        if pre is None or post is None:
            continue
        if edge == "posedge" and _is_zero(pre) and _is_one(post):
            edges.append((tick, pre, post))
        elif edge == "negedge" and _is_one(pre) and _is_zero(post):
            edges.append((tick, pre, post))
    return edges


def window(source: WaveSource, t0: Optional[int], t1: Optional[int]) -> Tuple[int, int]:
    info = source.info()
    start = int(info.get("start_time") or 0)
    end = info.get("end_time")
    begin = start if t0 is None else int(t0)
    finish = (int(end) + 1) if t1 is None and end is not None else (
        int(t1) if t1 is not None else begin + 1)
    return begin, finish


def extract(source: WaveSource, clock: str, nodes: Sequence[Tuple[str, str]],
            t0: Optional[int] = None, t1: Optional[int] = None,
            config: Optional[SampleConfig] = None) -> dict:
    """按共享规则逐沿导出节点序列。

    nodes = [(节点名, 层次路径)]；返回 beats/samples/skipped/semantics 等字段。
    """
    config = config or SampleConfig()
    if config.edge not in ("posedge", "negedge"):
        raise ValueError("edge 只能是 posedge/negedge：%r" % config.edge)
    if config.sample not in ("pre", "post"):
        raise ValueError("sample 只能是 pre/post：%r" % config.sample)
    if config.valid_sample not in ("pre", "post"):
        raise ValueError("valid_sample 只能是 pre/post：%r" % config.valid_sample)
    begin, finish = window(source, t0, t1)
    names = [clock] + ([config.valid] if config.valid else []) + [hier for _n, hier in nodes]
    histories = _histories(source, names)
    edges = find_edges(histories[clock], begin, finish, config.edge)
    samples: List[dict] = []
    skipped = {"valid_zero": 0, "valid_xz": 0, "valid_missing": 0,
               "node_missing": 0, "node_xz": 0}
    if config.valid:
        valid_history = histories[config.valid]
    for tick, clk_pre, clk_post in edges:
        if config.valid:
            valid_pre, valid_post = pre_post(valid_history, tick)
            valid_value = valid_pre if config.valid_sample == "pre" else valid_post
            if valid_value is None:
                skipped["valid_missing"] += 1
                continue
            if any(ch in valid_value for ch in "xz"):
                skipped["valid_xz"] += 1
                continue
            if _is_zero(valid_value):
                skipped["valid_zero"] += 1
                continue
        row = {"tick": tick, "time": source.timescale.from_ticks(tick),
               "clk_pre": clk_pre, "clk_post": clk_post, "nodes": {}}
        for node_name, hier in nodes:
            pre, post = pre_post(histories[hier], tick)
            value = pre if config.sample == "pre" else post
            if value is None:
                skipped["node_missing"] += 1
                row["nodes"][node_name] = {"raw": None, "missing": True}
                continue
            if any(ch in value for ch in "xz"):
                skipped["node_xz"] += 1
                row["nodes"][node_name] = {"raw": value, "xz": True}
                continue
            row["nodes"][node_name] = {"raw": value}
        samples.append(row)
    return {
        "config": {"edge": config.edge, "sample": config.sample,
                   "valid": config.valid, "valid_sample": config.valid_sample},
        "edge": config.edge,
        "sample_semantics": config.semantics(source.timescale),
        "timescale": source.timescale.label(),
        "window": {"start": begin, "end": finish},
        "nodes": [name for name, _hier in nodes],
        "beats": len(samples),
        "edges": len(edges),
        "skipped": skipped,
        "samples": samples,
    }


def csv_rows(result: dict) -> List[List[str]]:
    """逐拍 CSV：tick,time,<node>…；x/z/缺失原样写（不让调用方猜）。"""
    names = result["nodes"]
    header = ["tick", "time"] + names
    rows = []
    for sample in result["samples"]:
        row = [str(sample["tick"]), sample["time"]]
        for name in names:
            item = sample["nodes"][name]
            if item.get("missing"):
                row.append("missing")
            else:
                row.append(str(item.get("raw")))
        rows.append(row)
    return [header] + rows