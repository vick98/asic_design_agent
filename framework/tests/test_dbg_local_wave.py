# 作者：vick 邮箱：ykun@yk9811.com

"""P3d：dbg 本地 wave（WaveDrom JSON；宽总线完整值不因标签而丢失）。"""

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


class LocalWaveTests(RepoTest):

    def setUp(self):
        super().setUp()
        self.name = "demowave" + self._testMethodName.replace("test_", "")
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

    def test_wide_bus_data_is_kept_in_full(self):
        text, code = self._dbg("wave", "--case", "1", "--seed", "7",
                               "-s", "oss_probe_tb.wide_q",
                               "--start", "0", "--end", "106000", "--json")
        self.assertEqual(code, 0, text)
        payload = json.loads(text)
        entry = payload["signal"][0]
        self.assertEqual(entry["name"], "oss_probe_tb.wide_q")
        self.assertIn("=", entry["wave"])
        data = entry["data"]
        self.assertTrue(data)
        full = entry["data_full"]
        self.assertTrue(full)
        self.assertTrue(all(item.startswith("b") and len(item) == 65 for item in full),
                        full[:3])
        self.assertEqual(payload["format"], "fst")
        self.assertTrue(os.path.isfile(os.path.join(self.root, payload["file"])))

    def test_bit_signal_and_clock_centered_window(self):
        text, code = self._dbg("wave", "--case", "1", "--seed", "7",
                               "-s", "oss_probe_tb.clk", "--clock", "oss_probe_tb.clk",
                               "-t", "50000", "-c", "4", "--json")
        self.assertEqual(code, 0, text)
        payload = json.loads(text)
        entry = payload["signal"][0]
        self.assertTrue(set(entry["wave"]) <= set("p."))
        window = payload["window"]
        self.assertEqual(window["end"] - window["start"], 4 * 10000)

    def test_summary_flip_is_implemented_not_ignored(self):
        text, code = self._dbg("wave", "--case", "1", "--seed", "7",
                               "-s", "oss_probe_tb.data_in", "--start", "0",
                               "--end", "106000", "--summary", "flip", "--json")
        self.assertEqual(code, 0, text)
        payload = json.loads(text)
        self.assertEqual(payload["summary"], "flip")
        self.assertTrue(os.path.isfile(os.path.join(self.root, payload["flips_file"])))
        flips = payload["flips"]["oss_probe_tb.data_in"]
        self.assertTrue(flips)
        self.assertEqual(flips[0]["time"], 46000)
        text, code = self._dbg("wave", "--case", "1", "--seed", "7",
                               "-s", "oss_probe_tb.data_in", "--start", "0",
                               "--end", "106000", "--summary", "flip")
        self.assertIn("翻转段摘要", text)

    def test_wavedrom_generator_is_shared_with_eda_mcp(self):
        from eda_mcp.wavedrom import SignalTable, WaveDrom, wave_from_source
        from eda_mcp.wellen_source import open_source
        full = os.path.join(self.root, self.name, "work", "waves", "probe.fst")
        source = open_source(full)
        try:
            clock = "oss_probe_tb.clk"
            changes = list(source.wave([clock], 0, None)[0].changes)
            rising, falling = [], []
            for (_, prev), (tick, value) in zip(changes, changes[1:]):
                if prev == "b0" and value == "b1":
                    rising.append(tick)
                elif prev == "b1" and value == "b0":
                    falling.append(tick)
            engine = WaveDrom(
                SignalTable(source.signals()), clock,
                source.wave([clock], 0, None)[0].idcode, rising, falling,
                lambda hier: source.wave([hier], 0, None)[0].changes)
            direct = json.loads(engine.generate(["oss_probe_tb.data_in"], 0, 106000))
            shared = wave_from_source(source, ["oss_probe_tb.data_in"], 0, 106000,
                                      clock=clock)
            for got, want in zip(shared["signal"], direct["signal"]):
                self.assertEqual(got["wave"], want["wave"])
                self.assertEqual(got.get("data"), want.get("data"))
                self.assertEqual(got["name"], want["name"])
        finally:
            source.close()

    def test_missing_signal_is_an_error(self):
        text, code = self._dbg("wave", "--case", "1", "--seed", "7",
                               "-s", "top.no_such", "--start", "0", "--end", "10")
        self.assertEqual(code, 1, text)
        self.assertIn("MISSING_SIGNAL", text)

    def test_wave_does_not_write_state(self):
        self._dbg("wave", "--case", "1", "--seed", "7",
                  "-s", "oss_probe_tb.clk", "--start", "0", "--end", "100000")
        self.assertEqual(self._state_bytes(), self.before)


if __name__ == "__main__":
    unittest.main()
