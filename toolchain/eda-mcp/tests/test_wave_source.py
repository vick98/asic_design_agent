# 作者：vick 邮箱：ykun@yk9811.com

"""P2a：WaveSource 的 Wellen(FST/VCD) 与内存两实现（方案 §5.1/§5.2、§10.1）。

fixture 在 `framework/fixtures/waves/`：
- `probe_2state.fst/.vcd`：同一份 2 态仿真数据的两种格式（由 framework/fixtures/oss_probe 的 TB 生成）；
- `fourstate.vcd`：手写四态/实数/64bit fixture（x/z 只能来自四态来源，不用 Verilator 伪造）。
"""

import os
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(TESTS_DIR)))
sys.path.insert(0, os.path.join(REPO, "toolchain", "eda-mcp", "src"))

from eda_mcp.fsdb import Signal  # noqa: E402
from eda_mcp.wave_source import (  # noqa: E402
    MemoryWaveSource, Timescale, decode_value, encode_raw,
)


def _ensure_pywellen():
    try:
        import pywellen  # noqa: F401
        return
    except ImportError:
        pass
    deps = os.path.join(REPO, "work", "deps")
    if os.path.isdir(deps) and deps not in sys.path:
        sys.path.insert(0, deps)
    try:
        import pywellen  # noqa: F401
    except ImportError as exc:
        raise AssertionError(
            "pywellen 未安装：pip install pywellen，或离线用 `pip install "
            "--target work/deps pywellen` 后重跑（%s）" % exc) from exc


_ensure_pywellen()

from eda_mcp.wellen_source import WaveSourceError, open_source  # noqa: E402

WAVES = os.path.join(REPO, "framework", "fixtures", "waves")
FST = os.path.join(WAVES, "probe_2state.fst")
VCD = os.path.join(WAVES, "probe_2state.vcd")
FOUR = os.path.join(WAVES, "fourstate.vcd")


ALIAS = os.path.join(WAVES, "alias_2state.vcd")


class AliasTests(unittest.TestCase):
    """§10.1 重复别名：同一 SignalId 的多个层次名都要能按名取值。"""

    @classmethod
    def setUpClass(cls):
        cls.src = open_source(ALIAS)

    @classmethod
    def tearDownClass(cls):
        cls.src.close()

    def test_signals_list_all_aliases(self):
        names = [sig.hier for sig in self.src.signals()]
        self.assertIn("top.clk", names)
        self.assertIn("top.clock_alias", names)
        self.assertIn("top.clock_alias_2", names)
        self.assertIn("top.data", names)
        self.assertIn("top.data_alias", names)
        self.assertEqual(len(names), 5)

    def test_each_alias_has_the_same_values_and_changes(self):
        for name in ("top.clk", "top.clock_alias", "top.clock_alias_2"):
            self.assertEqual(self.src.value(name, 10), "b1")
            self.assertEqual(self.src.wave([name], 0, None)[0].changes,
                             [(0, "b0"), (10, "b1"), (30, "b0")])
        for name in ("top.data", "top.data_alias"):
            self.assertEqual(self.src.value(name, 40), "b0010")
            self.assertEqual(self.src.wave([name], 0, None)[0].changes,
                             [(0, "b0000"), (20, "b0001"), (40, "b0010")])

    def test_iter_changes_does_not_duplicate_events_per_alias(self):
        rows = list(self.src.iter_changes(["top.clk", "top.clock_alias"], 0))
        self.assertEqual([time for time, _values in rows], [0, 10, 30])
        for _time, values in rows:
            self.assertEqual(set(values), {"top.clk", "top.clock_alias"})
            self.assertEqual(values["top.clk"], values["top.clock_alias"])


