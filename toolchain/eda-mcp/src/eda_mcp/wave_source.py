# 作者：vick 邮箱：ykun@yk9811.com

"""WaveSource：波形取数的格式中立接口（方案 §5.1/§5.2）。

算法只依赖这里的 Protocol 与「内部值编码」：位向量 `b0101`/`bx…`、实数 `r…`。
该编码只是兼容旧算法的内部格式，不再叫“FSDB 值”。

两个实现：
- :class:`MemoryWaveSource`：内存数据（单元测试/算法回归用，不碰真实文件）；
- :class:`eda_mcp.wellen_source.WellenSource`：真实 FST/VCD（pywellen 适配，差异只集中在那一个文件）。
"""

from __future__ import annotations

import fnmatch
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from fractions import Fraction
from typing import Dict, Iterator, List, Optional, Sequence, Tuple

from .fsdb import Signal, WaveSignal

_UNIT_TICKS = {"fs": 1, "ps": 1000, "ns": 1000 ** 2, "us": 1000 ** 3,
              "ms": 1000 ** 4, "s": 1000 ** 5}


@dataclass(frozen=True)
class Timescale:
    """文件时间基准：1 tick = factor * unit（unit 为 fs/ps/ns/us/ms/s 之一）。"""

    factor: int
    unit: str

    def label(self) -> str:
        return "%d%s" % (self.factor, self.unit)

    @property
    def tick_fs(self) -> Fraction:
        return Fraction(self.factor) * _UNIT_TICKS[self.unit]

    def to_ticks(self, text) -> int:
        """物理时间文本（`10ns`/`0.5us`/整数 tick）→ 本文件 tick；不可精确表示时报错。"""
        if isinstance(text, int):
            return text
        raw = str(text).strip()
        if re.fullmatch(r"\d+", raw):
            return int(raw)
        matched = re.fullmatch(r"(\d+)(\w{1,2})", raw)
        if matched:
            number, unit = int(matched.group(1)), matched.group(2)
        else:
            matched = re.fullmatch(r"(\d*\.\d+)(\w{1,2})", raw)
            if not matched:
                raise ValueError("时间格式无法解析（要整数 tick 或 100ns 形式）：%r" % raw)
            number, unit = Fraction(matched.group(1)), matched.group(2)
        if unit not in _UNIT_TICKS:
            raise ValueError("时间单位未知：%r" % unit)
        ticks = Fraction(number) * _UNIT_TICKS[unit] / self.tick_fs
        if ticks.denominator != 1:
            raise ValueError("时间 %r 在 timescale %s 下无法精确表示"
                             % (raw, self.label()))
        return int(ticks)

    def from_ticks(self, tick: int) -> str:
        """tick → 物理时间文本；能整除到更大单位时用更大单位。"""
        remainder = Fraction(tick) * self.tick_fs
        for unit in ("s", "ms", "us", "ns", "ps", "fs"):
            if remainder % _UNIT_TICKS[unit] == 0:
                return "%d%s" % (int(remainder / _UNIT_TICKS[unit]), unit)
        return "%d%s" % (tick, self.unit)


def encode_raw(raw, width: int, is_real: bool) -> Optional[str]:
    """后端原始值 → 内部编码；None 保持 None（无历史值，不能补 0）。"""
    if raw is None:
        return None
    if is_real:
        return "r%r" % float(raw)
    if isinstance(raw, str):
        text = raw.lower()
        if any(ch in "xz" for ch in text):
            return "b" + (text * width if len(text) == 1 and width > 1 else text)
        value = int(text, 2)
    else:
        value = int(raw)
    if width <= 0:
        width = 1
    return "b" + format(value & ((1 << width) - 1), "0%db" % width)


def decode_value(encoded: Optional[str]):
    """内部编码 → 数值/四态串/实数；用于测试与格式化。"""
    if encoded is None:
        return None
    if encoded.startswith("r"):
        return float(encoded[1:])
    bits = encoded[1:]
    if set(bits) <= {"0", "1"}:
        return int(bits, 2)
    return bits


def _resolve(signals: Sequence[Signal], wanted: str) -> Optional[Signal]:
    exact = [item for item in signals if item.hier == wanted]
    if exact:
        return exact[0]
    leaf = [item for item in signals if item.name == wanted.split(".")[-1]]
    if len(leaf) == 1:
        return leaf[0]
    return None


