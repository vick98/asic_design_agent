# 作者：vick 邮箱：ykun@yk9811.com

"""P3b：diffwave.compare_sources（WaveSource）——首分歧、不可比、时间归一、时钟沿。"""

import os
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(TESTS_DIR)))
sys.path.insert(0, os.path.join(REPO, "toolchain", "eda-mcp", "src"))

from eda_mcp.diffwave import compare_sources  # noqa: E402
from eda_mcp.fsdb import Signal  # noqa: E402
from eda_mcp.wave_source import MemoryWaveSource, Timescale  # noqa: E402


def _source(changes, widths=None, timescale=Timescale(1, "ns"), start=0, end=None):
    widths = widths or {}
    signals = [Signal(hier=name, idcode=index, l=widths.get(name, 1) - 1, r=0)
               for index, name in enumerate(sorted(changes))]
    return MemoryWaveSource(signals, changes, timescale=timescale,
                            start_time=start, end_time=end)


class DiffSourceTests(unittest.TestCase):
    def test_identical_waves_have_no_divergence(self):
        one = _source({"top.a": [(0, 0), (10, 1)], "top.b": [(0, 0)]}, end=20)
        two = _source({"top.a": [(0, 0), (10, 1)], "top.b": [(0, 0)]}, end=20)
        result = compare_sources([one, two])
        self.assertEqual(result["status"], "ok")
        self.assertIsNone(result["first_divergence"])
        self.assertEqual(result["compared"], 2)

    def test_first_divergence_time_and_signal(self):
        one = _source({"top.a": [(0, 0), (10, 1)], "top.b": [(0, 0)]}, end=20)
        two = _source({"top.a": [(0, 0), (10, 0)], "top.b": [(0, 0)]}, end=20)
        result = compare_sources([one, two])
        self.assertEqual(result["first_divergence"], 10)
        self.assertEqual(result["signals"][0]["hier"], "top.a")
        self.assertEqual(result["signals"][0]["values"], ["b1", "b0"])

    def test_missing_signal_is_not_comparable_not_same(self):
        one = _source({"top.a": [(0, 0)], "top.b": [(0, 0)]}, end=10)
        two = _source({"top.a": [(0, 0)]}, end=10)
        result = compare_sources([one, two])
        self.assertEqual(result["status"], "not_comparable")
        self.assertEqual(result["reason"], "signal_missing")
        self.assertIn("不在", result["detail"])

    def test_width_mismatch_is_not_comparable(self):
        one = _source({"top.a": [(0, 0)]}, widths={"top.a": 8}, end=10)
        two = _source({"top.a": [(0, 0)]}, widths={"top.a": 16}, end=10)
        result = compare_sources([one, two])
        self.assertEqual(result["status"], "not_comparable")
        self.assertEqual(result["reason"], "width_mismatch")

    def test_time_units_are_normalized(self):
        one = _source({"top.a": [(0, 0), (10, 1), (20, 0)]},
                      timescale=Timescale(1, "ns"), end=30)
        two = _source({"top.a": [(0, 0), (10000, 1), (20000, 0)]},
                      timescale=Timescale(1, "ps"), end=30000)
        result = compare_sources([one, two])
        self.assertEqual(result["status"], "ok")
        self.assertIsNone(result["first_divergence"])
        self.assertEqual(result["window"]["start"], 0)

    def test_clock_edges_mismatch_reports_first_edge(self):
        one = _source({"top.clk": [(0, 0), (10, 1), (20, 0), (30, 1)],
                       "top.a": [(0, 0)]}, end=40)
        two = _source({"top.clk": [(0, 0), (11, 1), (20, 0), (30, 1)],
                       "top.a": [(0, 0)]}, end=40)
        result = compare_sources([one, two], clock="top.clk")
        self.assertEqual(result["status"], "not_comparable")
        self.assertEqual(result["reason"], "clock_edge_mismatch")
        self.assertEqual(result["first_mismatch_edge"], (10, 11))

    def test_four_state_x_is_compared_and_truncation_is_declared(self):
        one = _source({"top.a": [(0, 0), (10, "x")]}, widths={"top.a": 2}, end=20)
        two = _source({"top.a": [(0, 0), (10, 0)]}, widths={"top.a": 2}, end=20)
        result = compare_sources([one, two], signals=["top.a"], max_report=1)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["first_divergence"], 10)
        self.assertEqual(result["signals"][0]["values"], ["bxx", "b00"])
        many = {}
        for index in range(4):
            many["top.s%d" % index] = [(0, 0), (10, 1)]
        a = _source(many, end=20)
        b = _source({name: [(0, 0), (10, 0)] for name in many}, end=20)
        result = compare_sources([a, b], max_report=1)
        self.assertEqual(result["diverging_signals"], 4)
        self.assertEqual(len(result["signals"]), 1)
        self.assertTrue(result["truncated_report"])

    def test_groups_for_three_files(self):
        a = _source({"top.a": [(0, 0), (10, 1)]}, end=20)
        b = _source({"top.a": [(0, 0), (10, 1)]}, end=20)
        c = _source({"top.a": [(0, 0), (10, 0)]}, end=20)
        result = compare_sources([a, b, c])
        self.assertEqual(result["groups"]["clusters"][0]["files"], [0, 1])