class TwoFormatTests(unittest.TestCase):
    """两种格式在可表达的相同数据上取值一致。"""

    @classmethod
    def setUpClass(cls):
        cls.fst = open_source(FST)
        cls.vcd = open_source(VCD)

    @classmethod
    def tearDownClass(cls):
        cls.fst.close()
        cls.vcd.close()

    def test_format_and_timescale_are_reported(self):
        self.assertEqual(self.fst.info()["format"], "fst")
        self.assertEqual(self.vcd.info()["format"], "vcd")
        self.assertEqual(self.fst.info()["timescale"].label(), "1ps")
        self.assertEqual(self.vcd.info()["timescale"].label(), "1ps")
        self.assertEqual(self.fst.info()["start_time"], 0)
        self.assertEqual(self.fst.info()["end_time"], self.vcd.info()["end_time"])
        self.assertEqual(self.fst.info()["backend"], "pywellen")

    def test_signals_agree(self):
        # 同一份数据：层次与位宽必须一致；vtype/logic-wire 是格式元数据差异（见方案 §5.2 备注）。
        fst = [(s.hier, s.width) for s in self.fst.signals()]
        vcd = [(s.hier, s.width) for s in self.vcd.signals()]
        self.assertEqual(fst, vcd)
        self.assertIn(("oss_probe_tb.wide_q", 64), fst)

    def test_values_at_same_ticks_agree(self):
        ticks = (0, 45000, 105000, 295000)
        for sig in self.fst.signals():
            for tick in ticks:
                self.assertEqual(self.fst.value(sig.hier, tick),
                                 self.vcd.value(sig.hier, tick),
                                 "%s @ %d" % (sig.hier, tick))

    def test_wave_and_changes_agree(self):
        names = ["oss_probe_tb.clk", "oss_probe_tb.data_in", "oss_probe_tb.wide_q"]
        fst = self.fst.wave(names, 0, 300000)
        vcd = self.vcd.wave(names, 0, 300000)
        self.assertEqual([(w.resolved, w.changes) for w in fst],
                         [(w.resolved, w.changes) for w in vcd])
        self.assertEqual(list(self.fst.iter_changes(names, 0, 105000)),
                         list(self.vcd.iter_changes(names, 0, 105000)))

    def test_close_is_idempotent(self):
        src = open_source(FST)
        src.close()
        src.close()


class EncodingTests(unittest.TestCase):
    """§5.2：1bit、宽总线、前导零、x/z、real。"""

    @classmethod
    def setUpClass(cls):
        cls.src = open_source(FOUR)

    @classmethod
    def tearDownClass(cls):
        cls.src.close()

    def test_one_bit_and_real_and_four_state(self):
        self.assertEqual(self.src.value("top.clk", 10), "b1")
        self.assertEqual(self.src.value("top.analog", 0), "r1.5")
        self.assertEqual(self.src.value("top.analog", 10), "r2.25")
        self.assertEqual(self.src.value("top.xflag", 0), "bx")
        self.assertEqual(self.src.value("top.zflag", 0), "bz")
        self.assertEqual(self.src.value("top.xflag", 10), "b1")

    def test_wide_bus_keeps_width_and_leading_zeros(self):
        wide = self.src.value("top.wide", 0)
        self.assertTrue(wide.startswith("b"))
        self.assertEqual(len(wide), 1 + 64)
        self.assertEqual(wide, "b" + "0" * 63 + "1")
        self.assertEqual(decode_value(wide), 1)
        self.assertEqual(self.src.value("top.nib", 5), "b0001")

    def test_encode_round_trip(self):
        self.assertEqual(encode_raw(9, 16, False), "b0000000000001001")
        self.assertEqual(encode_raw(1, 1, False), "b1")
        self.assertEqual(encode_raw(2.5, 1, True), "r2.5")
        self.assertEqual(decode_value("r2.5"), 2.5)
        self.assertIsNone(encode_raw(None, 16, False))


class SeedAndMissingTests(unittest.TestCase):
    """§5.2：缺失信号 ≠ 存在但窗口前无值；seed 不算窗口内跳变。"""

    @classmethod
    def setUpClass(cls):
        cls.src = open_source(FOUR)

    @classmethod
    def tearDownClass(cls):
        cls.src.close()

    def test_missing_signal_is_not_zero(self):
        wave = self.src.wave(["top.no_such_signal"], 0, 40)
        self.assertFalse(wave[0].found)
        self.assertEqual(wave[0].changes, [])
        with self.assertRaises(KeyError):
            self.src.value("top.no_such_signal", 10)
        self.assertEqual(self.src.signals(pattern="*.no_such*"), [])

    def test_seed_is_outside_window_and_missing_seed_is_marked(self):
        wave = self.src.wave(["top.data"], 10, 11)[0]
        self.assertEqual(wave.seed, "b0000000000000111")
        self.assertFalse(wave.seed_missing)
        self.assertEqual(wave.changes,
                         [(10, "b0000000000001000"), (10, "b0000000000001001")],
                         "同刻两个事件都暴露；post 采样取同刻最后一个（不声称恢复 NBA）")
        self.assertEqual(self.src.value("top.data", 10), "b0000000000001001")
        self.assertEqual(self.src.value("top.data", 9), "b0000000000000111")
        fresh = self.src.wave(["top.data"], 0, 11)[0]
        self.assertTrue(fresh.seed_missing)
        self.assertIsNone(fresh.seed)

    def test_window_bounds_are_left_closed_right_open(self):
        left = self.src.wave(["top.clk"], 9, 10)[0]
        self.assertEqual(left.changes, [], "[9,10) 不含 t=10 的沿")
        inside = self.src.wave(["top.clk"], 10, 11)[0]
        self.assertEqual(inside.changes, [(10, "b1")], "[10,11) 含 t=10 的沿")


