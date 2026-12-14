# 作者：vick 邮箱：ykun@yk9811.com

"""P3a：timequery 迁到 WaveSource 后的区间语义（[start,end)、不可决、min_duration、截断）。"""

import os
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(TESTS_DIR)))
sys.path.insert(0, os.path.join(REPO, "toolchain", "eda-mcp", "src"))

from eda_mcp.fsdb import Signal  # noqa: E402
from eda_mcp.timequery import find_time_windows  # noqa: E402
from eda_mcp.wave_source import MemoryWaveSource, Timescale  # noqa: E402


def _source(changes, signals=None):
    signals = signals or [Signal(hier=name, idcode=index, l=0, r=0)
                          for index, name in enumerate(sorted(changes))]
    return MemoryWaveSource(signals, changes, timescale=Timescale(1, "ns"))


class WindowTests(unittest.TestCase):
    def test_true_false_and_open_ended(self):
        src = _source({"top.a": [(0, 0), (10, 1), (20, 0), (30, 1)]})
        result = find_time_windows(src, "top.a == 1", 0, 41)
        self.assertEqual(result["status"], "ok")
        self.assertEqual([(h["start"], h["end"]) for h in result["hits"]],
                         [(10, 20), (30, 41)])
        self.assertTrue(result["hits"][-1]["open_ended"])

    def test_window_is_bounded_by_end(self):
        src = _source({"top.a": [(0, 0), (10, 1), (20, 0), (30, 1)]})
        result = find_time_windows(src, "top.a == 1", 10, 20)
        self.assertEqual([(h["start"], h["end"]) for h in result["hits"]], [(10, 20)])
        closed = find_time_windows(src, "top.a == 1", 20, 30)
        self.assertEqual(closed["hits"], [])

    def test_undecidable_is_listed_separately(self):
        src = _source({"top.a": [(0, "x"), (10, 1), (20, "x")], "top.b": [(0, 0)]})
        result = find_time_windows(src, "top.a == 1", 0, 31)
        self.assertEqual(result["hits"], [{"start": 10, "end": 20, "duration": 10,
                                           "open_ended": False}])
        self.assertEqual(result["undecidable_time"], 21)

    def test_min_duration_filters_short_segments(self):
        src = _source({"top.a": [(0, 1), (5, 0), (10, 1), (16, 0)]})
        all_hits = find_time_windows(src, "top.a == 1", 0, 21)
        self.assertEqual(len(all_hits["hits"]), 2)
        long_only = find_time_windows(src, "top.a == 1", 0, 21, min_duration=6)
        self.assertEqual([(h["start"], h["end"]) for h in long_only["hits"]], [(10, 16)])
        self.assertEqual(long_only["total_hits"], 1)

    def test_limit_truncates_without_claiming_complete(self):
        changes = [(i * 2, i % 2) for i in range(40)]
        src = _source({"top.a": changes})
        full = find_time_windows(src, "top.a == 1", 0, 81, max_hits=1000)
        self.assertGreater(full["total_hits"], 5)
        limited = find_time_windows(src, "top.a == 1", 0, 81, max_hits=3)
        self.assertEqual(len(limited["hits"]), 3)
        self.assertTrue(limited["truncated"])
        self.assertEqual(limited["total_hits"], full["total_hits"])

    def test_missing_signal_is_an_error(self):
        src = _source({"top.a": [(0, 0)]})
        result = find_time_windows(src, "top.nope == 1", 0, 10)
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["error_type"], "signal_not_found")

    def test_bad_expression_is_an_error(self):
        src = _source({"top.a": [(0, 0)]})
        result = find_time_windows(src, "top.a ==", 0, 10)
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["error_type"], "invalid_expression")


if __name__ == "__main__":
    unittest.main()