class WaveSource(ABC):
    """§5.1 最小接口（Protocol 语义；基类只为两个实现共享算法）。"""

    format = "unknown"
    timescale = Timescale(1, "ps")

    @abstractmethod
    def info(self) -> dict:
        """格式、timescale、起止时间（tick）、生成工具与版本、后端及版本。"""

    @abstractmethod
    def signals(self, pattern: Optional[str] = None, scope: Optional[str] = None,
                limit: int = 0) -> List[Signal]:
        """只加载 hierarchy，不加载值变。"""

    @abstractmethod
    def _changes(self, hier: str) -> List[Tuple[int, str]]:
        """某信号的全量（tick, 内部编码）序列；实现内部可缓存。"""

    @abstractmethod
    def close(self) -> None:
        """释放资源（上下文退出/异常时也调）。"""

    def wave(self, signals: Sequence[str], t0: int, t1: Optional[int] = None,
             max_changes: int = 0) -> List[WaveSignal]:
        """窗口 [t0, t1) 的值变；窗口前最后值单独放到 seed（不算窗口内跳变）。"""
        by_hier = {item.hier: item for item in self.signals()}
        out: List[WaveSignal] = []
        for wanted in signals:
            sig = _resolve(list(by_hier.values()), wanted)
            if sig is None:
                out.append(WaveSignal(requested=wanted))
                continue
            changes = self._changes(sig.hier)
            seed = None
            for time, value in changes:
                if time < t0:
                    seed = value
                else:
                    break
            begin = 0
            for index, (time, _value) in enumerate(changes):
                if time >= t0:
                    begin = index
                    break
            else:
                begin = len(changes)
            window = []
            for time, value in changes[begin:]:
                if t1 is not None and time >= t1:
                    break
                window.append((time, value))
            truncated = False
            if max_changes and len(window) > max_changes:
                window = window[:max_changes]
                truncated = True
            out.append(WaveSignal(
                requested=wanted, resolved=sig.hier, idcode=sig.idcode,
                l=sig.l, r=sig.r, changes=window, total=len(window),
                truncated=truncated, seed=seed, seed_missing=seed is None))
        return out

    def value(self, signal: str, time: int) -> Optional[str]:
        """`value` 固定 post：不晚于 time 的最近值；无历史值返回 None（不补 0）。"""
        sig = _resolve(self.signals(), signal)
        if sig is None:
            raise KeyError("波形里没有信号：%s" % signal)
        best = None
        for tick, value in self._changes(sig.hier):
            if tick > time:
                break
            best = value
        return best

    def iter_changes(self, signals: Sequence[str], t0: int, t1: Optional[int] = None,
                     max_changes: int = 0) -> Iterator[Tuple[int, Dict[str, str]]]:
        """按时间递增、同刻成组：先取 seed 快照，再应用同刻全部事件得到 post。"""
        by_hier = {item.hier: item for item in self.signals()}
        wanted = []
        for name in signals:
            sig = _resolve(list(by_hier.values()), name)
            if sig is None:
                raise KeyError("波形里没有信号：%s" % name)
            wanted.append((name, sig.hier))
        events = {}
        for name, hier in wanted:
            for time, value in self._changes(hier):
                if time < t0:
                    continue
                if t1 is not None and time >= t1:
                    break
                events.setdefault(time, {})[name] = value
        produced = 0
        for time in sorted(events):
            yield time, events[time]
            produced += 1
            if max_changes and produced >= max_changes:
                return


class MemoryWaveSource(WaveSource):
    """内存实现：给算法回归和采样测试提供不依赖文件格式的数据。"""

    def __init__(self, signals: Sequence[Signal], changes: Dict[str, Sequence[Tuple[int, object]]],
                 timescale: Timescale = Timescale(1, "ps"), format: str = "memory",
                 version: str = "memory", date: str = "",
                 start_time: Optional[int] = None, end_time: Optional[int] = None):
        self._signals = list(signals)
        self._raw = {hier: list(items) for hier, items in changes.items()}
        self._cache: Dict[str, List[Tuple[int, str]]] = {}
        self.timescale = timescale
        self.format = format
        self.version = version
        self.date = date
        self.start_time = start_time
        self.end_time = end_time

    def info(self) -> dict:
        bounds = [time for items in self._raw.values() for time, _value in items]
        return {
            "format": self.format, "timescale": self.timescale,
            "version": self.version, "date": self.date,
            "start_time": self.start_time if self.start_time is not None else (min(bounds) if bounds else None),
            "end_time": self.end_time if self.end_time is not None else (max(bounds) if bounds else None),
            "backend": "memory", "backend_version": "memory",
        }

    def signals(self, pattern: Optional[str] = None, scope: Optional[str] = None,
                limit: int = 0) -> List[Signal]:
        found = []
        for sig in self._signals:
            if scope and not sig.hier.startswith(scope.rstrip(".") + "."):
                continue
            if pattern and not fnmatch.fnmatch(sig.hier, pattern):
                continue
            found.append(sig)
            if limit and len(found) >= limit:
                break
        return found

    def _changes(self, hier: str) -> List[Tuple[int, str]]:
        if hier in self._cache:
            return self._cache[hier]
        sig = [item for item in self._signals if item.hier == hier]
        if not sig:
            return []
        info = sig[0]
        real = info.vtype.lower() == "real"
        encoded = [(time, encode_raw(value, info.width, real))
                   for time, value in self._raw.get(hier, [])]
        self._cache[hier] = encoded
        return encoded

    def close(self) -> None:
        self._cache.clear()
        self._raw.clear()