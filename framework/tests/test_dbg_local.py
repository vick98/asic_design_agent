# 作者：vick 邮箱：ykun@yk9811.com

"""P2b：dbg 本地模式（无 MCP/SSH）——waves/signals/value/ctx/doctor 与选择语义。"""

import json
import os
import shutil
import sys
import unittest

from framework import dbg, waves
from framework.engine import record_run
from framework.state import init_sys, load_state, state_path
from framework.tests.util import RepoTest, checkout_root

REAL_REPO = checkout_root()
DEPS = os.path.join(REAL_REPO, "work", "deps")
if os.path.isdir(DEPS) and DEPS not in sys.path:
    sys.path.insert(0, DEPS)  # 开发证据目录里的 pywellen（正式环境按 requirements 安装）

FIXTURES = os.path.join(REAL_REPO, "framework", "fixtures", "waves")
FST = os.path.join(FIXTURES, "probe_2state.fst")

FLOW_DOC = """# demodb 处理流程

## 4. 节点表

| 节点 | 说明 | 来源 | 备注 |
|---|---|---|---|
| data_in | 输入 | TB | — |
| valid_in | 输入 | TB | — |
"""


class LocalDbgTests(RepoTest):

    def setUp(self):
        super().setUp()
        self.name = "demodb" + self._testMethodName.replace("test_", "")
        init_sys(self.root, self.name)
        os.makedirs(os.path.join(self.root, self.name, "flow_doc"), exist_ok=True)
        with open(os.path.join(self.root, self.name, "flow_doc",
                              "%s_flow.md" % self.name),
                  "w", encoding="utf-8") as fh:
            fh.write(FLOW_DOC)
        active = os.path.join(self.root, "toolchain", "active")
        with open(active, encoding="utf-8") as fh:
            self._active_original = fh.read()
        with open(active, "w", encoding="utf-8") as fh:
            fh.write("oss_verilator")
        self.addCleanup(self._restore_active)

    def _restore_active(self):
        active = os.path.join(self.root, "toolchain", "active")
        with open(active, "w", encoding="utf-8") as fh:
            fh.write(self._active_original)

    def _state_bytes(self):
        path = state_path(self.root, self.name)
        with open(path, "rb") as fh:
            return fh.read()

    def _add_wave(self, case=1, seed="7", run_suffix="", module="pubip_counter",
                  tag="wave", corrupt=False):
        rel = os.path.join(self.name, "work", "waves",
                           "probe_%s_%s%s.fst" % (case, seed, run_suffix))
        full = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        if corrupt:
            with open(full, "wb") as fh:
                fh.write(b"NOT-A-WAVE\x00\x01")
        else:
            shutil.copyfile(FST, full)
        stat = os.stat(full)
        result = {
            "capability": "sim", "status": "pass", "summary": "sim pass",
            "profile_id": "oss_verilator",
            "scope": {"scenario": "sys", "module": "", "wave": "all",
                      "wave_format": "fst", "seeds": [seed], "defines": []},
            "waves": [rel.replace(os.sep, "/")],
            "wave_manifest": [{
                "path": rel.replace(os.sep, "/"), "module": module,
                "variant": "base", "case": str(case), "seed": str(seed),
                "attempt": "primary", "format": "fst", "size": stat.st_size,
                "mtime_ns": stat.st_mtime_ns, "tag": tag,
            }],
        }
        return record_run(self.root, self.name, result)

    def _dbg(self, *argv):
        return dbg.run_dbg(self.root, self.name, list(argv))

    def test_waves_lists_manifest_with_freshness(self):
        rid = self._add_wave()
        text, code = self._dbg("waves")
        self.assertEqual(code, 0, text)
        self.assertIn(rid, text)
        self.assertIn("fresh", text)
        self.assertIn("fst", text)

    def test_waves_run_filter_and_no_wave(self):
        rid = self._add_wave()
        text, code = self._dbg("waves", "--run", rid)
        self.assertEqual(code, 0, text)
        self.assertIn(rid, text)
        text, code = self._dbg("waves", "--run", "R999")
        self.assertEqual(code, 1, text)
        self.assertIn("NO_WAVE", text)

    def test_signals_and_value_from_manifest(self):
        self._add_wave()
        text, code = self._dbg("signals", "--case", "1", "--seed", "7")
        self.assertEqual(code, 0, text)
        self.assertIn("oss_probe_tb.clk", text)
        self.assertIn("timescale 1ps", text)
        self.assertIn("fp:", text)
        text, code = self._dbg("value", "--case", "1", "--seed", "7",
                               "-s", "oss_probe_tb.data_in", "--time", "105000")
        self.assertEqual(code, 0, text)
        self.assertIn("= 9", text)
        self.assertIn("fp:", text)

    def test_value_before_first_event_is_missing_not_zero(self):
        self._add_wave()
        text, code = self._dbg("value", "--case", "1", "--seed", "7",
                               "-s", "oss_probe_tb.data_in", "--time", "1000")
        self.assertEqual(code, 0, text)
        self.assertIn("missing", text)

    def test_missing_signal_errors(self):
        self._add_wave()
        text, code = self._dbg("value", "--case", "1", "--seed", "7",
                               "-s", "top.no_such", "--time", "100")
        self.assertEqual(code, 1, text)
        self.assertIn("MISSING_SIGNAL", text)

    def test_ambiguous_wave_requires_seed(self):
        self._add_wave(case=1, seed="7")
        self._add_wave(case=1, seed="8")
        text, code = self._dbg("value", "--case", "1",
                               "-s", "oss_probe_tb.data_in", "--time", "105000")
        self.assertEqual(code, 1, text)
        self.assertIn("AMBIGUOUS_WAVE", text)
        self.assertIn("--seed", text)
        text, code = self._dbg("value", "--case", "1", "--seed", "7",
                               "-s", "oss_probe_tb.data_in", "--time", "105000")
        self.assertEqual(code, 0, text)

    def test_stale_wave_is_reported_without_fallback(self):
        self._add_wave()
        path = os.path.join(self.root, self.name, "work", "waves", "probe_1_7.fst")
        with open(path, "ab") as fh:
            fh.write(b"X")
        text, code = self._dbg("value", "--case", "1", "--seed", "7",
                               "-s", "oss_probe_tb.data_in", "--time", "105000")
        self.assertEqual(code, 1, text)
        self.assertIn("STALE_WAVE", text)
        self.assertIn("R001", text)

    def test_json_output_is_single_object(self):
        self._add_wave()
        text, code = self._dbg("waves", "--json")
        self.assertEqual(code, 0, text)
        payload = json.loads(text)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["count"], 1)
        text, code = self._dbg("value", "--json", "--case", "1", "--seed", "7",
                               "-s", "oss_probe_tb.data_in", "--time", "105000")
        payload = json.loads(text)
        self.assertEqual(payload["raw"], "b0000000000001001")
        self.assertEqual(payload["fp"]["format"], "fst")
        self.assertEqual(payload["fp"]["run"], "R001")

    def test_ctx_inherits_case_and_old_rev_is_rejected(self):
        self._add_wave()
        text, code = self._dbg("ctx", "set", "--case", "1", "--seed", "7")
        self.assertEqual(code, 0, text)
        text, code = self._dbg("value", "-s", "oss_probe_tb.data_in",
                               "--time", "105000")
        self.assertEqual(code, 0, text)
        text, code = self._dbg("value", "--ctx-rev", "0",
                               "-s", "oss_probe_tb.data_in", "--time", "105000")
        self.assertEqual(code, 2, text)
        self.assertIn("ctx_conflict", text)

    def test_local_dbg_does_not_write_state_json(self):
        self._add_wave()
        self.state_before = self._state_bytes()
        for argv in (("waves",), ("signals", "--case", "1", "--seed", "7"),
                     ("value", "--case", "1", "--seed", "7",
                      "-s", "oss_probe_tb.data_in", "--time", "105000")):
            self._dbg(*argv)
        self.assertEqual(self._state_bytes(), self.state_before)

    def test_ctx_inherits_module_and_tag(self):
        self._add_wave(module="dutmp", tag="custom")
        text, code = self._dbg("ctx", "set", "--module", "dutmp", "--tag", "custom")
        self.assertEqual(code, 0, text)
        text, code = self._dbg("value", "-s", "oss_probe_tb.data_in",
                               "--time", "105000", "--json")
        self.assertEqual(code, 0, text)
        payload = json.loads(text)
        self.assertEqual(payload["fp"]["module"], "dutmp")
        self.assertEqual(payload["fp"]["tag"], "custom")
        self.assertIn("module", payload["fp"]["from_ctx"])
        self.assertIn("tag", payload["fp"]["from_ctx"])

    def test_query_digest_changes_with_sampling_params(self):
        from framework import waves as wave_mod
        from types import SimpleNamespace
        base = dict(run=None, case="1", seed="7", module="m", variant="base",
                    attempt="primary", path="", full="", format="fst")
        entry = dict(base["entry"] if "entry" in base else {}, path="m/work/waves/a.fst",
                     format="fst", case="1", seed="7", module="m", variant="base",
                     attempt="primary")
        sel = {"entry": entry, "run": {"id": "R001"}, "path": "a.fst", "format": "fst"}
        values = []
        for extra in ({"node": None, "clock": None, "edge": None, "sample": None},
                      {"node": ["d=top.d"], "clock": "top.clk", "edge": "posedge", "sample": "post"},
                      {"node": ["d=top.d"], "clock": "top.clk", "edge": "negedge", "sample": "pre"}):
            opts = SimpleNamespace(run="R001", **{k: v for k, v in extra.items() if v is not None})
            for missing in ("case", "seed", "module", "variant", "attempt", "node", "clock", "edge", "sample"):
                if not hasattr(opts, missing):
                    setattr(opts, missing, None)
            fp = wave_mod.fp_for(sel, {"id": "R001"}, opts, ctx_rev=0,
                                 backend_version_text="0.25.7", sampling="x")
            values.append(fp["query_digest"])
        self.assertEqual(len(set(values)), 3, values)

    def test_backend_version_is_real(self):
        from framework import waves as wave_mod
        version = wave_mod.backend_version()
        self.assertTrue(version and version != "unknown", version)
        doctor = {item["name"]: item for item in wave_mod.doctor_items(self.root)}
        self.assertEqual(doctor["pywellen"]["status"], "ok")
        self.assertIn(version, doctor["pywellen"]["detail"])

    def test_corrupt_wave_error_is_understandable(self):
        self._add_wave(corrupt=True)
        text, code = self._dbg("value", "--case", "1", "--seed", "7",
                               "-s", "oss_probe_tb.data_in", "--time", "100",
                               "--json")
        self.assertEqual(code, 1, text)
        payload = json.loads(text)
        self.assertEqual(payload["error"]["code"], "DBG_ERROR")
        self.assertIn("波形", payload["error"]["message"])
        self.assertNotIn("Traceback", text)

    def test_ctx_and_doctor_do_not_write_state(self):
        self._add_wave()
        before = self._state_bytes()
        text, code = self._dbg("ctx", "set", "--case", "1")
        self.assertEqual(code, 0, text)
        text, code = dbg.run_dbg(self.root, "", ["doctor", "--json"])
        self.assertEqual(code, 0, text)
        self.assertEqual(self._state_bytes(), before)

    def test_explicit_run_does_not_inherit_ctx_module_tag_identity(self):
        """§4.3：显式切换 R 号时身份字段（含 module/tag）不继承，也不参与过滤。"""
        rid = self._add_wave(module="other", tag="customw")
        text, code = self._dbg("ctx", "set", "--module", "ctxmod", "--tag", "ctxtag")
        self.assertEqual(code, 0, text)
        text, code = self._dbg("value", "--run", rid, "-s", "oss_probe_tb.data_in",
                               "--time", "105000", "--json")
        self.assertEqual(code, 0, text)
        payload = json.loads(text)
        self.assertEqual(payload["fp"]["run"], rid)
        self.assertEqual(payload["fp"]["module"], "other")
        self.assertEqual(payload["fp"]["tag"], "customw")
        self.assertNotIn("module", payload["fp"]["from_ctx"])
        self.assertNotIn("tag", payload["fp"]["from_ctx"])

    def test_fp_distinguishes_run_file_seed_and_format(self):
        from framework import waves as wave_mod
        entry = {"path": "m/work/waves/a.fst", "format": "fst", "case": "1",
                 "seed": "7", "module": "m", "variant": "base", "attempt": "primary",
                 "run": "R001"}
        base = wave_mod.fp_for({"entry": entry, "run": {"id": "R001"},
                                "path": entry["path"], "format": "fst"},
                               {"id": "R001"}, object())
        other = wave_mod.fp_for({"entry": {**entry, "path": "m/work/waves/b.vcd",
                                           "format": "vcd", "seed": "8",
                                           "run": "R002"},
                                 "run": {"id": "R002"}, "path": "b.vcd",
                                 "format": "vcd"}, {"id": "R002"}, object())
        self.assertNotEqual(base["run"], other["run"])
        self.assertNotEqual(base["wave"], other["wave"])
        self.assertNotEqual(base["seed"], other["seed"])
        self.assertNotEqual(base["format"], other["format"])

    def test_query_path_outside_work_is_rejected(self):
        rel = os.path.join(self.name, "work", "waves", "bad.fst")
        full = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        shutil.copyfile(FST, full)
        entry = {"path": "../outside.fst", "format": "fst", "case": "1",
                 "seed": "7", "module": "m", "variant": "base", "attempt": "primary"}
        record_run(self.root, self.name, {
            "capability": "sim", "status": "pass", "summary": "x",
            "scope": {"scenario": "sys", "module": "", "wave": "all",
                      "wave_format": "fst", "seeds": ["7"], "defines": []},
            "waves": [entry["path"]],
            "wave_manifest": [dict(entry, size=os.path.getsize(full),
                                   mtime_ns=os.stat(full).st_mtime_ns, tag="wave")],
        })
        text, code = self._dbg("value", "--case", "1", "--seed", "7",
                               "-s", "oss_probe_tb.data_in", "--time", "100", "--json")
        self.assertEqual(code, 1, text)
        self.assertIn("STALE_WAVE", text)

    def test_fsm_output_has_no_driver_fields(self):
        self._add_wave()
        text, code = self._dbg("fsm", "--case", "1", "--seed", "7",
                               "-s", "oss_probe_tb.state", "--json")
        self.assertEqual(code, 0, text)
        payload = json.loads(text)
        for key in ("drivers", "driver", "npi", "from_npi", "active_driver"):
            self.assertNotIn(key, payload)

    def test_local_doctor_reports_env_and_smoke(self):
        text, code = dbg.run_dbg(self.root, "", ["doctor"])
        self.assertEqual(code, 0, text)
        for token in ("python", "pywellen", "verilator", "wave_smoke"):
            self.assertIn(token, text)
        text, code = dbg.run_dbg(self.root, "", ["doctor", "--json"])
        payload = json.loads(text)
        self.assertTrue(payload["ok"])


if __name__ == "__main__":
    unittest.main()