# R3a：比较边界。事件模式必须把公共窗口起点的 post 值纳入比较；时钟模式只比较
# 公共窗口内的有效沿（start 纳入、end 排除），零有效沿明确报未比较。

class DiffBoundaryTests(unittest.TestCase):
    def _pair(self, one, two, source_end=20, **kwargs):
        a = _source(one, end=source_end)
        b = _source(two, end=source_end)
        return compare_sources([a, b], **kwargs)

    def test_event_mode_compares_window_start_post_value(self):
        result = self._pair({"top.a": [(0, 0)]}, {"top.a": [(0, 1)]},
                            start=12, end=20)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["first_divergence"], 12, result)
        self.assertEqual(result["signals"][0]["values"], ["b0", "b1"], result)

    def test_event_mode_same_start_value_without_changes_is_comparable(self):
        result = self._pair({"top.a": [(0, 0)]}, {"top.a": [(0, 0)]},
                            start=12, end=20)
        self.assertEqual(result["status"], "ok", result)
        self.assertIsNone(result["first_divergence"], result)

    def test_event_mode_window_is_half_open(self):
        # 差异只发生在 end=20；[12,20) 不得把 20 的事件算进来。
        result = self._pair({"top.a": [(0, 0), (20, 1)]},
                            {"top.a": [(0, 0), (20, 0)]}, start=12, end=20)
        self.assertEqual(result["status"], "ok", result)
        self.assertIsNone(result["first_divergence"], result)

    def test_clock_mode_zero_valid_edges_is_not_comparable(self):
        clock = [(0, 0)]
        result = self._pair({"top.clk": clock, "top.a": [(0, 0)]},
                            {"top.clk": clock, "top.a": [(0, 0)]},
                            start=12, end=20, clock="top.clk")
        self.assertEqual(result["status"], "not_comparable", result)
        self.assertIn("edge", result["reason"], result)
        self.assertIn("未比较", result["detail"], result)
        self.assertIsNone(result.get("first_divergence"), result)

    def _clock_pair(self, data_one, data_two, end=25):
        clk = [(0, 0), (12, 1), (16, 0), (20, 1)]
        a = _source({"top.clk": clk, "top.a": data_one}, end=end)
        b = _source({"top.clk": clk, "top.a": data_two}, end=end)
        return compare_sources([a, b], clock="top.clk", start=12, end=20)

    def test_clock_start_edge_is_included(self):
        result = self._clock_pair([(0, 0), (12, 1)], [(0, 0), (12, 0)])
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["first_divergence"], 12, result)

    def test_clock_end_edge_is_excluded(self):
        result = self._clock_pair([(0, 0), (20, 1)], [(0, 0), (20, 0)])
        self.assertEqual(result["status"], "ok", result)
        self.assertIsNone(result["first_divergence"], result)

    def test_same_timescale_clock_reference_still_matches(self):
        result = self._clock_pair([(0, 0), (12, 1)], [(0, 0), (12, 1)])
        self.assertEqual(result["status"], "ok", result)
        self.assertIsNone(result["first_divergence"], result)

    def test_event_mode_start_value_across_timescales(self):
        one = _source({"top.a": [(0, 0)]}, timescale=Timescale(1, "ns"), end=20)
        two = _source({"top.a": [(0, 1)]}, timescale=Timescale(1, "ps"), end=20000)
        result = compare_sources([one, two], start=12000, end=20000)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["first_divergence"], 12000, result)

    def test_clock_start_edge_across_timescales(self):
        clk_ns = [(0, 0), (12, 1), (16, 0), (20, 1)]
        clk_ps = [(0, 0), (12000, 1), (16000, 0), (20000, 1)]
        a = _source({"top.clk": clk_ns, "top.a": [(0, 0), (12, 1)]},
                    timescale=Timescale(1, "ns"), end=25)
        b = _source({"top.clk": clk_ps, "top.a": [(0, 0), (12000, 0)]},
                    timescale=Timescale(1, "ps"), end=25000)
        result = compare_sources([a, b], clock="top.clk", start=12000, end=20000)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["first_divergence"], 12000, result)

    def test_clock_end_edge_excluded_across_timescales(self):
        clk_ns = [(0, 0), (12, 1), (16, 0), (20, 1)]
        clk_ps = [(0, 0), (12000, 1), (16000, 0), (20000, 1)]
        a = _source({"top.clk": clk_ns, "top.a": [(0, 0), (20, 1)]},
                    timescale=Timescale(1, "ns"), end=25)
        b = _source({"top.clk": clk_ps, "top.a": [(0, 0), (20000, 0)]},
                    timescale=Timescale(1, "ps"), end=25000)
        result = compare_sources([a, b], clock="top.clk", start=12000, end=20000)
        self.assertEqual(result["status"], "ok", result)
        self.assertIsNone(result["first_divergence"], result)


if __name__ == "__main__":
    unittest.main()