class MemorySourceTests(unittest.TestCase):
    """内存实现与文件实现走同一套算法（P2c 采样测试不再依赖文件）。"""

    def _signals(self):
        return [Signal(hier="top.clk", idcode=0, l=0, r=0),
                Signal(hier="top.data", idcode=1, l=15, r=0),
                Signal(hier="top.analog", idcode=2, l=0, r=0, vtype="real")]

    def test_memory_source_matches_file_source(self):
        memory = MemoryWaveSource(
            self._signals(),
            {"top.clk": [(0, 0), (10, 1)],
             "top.data": [(0, 7), (10, 8), (10, 9)],
             "top.analog": [(0, 1.5)]},
            timescale=Timescale(1, "ns"))
        file_src = open_source(FOUR)
        try:
            self.assertEqual(memory.value("top.clk", 10), file_src.value("top.clk", 10))
            self.assertEqual(memory.value("top.data", 10), file_src.value("top.data", 10))
            self.assertEqual([(c[0], c[1]) for c in memory.wave(["top.data"], 10, 11)[0].changes],
                             [(10, "b0000000000001000"), (10, "b0000000000001001")])
            self.assertEqual(memory.signals(pattern="*.data")[0].hier, "top.data")
        finally:
            memory.close()
            file_src.close()


class TimescaleTests(unittest.TestCase):
    def test_scope_direction_and_array_like_names(self):
        src = open_source(FST)
        try:
            sig = next(s for s in src.signals() if s.hier.endswith(".clk"))
            self.assertEqual(sig.scope, "oss_probe_tb")
            self.assertEqual(sig.direction, 0)
            self.assertEqual(sig.depth, 1)
        finally:
            src.close()
        # 数组/generate 风格名字按原样保存与查找（不展开、不缩写）。
        probe = MemoryWaveSource(
            [Signal(hier="top.g[0].x", idcode=0, l=0, r=0)],
            {"top.g[0].x": [(0, 1)]}, timescale=Timescale(1, "ns"),
            start_time=0, end_time=5)
        self.assertEqual(probe.signals()[0].hier, "top.g[0].x")
        self.assertEqual(probe.value("top.g[0].x", 1), "b1")

    def test_more_than_64_bits_keeps_full_width(self):
        src = MemoryWaveSource(
            [Signal(hier="top.wide", idcode=0, l=79, r=0)],
            {"top.wide": [(0, (1 << 79) | 1)]}, timescale=Timescale(1, "ns"),
            start_time=0, end_time=5)
        self.assertEqual(src.signals()[0].width, 80)
        raw = src.value("top.wide", 1)
        self.assertEqual(raw, "b1" + "0" * 78 + "1")
        self.assertEqual(len(raw), 81)

    def test_invalid_time_unit_and_empty_window(self):
        from eda_mcp.wave_source import Timescale
        with self.assertRaises(ValueError):
            Timescale(1, "zz").to_ticks("10zz")
        src = open_source(FST)
        try:
            empty = src.wave(["oss_probe_tb.clk"], 10, 10)[0]
            self.assertEqual(empty.changes, [])
            end = int(src.info()["end_time"])
            self.assertNotEqual(src.value("oss_probe_tb.clk", end), "")
        finally:
            src.close()

    def test_convert_requires_exact_representation(self):
        scale = Timescale(1, "ns")
        self.assertEqual(scale.to_ticks("10ns"), 10)
        self.assertEqual(scale.to_ticks("1000ps"), 1)
        with self.assertRaises(ValueError):
            scale.to_ticks("0.5ns")
        self.assertEqual(scale.from_ticks(10), "10ns")
        self.assertEqual(Timescale(1, "ps").to_ticks("1ns"), 1000)


if __name__ == "__main__":
    unittest.main()