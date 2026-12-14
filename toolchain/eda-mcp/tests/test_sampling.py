# 作者：vick 邮箱：ykun@yk9811.com

"""P2c：共享采样器（方案 §7.3.1）与黄金序列逐拍一致。"""

import csv
import os
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(TESTS_DIR)))
sys.path.insert(0, os.path.join(REPO, "toolchain", "eda-mcp", "src"))

from eda_mcp.fsdb import Signal  # noqa: E402
from eda_mcp.sampling import SampleConfig, extract, find_edges, pre_post, window  # noqa: E402
from eda_mcp.wave_source import MemoryWaveSource, Timescale, decode_value  # noqa: E402

WAVES = os.path.join(REPO, "framework", "fixtures", "waves")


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
        raise AssertionError("pywellen 未安装，见 requirements.txt（%s）" % exc) from exc


_ensure_pywellen()

from eda_mcp.wellen_source import open_source  # noqa: E402


def _memory(valid_changes=None):
    signals = [
        Signal(hier="top.clk", idcode=0, l=0, r=0),
        Signal(hier="top.valid", idcode=1, l=0, r=0),
        Signal(hier="top.data", idcode=2, l=15, r=0),
    ]
    changes = {
        "top.clk": [(0, 0), (10, 1), (20, 0), (30, 1)],
        "top.valid": valid_changes if valid_changes is not None else [(0, 1), (10, 0)],
        "top.data": [(0, 7), (10, 8), (10, 9)],
    }
    return MemoryWaveSource(signals, changes, timescale=Timescale(1, "ns"))


class SameTimeTests(unittest.TestCase):
    """§7.3.1 必测：t=10 时 clk 0→1、valid 1→0、data 7→8→9。"""

    def test_default_post_sample_exports_9(self):
        src = _memory()
        result = extract(src, "top.clk", [("data", "top.data")], 10, 11,
                         SampleConfig(valid="top.valid"))
        self.assertEqual(result["beats"], 1)
        self.assertEqual(result["samples"][0]["tick"], 10)
        self.assertEqual(result["samples"][0]["nodes"]["data"]["raw"],
                         "b0000000000001001")
        self.assertEqual(decode_value(result["samples"][0]["nodes"]["data"]["raw"]), 9)
        self.assertIn("clock_edge:posedge", result["sample_semantics"])
        self.assertIn("data:post", result["sample_semantics"])
        self.assertIn("valid_pre", result["sample_semantics"])

    def test_sample_pre_exports_7(self):
        src = _memory()
        result = extract(src, "top.clk", [("data", "top.data")], 10, 11,
                         SampleConfig(sample="pre", valid="top.valid"))
        self.assertEqual(result["beats"], 1)
        self.assertEqual(decode_value(result["samples"][0]["nodes"]["data"]["raw"]), 7)

    def test_valid_sample_post_skips_the_beat(self):
        src = _memory()
        result = extract(src, "top.clk", [("data", "top.data")], 10, 11,
                         SampleConfig(valid="top.valid", valid_sample="post"))
        self.assertEqual(result["beats"], 0)
        self.assertEqual(result["skipped"]["valid_zero"], 1)

    def test_window_is_left_closed_right_open(self):
        src = _memory()
        inside = extract(src, "top.clk", [("data", "top.data")], 10, 11)
        self.assertEqual(inside["beats"], 1)
        before = extract(src, "top.clk", [("data", "top.data")], 9, 10)
        self.assertEqual(before["beats"], 0)

    def test_edges_ignore_unknown_and_net_zero(self):
        # x→0 不算有效沿；b0→b1 在 t=20 算 posedge；t=30 同刻净零（1→1）不算任何沿。
        history = [(0, "bx"), (10, "b0"), (20, "b1"), (30, "b1"), (30, "b1"), (40, "b0")]
        self.assertEqual([tick for tick, _pre, _post in find_edges(history, 0, 41, "posedge")],
                         [20])
        self.assertEqual([tick for tick, _pre, _post in find_edges(history, 0, 41, "negedge")],
                         [40])

    def test_pre_post_strict_and_inclusive(self):
        history = [(0, "b0"), (10, "b1"), (10, "b0")]
        self.assertEqual(pre_post(history, 10), ("b0", "b0"))
        self.assertEqual(pre_post(history, 11), ("b0", "b0"))

    def test_xz_and_missing_are_counted_separately(self):
        src = _memory(valid_changes=[(0, "x"), (10, 1)])
        result = extract(src, "top.clk", [("data", "top.data")], 10, 11,
                         SampleConfig(valid="top.valid"))
        self.assertEqual(result["beats"], 0)
        self.assertEqual(result["skipped"]["valid_xz"], 1)
        # 存在但窗口前无历史值：标 missing 并单独计数（不是 0）；不存在的信号直接报错。
        late = MemoryWaveSource(
            [Signal(hier="top.clk", idcode=0, l=0, r=0),
             Signal(hier="top.late", idcode=1, l=15, r=0)],
            {"top.clk": [(0, 0), (10, 1)], "top.late": [(10, 9)]},
            timescale=Timescale(1, "ns"))
        result_late = extract(late, "top.clk", [("late", "top.late")], 10, 11,
                              SampleConfig(sample="pre"))
        self.assertEqual(result_late["beats"], 1)
        self.assertEqual(result_late["skipped"]["node_missing"], 1)
        self.assertTrue(result_late["samples"][0]["nodes"]["late"].get("missing"))
        with self.assertRaises(KeyError):
            extract(src, "top.clk", [("data", "top.no_such")], 10, 11)


class FourStateSamplerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src = open_source(os.path.join(WAVES, "fourstate.vcd"))

    @classmethod
    def tearDownClass(cls):
        cls.src.close()

    def test_real_vcd_same_time_sample(self):
        default = extract(self.src, "top.clk", [("data", "top.data")], 10, 11,
                          SampleConfig(valid="top.valid"))
        self.assertEqual(decode_value(default["samples"][0]["nodes"]["data"]["raw"]), 9)
        pre = extract(self.src, "top.clk", [("data", "top.data")], 10, 11,
                      SampleConfig(sample="pre", valid="top.valid"))
        self.assertEqual(decode_value(pre["samples"][0]["nodes"]["data"]["raw"]), 7)
        skipped = extract(self.src, "top.clk", [("data", "top.data")], 10, 11,
                          SampleConfig(valid="top.valid", valid_sample="post"))
        self.assertEqual(skipped["beats"], 0)
        outside = extract(self.src, "top.clk", [("data", "top.data")], 9, 10)
        self.assertEqual(outside["beats"], 0)

    def test_edges_posedge_negedge(self):
        pos = extract(self.src, "top.clk", [], 0, 41, SampleConfig())
        neg = extract(self.src, "top.clk", [], 0, 41, SampleConfig(edge="negedge"))
        self.assertEqual([s["tick"] for s in pos["samples"]], [10, 30])
        self.assertEqual([s["tick"] for s in neg["samples"]], [20, 40])


class GoldenSequenceTests(unittest.TestCase):
    """完整文件与黄金序列逐拍一致（P0b 的 26 拍 BEAT 日志导出的 CSV）。"""

    @classmethod
    def setUpClass(cls):
        cls.src = open_source(os.path.join(WAVES, "probe_2state.fst"))
        with open(os.path.join(REPO, "framework", "fixtures", "oss_probe",
                               "expected", "beats_seed7.csv"), encoding="utf-8") as fh:
            cls.golden = list(csv.DictReader(fh))

    @classmethod
    def tearDownClass(cls):
        cls.src.close()

    def test_every_posedge_matches_golden(self):
        nodes = [("data_in", "oss_probe_tb.data_in"),
                 ("valid_in", "oss_probe_tb.valid_in")]
        result = extract(self.src, "oss_probe_tb.clk", nodes,
                         int(self.golden[0]["time_ps"]), None, SampleConfig())
        self.assertEqual(result["beats"], len(self.golden))
        for sample, row in zip(result["samples"], self.golden):
            self.assertEqual(sample["tick"], int(row["time_ps"]))
            self.assertEqual(decode_value(sample["nodes"]["data_in"]["raw"]),
                             int(row["data_in"], 16))
            self.assertEqual(decode_value(sample["nodes"]["valid_in"]["raw"]),
                             int(row["valid_in"]))


if __name__ == "__main__":
    unittest.main()