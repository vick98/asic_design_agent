# 作者：vick 邮箱：ykun@yk9811.com

"""P3b：dbg 本地 diff（首分歧、不可比较、跨 seed 约束、时钟沿失配）。"""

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


class LocalDiffTests(RepoTest):

    def setUp(self):
        super().setUp()
        self.name = "demodiff" + self._testMethodName.replace("test_", "")
        init_sys(self.root, self.name)
        active = os.path.join(self.root, "toolchain", "active")
        with open(active, encoding="utf-8") as fh:
            self._active_original = fh.read()
        with open(active, "w", encoding="utf-8") as fh:
            fh.write("oss_verilator")
        self.addCleanup(self._restore_active)
        self._seq = 0

    def _restore_active(self):
        with open(os.path.join(self.root, "toolchain", "active"), "w",
                  encoding="utf-8") as fh:
            fh.write(self._active_original)

    def _state_bytes(self):
        with open(state_path(self.root, self.name), "rb") as fh:
            return fh.read()

    def _add(self, filename, fmt, seed="7", case="1", transform=None):
        self._seq += 1
        rel = os.path.join(self.name, "work", "waves",
                           "%s_%s_%s_%d.%s" % (filename, case, seed, self._seq, fmt))
        full = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        src = os.path.join(WAVES, filename)
        if transform:
            with open(src, encoding="utf-8") as fh:
                text = fh.read()
            text = transform(text)
            with open(full, "w", encoding="utf-8") as fh:
                fh.write(text)
        else:
            shutil.copyfile(src, full)
        stat = os.stat(full)
        return record_run(self.root, self.name, {
            "capability": "sim", "status": "pass", "summary": "sim pass",
            "profile_id": "oss_verilator",
            "scope": {"scenario": "sys", "module": "", "wave": "all",
                      "wave_format": fmt, "seeds": [seed], "defines": []},
            "waves": [rel.replace(os.sep, "/")],
            "wave_manifest": [{
                "path": rel.replace(os.sep, "/"), "module": "dut", "variant": "base",
                "case": case, "seed": seed, "attempt": "primary", "format": fmt,
                "size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "tag": "wave"}],
        })

    def _add_run(self, specs, status="pass"):
        """同一运行记录里登记多份波形：specs=[(filename, fmt, seed, case, transform)]。"""
        paths = []
        for filename, fmt, seed, case, transform in specs:
            rel = os.path.join(self.name, "work", "waves",
                               "%s_%s_%s_%s.%s" % (filename, case, seed, len(paths), fmt))
            full = os.path.join(self.root, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            src = os.path.join(WAVES, filename)
            if transform:
                with open(src, encoding="utf-8") as fh:
                    text = transform(fh.read())
                with open(full, "w", encoding="utf-8") as fh:
                    fh.write(text)
            else:
                shutil.copyfile(src, full)
            stat = os.stat(full)
            paths.append((rel.replace(os.sep, "/"), stat, fmt, seed, case))
        manifest = [{
            "path": rel, "module": "dut", "variant": "base", "case": case,
            "seed": seed, "attempt": "primary", "format": fmt,
            "size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "tag": "wave"}
            for rel, stat, fmt, seed, case in paths]
        return record_run(self.root, self.name, {
            "capability": "sim", "status": status, "summary": "sim " + status,
            "profile_id": "oss_verilator",
            "scope": {"scenario": "sys", "module": "", "wave": "all",
                      "wave_format": "vcd", "seeds": [paths[0][3]], "defines": []},
            "waves": [rel for rel, *_rest in paths],
            "wave_manifest": manifest,
        })

    def _dbg(self, *argv):
        return dbg.run_dbg(self.root, self.name, list(argv))

    def test_identical_waves_report_no_divergence(self):
        r1 = self._add("probe_2state.fst", "fst", seed="7", case="1")
        r2 = self._add("probe_2state.fst", "fst", seed="7", case="1")
        text, code = self._dbg("diff", "--run", r1, "--run", r2, "--json")
        self.assertEqual(code, 0, text)
        payload = json.loads(text)
        self.assertIsNone(payload["first_divergence"])
        self.assertEqual(len(payload["inputs"]), 2)

    def test_modified_value_reports_first_divergence(self):
        base = self._add("fourstate.vcd", "vcd", seed="7", case="1")
        changed = self._add(
            "fourstate.vcd", "vcd", seed="7", case="1",
            transform=lambda text: text.replace(
                "b0000000000001001 #", "b0000000000001000 #"))
        text, code = self._dbg("diff", "--run", base, "--run", changed, "--json")
        self.assertEqual(code, 0, text)
        payload = json.loads(text)
        self.assertEqual(payload["first_divergence"], 10)
        self.assertEqual(payload["signals"][0]["hier"], "top.data")
        self.assertEqual(payload["signals"][0]["values"][1], "b0000000000001000")

    def test_window_excludes_divergence_outside_it(self):
        """§4.3 --start/--end 生效：t=10 的改值不能出现在窗口外结果里。"""
        base = self._add("fourstate.vcd", "vcd", seed="7", case="1")
        def _transient(text):
            text = text.replace("b0000000000001001 #", "b0000000000001000 #")
            # t=11 恢复为 9：让差异只存在于 t=10 那一拍，窗口外不应再出现。
            text = text.replace("#11" + chr(10) + "b0011 %",
                                "#11" + chr(10) + "b0011 %" + chr(10) + "b0000000000001001 #")
            return text

        changed = self._add("fourstate.vcd", "vcd", seed="7", case="1",
                            transform=_transient)
        text, code = self._dbg("diff", "--run", base, "--run", changed, "--json")
        self.assertEqual(json.loads(text)["first_divergence"], 10)
        inside = self._dbg("diff", "--run", base, "--run", changed,
                           "--start", "0ns", "--end", "11ns", "--json")
        self.assertEqual(inside[1], 0, inside[0])
        self.assertEqual(json.loads(inside[0])["first_divergence"], 10)
        later = self._dbg("diff", "--run", base, "--run", changed,
                          "--start", "11ns", "--json")
        self.assertEqual(later[1], 0, later[0])
        self.assertIsNone(json.loads(later[0])["first_divergence"])
        before = self._dbg("diff", "--run", base, "--run", changed,
                           "--end", "10ns", "--json")
        self.assertEqual(before[1], 0, before[0])
        self.assertIsNone(json.loads(before[0])["first_divergence"])

    def test_same_run_multi_case_is_selected_by_case(self):
        rid = self._add_run([
            ("fourstate.vcd", "vcd", "7", "basic", None),
            ("fourstate.vcd", "vcd", "7", "cnt_end",
             lambda text: text.replace("b0000000000001001 #",
                                       "b0000000000001000 #")),
        ])
        text, code = self._dbg("diff", "--run", rid, "--case", "basic",
                               "--case", "cnt_end", "--json")
        self.assertEqual(code, 0, text)
        payload = json.loads(text)
        self.assertEqual(payload["first_divergence"], 10)
        self.assertEqual(len(payload["inputs"]), 2)

    def test_multi_run_shared_case_and_seed(self):
        r1 = self._add("fourstate.vcd", "vcd", seed="7", case="basic")
        r2 = self._add("fourstate.vcd", "vcd", seed="7", case="basic")
        text, code = self._dbg("diff", "--run", r1, "--run", r2,
                               "--case", "basic", "--seed", "7", "--json")
        self.assertEqual(code, 0, text)
        self.assertEqual(len(json.loads(text)["inputs"]), 2)

    def test_cross_run_different_cases_is_rejected(self):
        r1 = self._add("fourstate.vcd", "vcd", seed="7", case="basic")
        r2 = self._add("fourstate.vcd", "vcd", seed="7", case="cnt_end")
        text, code = self._dbg("diff", "--run", r1, "--run", r2, "--json")
        self.assertEqual(code, 1, text)
        self.assertIn("同一 case", text)

    def test_explicit_runs_do_not_inherit_ctx_module_tag(self):
        """显式多 R 时身份字段不继承：ctx module/tag 不得把某一份波形过滤掉。"""
        r1 = self._add("fourstate.vcd", "vcd", seed="7", case="1")
        r2 = self._add("fourstate.vcd", "vcd", seed="7", case="1")
        # ctx tag 与两份波形都不匹配；若仍继承 tag 过滤，两份都会被过滤掉。
        text, code = self._dbg("ctx", "set", "--module", "dut", "--tag", "ctxtag")
        self.assertEqual(code, 0, text)
        text, code = self._dbg("diff", "--run", r1, "--run", r2,
                               "--clock", "top.clk", "--json")
        self.assertEqual(code, 0, text)
        payload = json.loads(text)
        self.assertEqual(len(payload["inputs"]), 2)
        for item in payload["inputs"]:
            self.assertNotIn("module", item["fp"]["from_ctx"])
            self.assertNotIn("tag", item["fp"]["from_ctx"])

    def test_explicit_run_does_not_inherit_ctx_case_seed(self):
        r1 = self._add("fourstate.vcd", "vcd", seed="8", case="other")
        text, code = self._dbg("ctx", "set", "--case", "1", "--seed", "7")
        self.assertEqual(code, 0, text)
        text, code = self._dbg("value", "--run", r1, "-s", "top.data",
                               "--time", "10", "--json")
        self.assertEqual(code, 0, text)
        payload = json.loads(text)
        self.assertEqual(payload["fp"]["run"], r1)
        self.assertEqual(payload["fp"]["case"], "other")
        self.assertNotIn("case", payload["fp"]["from_ctx"])
        self.assertNotIn("seed", payload["fp"]["from_ctx"])

    def test_diff_sample_pre_vs_post(self):
        base = self._add("fourstate.vcd", "vcd", seed="7", case="1")
        changed = self._add(
            "fourstate.vcd", "vcd", seed="7", case="1",
            transform=lambda text: text.replace("b0000000000001001 #",
                                                "b0000000000001000 #"))
        text, code = self._dbg("diff", "--run", base, "--run", changed, "--json")
        post = json.loads(text)
        self.assertEqual(post["first_divergence"], 10)
        self.assertEqual(post["sample"], None)  # 无线钟时 event_merge，不列 sample
        text, code = self._dbg("diff", "--run", base, "--run", changed,
                               "--clock", "top.clk", "--sample", "pre", "--json")
        self.assertEqual(code, 0, text)
        pre = json.loads(text)
        self.assertEqual(pre["edge"], "posedge")
        self.assertEqual(pre["sample"], "pre")
        # 沿前采样：t=10 沿上仍看到旧值（两侧同 7），不报该拍分歧。
        self.assertNotEqual(pre.get("first_divergence"), 10)

    def test_missing_signal_is_not_comparable(self):
        r1 = self._add("probe_2state.fst", "fst", seed="7", case="1")
        r2 = self._add("fourstate.vcd", "vcd", seed="7", case="1")
        text, code = self._dbg("diff", "--run", r1, "--run", r2, "--json")
        self.assertEqual(code, 1, text)
        payload = json.loads(text)
        self.assertEqual(payload["error"]["code"], "SIGNAL_MISSING")

    def test_cross_seed_requires_explicit_flag(self):
        r1 = self._add("probe_2state.fst", "fst", seed="7", case="1")
        r2 = self._add("probe_2state.fst", "fst", seed="8", case="1")
        text, code = self._dbg("diff", "--run", r1, "--run", r2)
        self.assertEqual(code, 1, text)
        self.assertIn("跨 seed", text)
        text, code = self._dbg("diff", "--run", r1, "--run", r2,
                               "--seed", "7", "--seed", "8", "--allow-cross-seed", "--json")
        self.assertEqual(code, 0, text)
        payload = json.loads(text)
        self.assertTrue(payload["cross_seed"])

    def test_clock_edge_mismatch_reports_first_edge(self):
        base = self._add("fourstate.vcd", "vcd", seed="7", case="1")
        changed = self._add(
            "fourstate.vcd", "vcd", seed="7", case="1",
            transform=lambda text: text.replace("#10\n1!\n", "#10\n"))
        text, code = self._dbg("diff", "--run", base, "--run", changed,
                               "--clock", "top.clk", "--json")
        self.assertEqual(code, 1, text)
        payload = json.loads(text)
        self.assertEqual(payload["error"]["code"], "CLOCK_EDGE_MISMATCH")

    def test_diff_does_not_write_state(self):
        r1 = self._add("probe_2state.fst", "fst", seed="7", case="1")
        r2 = self._add("probe_2state.fst", "fst", seed="7", case="1")
        before = self._state_bytes()
        self._dbg("diff", "--run", r1, "--run", r2)
        self.assertEqual(self._state_bytes(), before)


if __name__ == "__main__":
    unittest.main()
