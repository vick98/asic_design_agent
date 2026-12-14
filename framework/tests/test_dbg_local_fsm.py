# 作者：vick 邮箱：ykun@yk9811.com

"""P3c：dbg 本地 fsm（纯波形状态转移、sampling 两种模式、x/z 计数、不查 NPI）。"""

import json
import os
import shutil
import sys
import unittest

from framework import dbg
from framework.engine import record_run
from framework.state import init_sys, state_path
from framework.tests.util import RepoTest, checkout_root

REAL_REPO = checkout_root()
DEPS = os.path.join(REAL_REPO, "work", "deps")
if os.path.isdir(DEPS) and DEPS not in sys.path:
    sys.path.insert(0, DEPS)
WAVES = os.path.join(REAL_REPO, "framework", "fixtures", "waves")


class LocalFsmTests(RepoTest):

    def setUp(self):
        super().setUp()
        self.name = "demofsm" + self._testMethodName.replace("test_", "")
        init_sys(self.root, self.name)
        active = os.path.join(self.root, "toolchain", "active")
        with open(active, encoding="utf-8") as fh:
            self._active_original = fh.read()
        with open(active, "w", encoding="utf-8") as fh:
            fh.write("oss_verilator")
        self.addCleanup(self._restore_active)
        rel = os.path.join(self.name, "work", "waves", "probe.fst")
        full = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        shutil.copyfile(os.path.join(WAVES, "probe_2state.fst"), full)
        stat = os.stat(full)
        record_run(self.root, self.name, {
            "capability": "sim", "status": "pass", "summary": "sim pass",
            "profile_id": "oss_verilator",
            "scope": {"scenario": "sys", "module": "", "wave": "all",
                      "wave_format": "fst", "seeds": ["7"], "defines": []},
            "waves": [rel.replace(os.sep, "/")],
            "wave_manifest": [{
                "path": rel.replace(os.sep, "/"), "module": "dut", "variant": "base",
                "case": "1", "seed": "7", "attempt": "primary", "format": "fst",
                "size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "tag": "wave"}],
        })
        self.before = self._state_bytes()

    def _restore_active(self):
        with open(os.path.join(self.root, "toolchain", "active"), "w",
                  encoding="utf-8") as fh:
            fh.write(self._active_original)

    def _state_bytes(self):
        with open(state_path(self.root, self.name), "rb") as fh:
            return fh.read()

    def _dbg(self, *argv):
        return dbg.run_dbg(self.root, self.name, list(argv))

    def test_value_change_mode(self):
        text, code = self._dbg("fsm", "--case", "1", "--seed", "7",
                               "-s", "oss_probe_tb.state", "--json")
        self.assertEqual(code, 0, text)
        payload = json.loads(text)
        self.assertEqual(payload["sampling"], "value_change")
        self.assertIsNone(payload["edge"])
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["transitions"][0]["from"], "b000")
        self.assertEqual(payload["transitions"][0]["to"], "b001")
        self.assertEqual(payload["transitions"][0]["count"], 1)
        self.assertEqual(payload["x_entries"], 0)
        self.assertTrue(os.path.isfile(os.path.join(self.root, payload["file"])))

    def test_clock_edge_mode(self):
        text, code = self._dbg("fsm", "--case", "1", "--seed", "7",
                               "--clock", "oss_probe_tb.clk",
                               "-s", "oss_probe_tb.state", "--json")
        self.assertEqual(code, 0, text)
        payload = json.loads(text)
        self.assertEqual(payload["sampling"], "clock_edge")
        self.assertEqual(payload["edge"], "posedge")
        self.assertEqual(payload["count"], 1)
        self.assertGreater(payload["changes"], 0)

    def test_no_clock_rejects_explicit_edge(self):
        """§7.3.1：无时钟时没有“沿”，显式 --edge 必须拒绝而不是静默接受。"""
        text, code = self._dbg("fsm", "--case", "1", "--seed", "7",
                               "-s", "oss_probe_tb.state", "--edge", "negedge")
        self.assertEqual(code, 1, text)
        self.assertIn("不能指定 --edge", text)

    def test_clock_mode_sample_pre_and_post(self):
        text, code = self._dbg("fsm", "--case", "1", "--seed", "7",
                               "--clock", "oss_probe_tb.clk",
                               "-s", "oss_probe_tb.state", "--sample", "pre", "--json")
        self.assertEqual(code, 0, text)
        pre = json.loads(text)
        self.assertEqual(pre["sample"], "pre")
        self.assertEqual(pre["sampling"], "clock_edge")
        text, code = self._dbg("fsm", "--case", "1", "--seed", "7",
                               "--clock", "oss_probe_tb.clk",
                               "-s", "oss_probe_tb.state", "--edge", "negedge", "--json")
        self.assertEqual(code, 0, text)
        self.assertEqual(json.loads(text)["edge"], "negedge")

    def test_missing_signal_is_an_error(self):
        text, code = self._dbg("fsm", "--case", "1", "--seed", "7",
                               "-s", "top.no_such")
        self.assertEqual(code, 1, text)
        self.assertIn("MISSING_SIGNAL", text)

    def test_fsm_does_not_write_state(self):
        self._dbg("fsm", "--case", "1", "--seed", "7",
                  "-s", "oss_probe_tb.state")
        self.assertEqual(self._state_bytes(), self.before)


if __name__ == "__main__":
    unittest.main()
