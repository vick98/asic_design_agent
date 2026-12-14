# 作者：vick 邮箱：ykun@yk9811.com

"""Wellen（pywellen）适配：真实 FST/VCD → :class:`WaveSource`（方案 §5.1/§5.2）。

P0b 实测事实（按此适配，差异只留在这个文件里）：
- PyPI 包名 pywellen，导入名也是 ``pywellen``（不是 wellen）；
- 取当前值 ``var.signal.value_at(tick)``；遍历值变 ``wf.stream_changes(cb, [var…])``，
  回调参数是 ``(tick, SignalId, raw_value)``；
- 时间一律是文件 timescale 的原始整数 tick（不自动换算成秒）。
- 值：位向量给 int，四态给 ``"x"/"z"`` 字符串，实数给 float；窗口前无历史值给 None。
"""

from __future__ import annotations

import os
import re
from typing import Dict, List, Optional, Tuple

from .fsdb import Signal
from .wave_source import Timescale, WaveSource, encode_raw


class WaveSourceError(RuntimeError):
    """波形打不开/格式不支持/依赖缺失。"""


def _pywellen():
    try:
        import pywellen
    except ImportError as exc:
        raise WaveSourceError(
            "读 FST/VCD 需要 pywellen（pip install pywellen；离线环境可用 "
            "--target 装到项目 deps 目录后加 PYTHONPATH）：%s" % exc) from exc
    return pywellen


def _timescale(label: str) -> Timescale:
    matched = re.fullmatch(r"(\d+)(fs|ps|ns|us|ms|s)", str(label).strip())
    if not matched:
        raise WaveSourceError("无法解析 timescale：%r" % label)
    return Timescale(int(matched.group(1)), matched.group(2))


class WellenSource(WaveSource):
    """真实 FST/VCD 的 pywellen 实现；算法不感知文件格式与 pywellen。"""

    def __init__(self, path: str):
        self.path = os.path.abspath(os.path.expanduser(str(path)))
        if not os.path.isfile(self.path):
            raise WaveSourceError("波形不存在：%s" % self.path)
        pywellen = _pywellen()
        try:
            self._wf = pywellen.Waveform(self.path)
        except Exception as exc:  # pywellen 抛的是运行时异常，统一翻译成 WaveSourceError
            raise WaveSourceError("打不开波形 %s：%s" % (self.path, exc)) from exc
        self.format = str(self._wf.file_format).lower()
        self.version = str(self._wf.version or "")
        self.date = str(self._wf.date or "")
        self.timescale = _timescale(self._wf.timescale)
        self._all_vars = list(self._wf.all_vars())
        self._by_hier = {var.full_name: var for var in self._all_vars}
        self._changes_cache: Dict[str, List[Tuple[int, str]]] = {}
        self._bounds = None
        self._loaded = False
        self._backend_version = getattr(pywellen, "__version__", "") or "pywellen"

    def _width(self, var) -> int:
        if var.is_real:
            return 1
        return max(1, int(var.bitwidth or (1 if var.is_1bit else 0) or 1))

    def _signal(self, var, index: int) -> Signal:
        width = self._width(var)
        vtype = (str(var.type) if var.type is not None else ("real" if var.is_real else "wire")).lower()
        return Signal(hier=var.full_name, idcode=index, l=width - 1, r=0,
                      vtype=vtype, direction=0)

    def info(self) -> dict:
        self._load_all()
        if self._bounds is None:
            self._bounds = (None, None)
        return {
            "format": self.format, "timescale": self.timescale,
            "version": self.version, "date": self.date,
            "start_time": self._bounds[0], "end_time": self._bounds[1],
            "backend": "pywellen", "backend_version": self._backend_version,
        }

    def _load_all(self):
        """pywellen 的 stream_changes 对同一句柄只能有效消费一次（P2a 实测）：

        所以第一次需要值变时把**全部信号**一次流过并缓存；info/signals 不重复流。
        这也是当前唯一的大文件性能边界（方案 §10.5 要求记录，不宣称流式按窗口读取）。
        """
        if self._loaded:
            return
        self._loaded = True
        if not self._all_vars:
            self._bounds = (None, None)
            return
        # FST 里别名（同一信号多个层次名）共享一个 SignalId：事件要挂到全部别名，
        # 否则按层次名取值时会出现“信号存在但序列为空”。
        aliases: Dict[str, List[str]] = {}
        for var in self._all_vars:
            aliases.setdefault(str(var.signal_id), []).append(var.full_name)
        widths = {var.full_name: (self._width(var), bool(var.is_real)) for var in self._all_vars}
        times = []

        def _collect(*args):
            tick, signal_id, value = args[0], args[1], args[2]
            names = aliases.get(str(signal_id))
            if not names:
                return
            for name in names:
                width, real = widths[name]
                encoded = encode_raw(value, width, real)
                if encoded is None:
                    continue
                self._changes_cache.setdefault(name, []).append((tick, encoded))
            times.append(tick)

        self._wf.stream_changes(_collect, self._all_vars)
        self._bounds = ((min(times), max(times)) if times else (None, None))

    def signals(self, pattern: Optional[str] = None, scope: Optional[str] = None,
                limit: int = 0) -> List[Signal]:
        import fnmatch

        found = []
        for index, var in enumerate(self._all_vars):
            if scope and not var.full_name.startswith(scope.rstrip(".") + "."):
                continue
            if pattern and not fnmatch.fnmatch(var.full_name, pattern):
                continue
            found.append(self._signal(var, index))
            if limit and len(found) >= limit:
                break
        return found

    def _changes(self, hier: str) -> List[Tuple[int, str]]:
        self._load_all()
        return self._changes_cache.get(hier, [])

    def close(self) -> None:
        self._changes_cache.clear()
        self._by_hier.clear()
        self._all_vars = []
        self._wf = None
        self._loaded = False


def open_source(path: str) -> WellenSource:
    """按实际文件头格式打开（FST/VCD 由 pywellen 识别，不按后缀猜）。"""
    return WellenSource(path)