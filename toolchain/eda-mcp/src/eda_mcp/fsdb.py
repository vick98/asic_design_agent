# 作者：vick 邮箱：ykun@yk9811.com

"""波形数据模型：纯数据类，读取由 eda_mcp.wellen_source（pywellen）负责。

本模块只定义 Signal/WaveSignal/WaveResult 与值查找，供
sampling/timequery/diffwave/fsm/wavedrom 共用。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

__all__ = ["FsdbError", "Signal", "WaveSignal", "WaveResult", "value_at"]


class FsdbError(RuntimeError):
    """波形不合法或旧读取层遗留错误（新代码用 KeyError/WaveError 表达）。"""


@dataclass
class Signal:
    hier: str
    idcode: int
    l: int
    r: int
    vtype: str = "wire"
    direction: int = 0

    @property
    def name(self) -> str:
        return self.hier.rsplit(".", 1)[-1]

    @property
    def width(self) -> int:
        return abs(self.l - self.r) + 1

    @property
    def is_single_bit(self) -> bool:
        return self.width == 1

    @property
    def scope(self) -> str:
        return self.hier.rsplit(".", 1)[0] if "." in self.hier else ""

    @property
    def depth(self) -> int:
        return self.hier.count(".")

    def to_dict(self) -> Dict[str, object]:
        return {"hier": self.hier, "name": self.name, "scope": self.scope,
                "l": self.l, "r": self.r, "width": self.width, "type": self.vtype}


@dataclass
class WaveSignal:
    """一个信号的值变序列。changes 已含窗口前的种子值（若取到）。"""

    requested: str
    resolved: Optional[str] = None
    idcode: Optional[int] = None
    l: int = 0
    r: int = 0
    changes: List[Tuple[int, str]] = field(default_factory=list)
    total: int = 0
    truncated: bool = False
    seed: Optional[str] = None
    seed_missing: bool = False

    @property
    def found(self) -> bool:
        return self.resolved is not None

    @property
    def width(self) -> int:
        return abs(self.l - self.r) + 1

    @property
    def is_single_bit(self) -> bool:
        return self.width == 1

    def value_at(self, t: int) -> str:
        return value_at(self.changes, t)


@dataclass
class WaveResult:
    clock: Optional[str] = None
    period: float = 0.0
    cv: float = 0.0
    nedges: int = 0
    rising: List[int] = field(default_factory=list)
    falling: List[int] = field(default_factory=list)
    signals: List[WaveSignal] = field(default_factory=list)

    def by_index(self, idx: int) -> Optional[WaveSignal]:
        if 0 <= idx < len(self.signals):
            return self.signals[idx]
        return None


def value_at(changes: Sequence[Tuple[int, str]], t: int) -> str:
    """二分取 <= t 的最近值；无历史值返回空串（不能补 0）。"""
    lo, hi, best = 0, len(changes) - 1, None
    while lo <= hi:
        mid = (lo + hi) // 2
        if changes[mid][0] <= t:
            best = changes[mid]
            lo = mid + 1
        else:
            hi = mid - 1
    return best[1] if best is not None else ""
