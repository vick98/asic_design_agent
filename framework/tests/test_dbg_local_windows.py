# 作者：vick 邮箱：ykun@yk9811.com

"""P3a：dbg 本地 windows（WaveSource 区间搜索 + 不可决 + 截断不报完整）。"""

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


class LocalWindowsTests(RepoTest):

    def setUp(self):
        super().setUp()
        self.name = "demowin" + self._testMethodName.replace("test_", "")
        init_sys(self.root, self.name)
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

    def _wave(self, filename, fmt, case=1, seed="7"):
        rel = os.path.join(self.name, "work", "waves", filename)
        full = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        shutil.copyfile(os.path.join(WAVES, filename), full)
        stat = os.stat(full)
        record_run(self.root, self.name, {
            "capability": "sim", "status": "pass", "summary": "sim pass",
            "profile_id": "oss_verilator",
            "scope": {"scenario": "sys", "module": "", "wave": "all",
                      "wave_format": fmt, "seeds": [seed], "defines": []},
            "waves": [rel],
            "wave_manifest": [{
                "path": rel.replace(os.sep, "/"), "module": "dut", "variant": "base",
                "case": str(case), "seed": str(seed), "attempt": "primary",
                "format": fmt, "size": stat.st_size, "mtime_ns": stat.st_mtime_ns,
                "tag": "wave"}],
        })

    def _dbg(self, *argv):
        return dbg.run_dbg(self.root, self.name, list(argv))

    def test_windows_json_and_sidecar(self):
        self._wave("probe_2state.fst", "fst")
        text, code = self._dbg("windows", "--case", "1", "--seed", "7",
                               "--expr", "oss_probe_tb.valid_in == 1", "--json")
        self.assertEqual(code, 0, text)
        payload = json.loads(text)
        self.assertTrue(payload["ok"])
        self.assertGreater(payload["total_hits"], 0)
        self.assertFalse(payload["truncated"])
        self.assertEqual(payload["fp"]["format"], "fst")
        self.assertTrue(os.path.isfile(os.path.join(self.root, payload["file"])))

    def test_limit_truncation_is_explicit(self):
        self._wave("probe_2state.fst", "fst")
        text, code = self._dbg("windows", "--case", "1", "--seed", "7",
                               "--expr", "oss_probe_tb.valid_in == 1",
                               "--limit", "1", "--json")
        payload = json.loads(text)
        self.assertEqual(len(payload["hits"]), 1)
        self.assertTrue(payload["truncated"])
        self.assertGreater(payload["total_hits"], 1)

    def test_undecidable_time_from_four_state_fixture(self):
        self._wave("fourstate.vcd", "vcd")
        text, code = self._dbg("windows", "--case", "1", "--seed", "7",
                               "--expr", "top.xflag == 1", "--json")
        self.assertEqual(code, 0, text)
        payload = json.loads(text)
        self.assertGreater(payload["undecidable_time"], 0)
        self.assertGreaterEqual(payload["total_hits"], 1)

    def test_omitted_end_uses_last_event_without_extra_tick(self):
        """§7.3.1：省略 --end 时包含文件最后一个事件，不能把持续时间凭空延长。"""
        self._wave("fourstate.vcd", "vcd")
        text, code = self._dbg("windows", "--case", "1", "--seed", "7",
                               "--expr", "top.data > 0", "--json")
        self.assertEqual(code, 0, text)
        payload = json.loads(text)
        for hit in payload["hits"]:
            if hit["open_ended"]:
                self.assertEqual(hit["end"], payload["window"]["end"])
                self.assertEqual(hit["duration"],
                                 payload["window"]["end"] - hit["start"])

    def test_missing_signal_error(self):
        self._wave("probe_2state.fst", "fst")
        text, code = self._dbg("windows", "--case", "1", "--seed", "7",
                               "--expr", "top.no_such == 1", "--json")
        self.assertEqual(code, 1, text)
        payload = json.loads(text)
        self.assertEqual(payload["error"]["code"], "MISSING_SIGNAL")

    def test_windows_does_not_write_state(self):
        self._wave("probe_2state.fst", "fst")
        self.before = self._state_bytes()
        self._dbg("windows", "--case", "1", "--seed", "7",
                  "--expr", "oss_probe_tb.valid_in == 1")
        self.assertEqual(self._state_bytes(), self.before)


if __name__ == "__main__":
    unittest.main()
