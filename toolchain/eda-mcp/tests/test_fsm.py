# 作者：vick 邮箱：ykun@yk9811.com

"""P3c：纯波形状态转移（sampling=value_change / clock_edge、x/z、首现与次数）。"""

import os
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(TESTS_DIR)))
sys.path.insert(0, os.path.join(REPO, "toolchain", "eda-mcp", "src"))

from eda_mcp.fsdb import Signal  # noqa: E402
from eda_mcp.fsm import state_transitions  # noqa: E402
from eda_mcp.wave_source import MemoryWaveSource, Timescale  # noqa: E402


def _source(changes, widths=None):
    widths = widths or {}
    signals = [Signal(hier=name, idcode=index, l=widths.get(name, 1) - 1, r=0)
               for index, name in enumerate(sorted(changes))]
    return MemoryWaveSource(signals, changes, timescale=Timescale(1, "ns"))


class FsmTests(unittest.TestCase):
    def test_value_change_mode_counts_and_first_time(self):
        src = _source({"top.state": [(0, 0), (10, 1), (20, 2), (30, 1), (40, 1)]},
                     widths={"top.state": 2})
        result = state_transitions(src, "top.state")
        self.assertEqual(result["sampling"], "value_change")
        rows = {row["from"] + "->" + row["to"]: row for row in result["transitions"]}
        self.assertEqual(rows["b00->b01"]["first_time"], 10)
        self.assertEqual(rows["b00->b01"]["count"], 1)
        self.assertEqual(rows["b01->b10"]["first_time"], 20)
        self.assertEqual(result["count"], 3)
        self.assertFalse(result["truncated"])

    def test_clock_edge_mode_samples_on_the_edge(self):
        src = _source({"top.clk": [(0, 0), (10, 1), (20, 0), (30, 1)],
                       "top.state": [(0, 0), (11, 1), (31, 2)]},
                     widths={"top.state": 2})
        result = state_transitions(src, "top.state", clock="top.clk")
        self.assertEqual(result["sampling"], "clock_edge")
        self.assertEqual(result["edge"], "posedge")
        self.assertEqual([(row["from"], row["to"]) for row in result["transitions"]],
                         [("b00", "b01")])

    def test_xz_is_shown_and_counted(self):
        src = _source({"top.state": [(0, 0), (10, "x"), (20, 1)]},
                     widths={"top.state": 2})
        result = state_transitions(src, "top.state")
        self.assertEqual(result["x_entries"], 2)
        self.assertIn(("b00", "bxx"), {(row["from"], row["to"])
                                       for row in result["transitions"]})

    def test_limit_truncates_report_not_counts(self):
        changes = [(0, 0)] + [(index * 10, index % 4) for index in range(1, 12)]
        src = _source({"top.state": changes}, widths={"top.state": 2})
        full = state_transitions(src, "top.state", limit=100)
        limited = state_transitions(src, "top.state", limit=2)
        self.assertEqual(len(limited["transitions"]), 2)
        self.assertTrue(limited["truncated"])
        self.assertEqual(limited["count"], full["count"])

    def test_reset_and_z_are_reported(self):
        src = _source({"top.state": [(0, "x"), (10, 0), (20, 1), (30, "z")]})
        result = state_transitions(src, "top.state")
        rows = {(row["from"], row["to"]) for row in result["transitions"]}
        self.assertIn(("bx", "b0"), rows)
        self.assertIn(("b0", "b1"), rows)
        self.assertIn(("b1", "bz"), rows)
        self.assertEqual(result["x_entries"], 2)

    def test_missing_signal_raises(self):
        src = _source({"top.state": [(0, 0)]})
        with self.assertRaises(KeyError):
            state_transitions(src, "top.no_such")


if __name__ == "__main__":
    unittest.main()
