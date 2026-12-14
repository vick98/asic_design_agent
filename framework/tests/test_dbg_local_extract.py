# 作者：vick 邮箱：ykun@yk9811.com

"""P2c：dbg 本地 extract（共享采样器 + 同刻样例 + 黄金逐拍）。"""

import csv
import json
import os
import shutil
import sys
import unittest

from framework import dbg
from framework.engine import record_run
from framework.state import init_sys, load_state, state_path
from framework.tests.util import RepoTest, checkout_root

REAL_REPO = checkout_root()
DEPS = os.path.join(REAL_REPO, "work", "deps")
if os.path.isdir(DEPS) and DEPS not in sys.path:
    sys.path.insert(0, DEPS)

WAVES = os.path.join(REAL_REPO, "framework", "fixtures", "waves")
GOLDEN = os.path.join(REAL_REPO, "framework", "fixtures", "oss_probe",
                      "expected", "beats_seed7.csv")

FLOW_DOC = """# demodx 处理流程

## 4. 节点表

| 节点 | 说明 | 来源 | 备注 |
|---|---|---|---|
| data | 数据 | TB | — |
| valid | 有效 | TB | — |
"""


def _copy_wave(root, name, filename):
    rel = os.path.join(name, "work", "waves", filename)
    full = os.path.join(root, rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    shutil.copyfile(os.path.join(WAVES, filename), full)
    return rel.replace(os.sep, "/"), full


def _record(root, name, rel, full, fmt, case, seed):
    stat = os.stat(full)
    return record_run(root, name, {
        "capability": "sim", "status": "pass", "summary": "sim pass",
        "profile_id": "oss_verilator",
        "scope": {"scenario": "sys", "module": "", "wave": "all",
                  "wave_format": fmt, "seeds": [seed], "defines": []},
        "waves": [rel],
        "wave_manifest": [{
            "path": rel, "module": "dut", "variant": "base", "case": str(case),
            "seed": str(seed), "attempt": "primary", "format": fmt,
            "size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "tag": "wave",
        }],
    })


class LocalExtractTests(RepoTest):

    def setUp(self):
        super().setUp()
        self.name = "demodx" + self._testMethodName.replace("test_", "")
        init_sys(self.root, self.name)
        os.makedirs(os.path.join(self.root, self.name, "flow_doc"), exist_ok=True)
        with open(os.path.join(self.root, self.name, "flow_doc",
                              "%s_flow.md" % self.name), "w", encoding="utf-8") as fh:
            fh.write(FLOW_DOC)
        active = os.path.join(self.root, "toolchain", "active")
        with open(active, encoding="utf-8") as fh:
            self._active_original = fh.read()
        with open(active, "w", encoding="utf-8") as fh:
            fh.write("oss_verilator")
        self.addCleanup(self._restore_active)

    def _restore_active(self):
        with open(os.path.join(self.root, "toolchain", "active"), "w",
                  encoding="utf-8") as fh:
            fh.write(self._active_original)

    def _state_bytes(self):
        with open(state_path(self.root, self.name), "rb") as fh:
            return fh.read()

    def _dbg(self, *argv):
        return dbg.run_dbg(self.root, self.name, list(argv))

    def _probe_run(self):
        rel, full = _copy_wave(self.root, self.name, "probe_2state.fst")
        return _record(self.root, self.name, rel, full, "fst", 1, "7")

    def test_extract_matches_golden_sequence(self):
        self._probe_run()
        self.before = self._state_bytes()
        text, code = self._dbg(
            "extract", "--case", "1", "--seed", "7",
            "--clock", "oss_probe_tb.clk",
            "--node", "data=oss_probe_tb.data_in",
            "--node", "valid=oss_probe_tb.valid_in",
            "--start", "45000", "--json")
        self.assertEqual(code, 0, text)
        payload = json.loads(text)
        self.assertEqual(payload["samples"], 26)
        self.assertEqual(payload["edge"], "posedge")
        self.assertIn("clock_edge:posedge", payload["sample_semantics"])
        self.assertIn("data:post", payload["sample_semantics"])
        self.assertEqual(payload["timescale"], "1ps")
        self.assertTrue(payload["preview_omitted"])
        with open(os.path.join(self.root, payload["file"]), encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        with open(GOLDEN, encoding="utf-8") as fh:
            golden = list(csv.DictReader(fh))
        self.assertEqual(len(rows), len(golden))
        sys.path.insert(0, os.path.join(REAL_REPO, "toolchain", "eda-mcp", "src"))
        from eda_mcp.wave_source import decode_value
        for row, want in zip(rows, golden):
            self.assertEqual(int(row["tick"]), int(want["time_ps"]))
            self.assertEqual(decode_value(row["data"]), int(want["data_in"], 16))
            self.assertEqual(decode_value(row["valid"]), int(want["valid_in"]))
        self.assertEqual(self._state_bytes(), self.before)

    def test_same_time_fixture_default_and_pre(self):
        rel, full = _copy_wave(self.root, self.name, "fourstate.vcd")
        _record(self.root, self.name, rel, full, "vcd", 1, "7")
        nodes = ("--node", "data=top.data", "--node", "valid=top.valid")
        common = ("extract", "--case", "1", "--seed", "7",
                  "--clock", "top.clk", "--valid", "top.valid",
                  "--start", "10", "--end", "11", "--json")
        text, code = self._dbg(*common, *nodes)
        default = json.loads(text)
        self.assertEqual(default["samples"], 1)
        self.assertEqual(default["skipped"]["valid_zero"], 0)
        text, code = self._dbg(*common, *nodes, "--sample", "pre")
        pre = json.loads(text)
        from eda_mcp.wave_source import decode_value
        self.assertEqual(decode_value(pre["preview"][0][2]), 7)
        text, code = self._dbg(*common, *nodes, "--valid-sample", "post")
        post = json.loads(text)
        self.assertEqual(post["samples"], 0)
        self.assertEqual(post["skipped"]["valid_zero"], 1)

    def test_node_must_be_in_flow_node_table(self):
        self._probe_run()
        text, code = self._dbg(
            "extract", "--case", "1", "--seed", "7",
            "--clock", "oss_probe_tb.clk", "--node", "nope=oss_probe_tb.data_in")
        self.assertEqual(code, 1, text)
        self.assertIn("节点名不在行 2 节点表里", text)

    def test_missing_signal_is_an_error(self):
        self._probe_run()
        text, code = self._dbg(
            "extract", "--case", "1", "--seed", "7",
            "--clock", "oss_probe_tb.clk",
            "--node", "data=oss_probe_tb.no_such")
        self.assertEqual(code, 1, text)
        self.assertIn("MISSING_SIGNAL", text)


if __name__ == "__main__":
    unittest.main()
