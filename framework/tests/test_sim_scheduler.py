# 作者：vick 邮箱：ykun@yk9811.com

"""P1b/P1c/P1d：逐例调度器、本地波形登记与 on-fail 重放（框架侧契约）。

用临时副本里造的回显驱动（协议与 toolchain/profiles/oss_verilator 相同，假仿真器只打日志）
验证：
- P1b：off/all 逐例结果一致；单变体只编译一次；漏一例+重复一例总数相同仍失败；
- P1c：wave_manifest 拒绝对路径/软链越界/空文件/格式不符；旧文件不冒领；移动工作区仍可定位；
- P1d：on-fail 只重放 FAIL，原结果不改写，重放 PASS 标 not_reproduced，首跑只计一次。
"""

import json
import os

from framework import dbg
import shutil
import tempfile
import unittest

from framework.engine import record_run
from framework.profile_run import (
    _local_wave_manifest, _replay_verdicts, run_sim,
)
from framework.state import init_sys, load_state
from framework.tests.util import RepoTest


DRIVER = """\"\"\"测试用逐例调度驱动（假仿真器）。\"\"\"
import json
import os

CASE_SCHEDULER = True
REPLAY = True
REJECT_SEED_ZERO = True


def _wlog(lines, module, variant, case, seed, attempt, result, pass_n, fail_n):
    lines.append('echo "CASE_BEGIN module=%s variant=%s case=%s seed=%s attempt=%s"'
                 % (module, variant, case, seed, attempt))
    lines.append('echo "CASE_END module=%s variant=%s case=%s seed=%s attempt=%s result=%s pass=%d fail=%d log=%s_%s.log"'
                 % (module, variant, case, seed, attempt, result, pass_n, fail_n,
                    case, attempt))


def _emit_wave(lines, profile, module, variant, case, seed, attempt, wave_format):
    path = "pub_code/work/%s/waves/%s_%s_%s_%s.%s" % (
        module, module, variant, case, seed, wave_format)
    full = os.path.join(profile["local_root"], path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "wb") as fh:
        fh.write(b"FAKE-WAVE")
    lines.append('echo "WAVE module=%s variant=%s case=%s seed=%s attempt=%s path=%s"'
                 % (module, variant, case, seed, attempt, path))


def remote_script(profile, scenario, sys_name, module, wave="off", coverage=False,
                  compile_only=False, tc="", seed="", seeds=None, wall=3600,
                  timeout_us="", defines=(), cases=None, selected=None,
                  wave_format="fst"):
    del scenario, sys_name, coverage, tc, seed, seeds, wall, timeout_us
    drop_dup = "DROP_DUP" in defines
    fail_case = "basic" if "FAIL_BASIC" in defines else ""
    error_case = "cnt_end" if "ERROR_BASIC" in defines else ""
    lines = ["echo TOOL_VERSION sim fake-verilator-1.0"]
    variants = sorted({row[1] for row in selected or ()})
    for variant in variants:
        lines.append('echo "VARIANT_COMPILE variant=%s defines=- rc=0"' % variant)
    if compile_only:
        lines.append("echo COMPILE_ONLY")
        return "\\n".join(lines) + "\\n"
    rows = list(selected or ())
    if drop_dup and len(rows) > 1:
        rows[0] = rows[1]
    for module_name, variant, case, one_seed in rows:
        if case == error_case:
            # R2b：进程错误（缺 RESULT/CASE 证据）不得进入重放筛选。
            result = "ERROR"
            fail_n = 0
        elif case == fail_case:
            result = "FAIL"
            fail_n = 1
        else:
            result = "PASS"
            fail_n = 0
        _wlog(lines, module_name, variant, case, one_seed, "primary", result, 1, fail_n)
        if wave == "all":
            _emit_wave(lines, profile, module_name, variant, case, one_seed, "primary",
                       wave_format)
    return "\\n".join(lines) + "\\n"


def replay_script(profile, scenario, sys_name, module, wave="on-fail",
                  wave_format="fst", failed=None, **_kwargs):
    del scenario, sys_name, module, wave
    lines = ["echo TOOL_VERSION sim fake-verilator-1.0"]
    for item in failed or ():
        variant = item.get("variant") or "base"
        case = item["case"]
        seed = str(item.get("seed") or "")
        _wlog(lines, item.get("module") or "", variant, case, seed, "replay",
              "PASS", 1, 0)
        _emit_wave(lines, profile, item.get("module") or "", variant, case, seed,
                   "replay", wave_format)
    return "\\n".join(lines) + "\\n"


def _kv(text):
    return dict(item.split("=", 1) for item in text.split() if "=" in item)


def parse(capability, log_text, artifact_dir=""):
    del capability, artifact_dir
    text = log_text or ""
    checks = {"result_pass": 0, "result_fail": 0, "compile_error": 0,
              "executed_cases": [], "compiled_variants": [], "waves": []}
    for line in text.splitlines():
        if line.startswith("VARIANT_COMPILE "):
            checks["compiled_variants"].append(_kv(line[len("VARIANT_COMPILE "):]))
        elif line.startswith("CASE_END "):
            fields = _kv(line[len("CASE_END "):])
            entry = {"module": fields.get("module") or "",
                     "variant": fields.get("variant") or "base",
                     "case": fields.get("case") or "",
                     "seed": fields.get("seed") or "",
                     "attempt": fields.get("attempt") or "primary",
                     "result": fields.get("result") or "ERROR"}
            if entry["attempt"] == "replay":
                checks.setdefault("replay_cases", []).append(entry)
            else:
                checks["executed_cases"].append(entry)
                if entry["result"] == "PASS":
                    checks["result_pass"] += 1
                else:
                    checks["result_fail"] += 1
        elif line.startswith("WAVE "):
            fields = _kv(line[len("WAVE "):])
            checks["waves"].append(fields)
    return checks
"""


PROFILE = """id: sched_echo
title: 逐例调度回显剖面
transport: local
local_root: ""
mirror_root: ""
tools:
  sim: {available: true}
"""


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


class SchedulerRunTests(RepoTest):
    def setUp(self):
        super().setUp()
        self.name = "schedsys"
        init_sys(self.root, self.name)
        base = os.path.join(self.root, "toolchain", "profiles", "sched_echo")
        _write(os.path.join(base, "profile.yaml"), PROFILE)
        _write(os.path.join(base, "drivers", "sim.py"), DRIVER)
        self.active = os.path.join(self.root, "toolchain", "active")
        with open(self.active, encoding="utf-8") as fh:
            self._original_active = fh.read()
        self.addCleanup(_write, self.active, self._original_active)
        _write(self.active, "sched_echo\n")

    def _sim(self, **overrides):
        req = {"scenario": "pubip", "sys": "", "module": "pubip_counter",
               "wave": "off", "wave_format": "fst", "seed": "7", "seeds": [],
               "defines": [], "coverage": False, "compile_only": False,
               "dry_run": False, "wall": 60, "timeout_us": "", "tc": "",
               "no_sync": True, "no_record": True}
        req.update(overrides)
        return run_sim(req)

    def test_off_and_all_have_identical_per_case_results(self):
        off = self._sim(wave="off")
        all_ = self._sim(wave="all")
        self.assertEqual(off["status"], "pass", off)
        self.assertEqual(all_["status"], "pass", all_)
        off_cases = [(e["variant"], e["case"], e["result"])
                     for e in off["checks"]["executed_cases"]]
        all_cases = [(e["variant"], e["case"], e["result"])
                     for e in all_["checks"]["executed_cases"]]
        self.assertEqual(off_cases, all_cases)
        self.assertEqual(len(off_cases), 7)
        self.assertEqual(len(all_["checks"]["wave_manifest"]), 7)
        self.assertEqual(off.get("waves"), None)

    def test_single_variant_is_compiled_once(self, ):
        result = self._sim(wave="all", defines=["PUBIP_CNT_CYCLE"])
        self.assertEqual(result["status"], "pass", result)
        compiled = result["checks"]["compiled_variants"]
        self.assertEqual(sorted(item["variant"] for item in compiled),
                         ["PUBIP_CNT_CYCLE", "base"])
        self.assertEqual(len(result["checks"]["executed_cases"]), 8)

    def test_missing_one_and_duplicating_another_fails(self):
        result = self._sim(defines=["DROP_DUP"])
        self.assertEqual(result["status"], "fail", result)
        coverage = result["checks"]["case_coverage"]
        self.assertFalse(coverage["ok"])
        self.assertEqual(coverage["observed"], coverage["expected"])
        self.assertTrue(coverage["missing"])
        self.assertTrue(coverage["duplicate"])

    def test_legacy_wave_values_are_rejected_without_compat_branch(self):
        """P4a：--wave 只收敛为 off/all/on-fail，旧 fsdb/vcd 兼容分支已删除。"""
        result = self._sim(wave="fsdb")
        self.assertEqual(result["status"], "error", result)
        self.assertIn("未知 --wave fsdb", result["summary"])

    def test_seed_zero_is_rejected_before_running(self):
        result = self._sim(wave="all", seed="0")
        self.assertEqual(result["status"], "error", result)
        self.assertIn("正整数", result["summary"])

    def test_default_seed_is_fixed_and_recorded(self):
        result = self._sim(wave="all", seed="", seeds=[])
        self.assertEqual(result["status"], "pass", result)
        self.assertEqual(result["scope"]["seeds"], ["1"])
        self.assertEqual(result["scope"].get("seed_source"), "default")

    def test_compile_only_has_no_waves(self):
        result = self._sim(wave="all", compile_only=True)
        self.assertEqual(result["status"], "pass", result)
        self.assertNotIn("waves", result)
        self.assertNotIn("wave_manifest", result)


class WaveManifestTests(RepoTest):
    """P1c：路径校验与“旧文件不冒领”“移动工作区仍可定位”。"""

    def setUp(self):
        super().setUp()
        self.work = os.path.join(self.root, "pub_code", "work", "dut")
        os.makedirs(self.work, exist_ok=True)

    def _wave(self, name, size=8):
        path = os.path.join(self.work, name)
        with open(path, "wb") as fh:
            fh.write(b"W" * size)
        return "pub_code/work/dut/" + name

    def test_manifest_derives_relative_paths_from_reported_entries(self):
        rel = self._wave("a.fst")
        manifest, problems = _local_wave_manifest(
            self.root, "pubip", "", "dut",
            [{"module": "dut", "variant": "base", "case": "basic", "seed": "7",
             "attempt": "primary", "path": rel}], "fst")
        self.assertEqual(problems, [])
        self.assertEqual(manifest[0]["path"], rel)
        self.assertEqual(manifest[0]["size"], 8)
        self.assertEqual(manifest[0]["format"], "fst")
        self.assertIn("mtime_ns", manifest[0])

    def test_stale_files_are_not_listed(self):
        stale = self._wave("old.fst")
        fresh = self._wave("new.fst")
        manifest, _ = _local_wave_manifest(
            self.root, "pubip", "", "dut",
            [{"path": fresh, "case": "basic"}], "fst")
        self.assertEqual([entry["path"] for entry in manifest], [fresh])
        self.assertNotIn(stale, [entry["path"] for entry in manifest])

    def test_absolute_path_is_rejected(self):
        manifest, problems = _local_wave_manifest(
            self.root, "pubip", "", "dut",
            [{"path": "/tmp/evil.fst", "case": "basic"}], "fst")
        self.assertEqual(manifest, [])
        self.assertTrue(any("绝对路径" in item for item in problems))

    def test_symlink_escape_is_rejected(self):
        outside = os.path.join(tempfile.gettempdir(), "outside_wave.fst")
        with open(outside, "wb") as fh:
            fh.write(b"X")
        link = os.path.join(self.work, "escape.fst")
        if os.path.lexists(link):
            os.remove(link)
        os.symlink(outside, link)
        rel = "pub_code/work/dut/escape.fst"
        manifest, problems = _local_wave_manifest(
            self.root, "pubip", "", "dut", [{"path": rel, "case": "basic"}], "fst")
        self.assertEqual(manifest, [])
        self.assertTrue(any("越界" in item for item in problems))

    def test_empty_and_wrong_format_are_rejected(self):
        empty = self._wave("empty.fst", size=0)
        wrong = self._wave("wrong.vcd", size=8)
        manifest, problems = _local_wave_manifest(
            self.root, "pubip", "", "dut",
            [{"path": empty, "case": "a"}, {"path": wrong, "case": "b"}], "fst")
        self.assertEqual(manifest, [])
        self.assertTrue(any("空波形" in item for item in problems))
        self.assertTrue(any("格式不符" in item for item in problems))

    def test_moved_workspace_still_locates_relative_wave(self):
        rel = self._wave("move.fst")
        manifest, _ = _local_wave_manifest(
            self.root, "pubip", "", "dut", [{"path": rel, "case": "basic"}], "fst")
        self.assertEqual(manifest[0]["path"], rel)
        moved = os.path.join(self.root, "moved_ws")
        os.makedirs(moved, exist_ok=True)
        shutil.copytree(os.path.join(self.root, "pub_code"),
                        os.path.join(moved, "pub_code"))
        self.assertTrue(os.path.isfile(os.path.join(moved, manifest[0]["path"])))


class ReplayTests(RepoTest):
    """P1d：on-fail 重放结论与“首跑只计一次”。"""

    def setUp(self):
        super().setUp()
        self.name = "replaysys"
        init_sys(self.root, self.name)
        base = os.path.join(self.root, "toolchain", "profiles", "sched_echo")
        _write(os.path.join(base, "profile.yaml"), PROFILE)
        _write(os.path.join(base, "drivers", "sim.py"), DRIVER)
        self.active = os.path.join(self.root, "toolchain", "active")
        with open(self.active, encoding="utf-8") as fh:
            self._original_active = fh.read()
        self.addCleanup(_write, self.active, self._original_active)
        _write(self.active, "sched_echo\n")

    def _req(self, **overrides):
        req = {"scenario": "pubip", "sys": "", "module": "pubip_counter",
               "wave": "on-fail", "wave_format": "fst", "seed": "7", "seeds": [],
               "defines": [], "coverage": False, "compile_only": False,
               "dry_run": False, "wall": 60, "timeout_us": "", "tc": "",
               "no_sync": True}
        req.update(overrides)
        return req

    def test_replay_on_fail_only_marks_not_reproduced(self):
        result = run_sim(self._req(defines=["FAIL_BASIC"]))
        self.assertEqual(result["status"], "fail", result)
        primary = [e for e in result["checks"]["executed_cases"]]
        self.assertEqual(len(primary), 7, "首跑只计一次（不在重放里重复）")
        self.assertEqual(sum(1 for e in primary if e["result"] == "FAIL"), 1)
        replay = result["checks"]["replay_cases"]
        self.assertEqual(len(replay), 1)
        self.assertEqual(replay[0]["case"], "basic")
        self.assertEqual(replay[0]["primary_result"], "FAIL")
        self.assertEqual(replay[0]["replay_result"], "PASS")
        self.assertEqual(replay[0]["status"], "not_reproduced")
        self.assertIn("replay_log", result["checks"])
        self.assertEqual(result["checks"]["case_coverage"]["ok"], True)
        self.assertTrue(all(e["attempt"] == "replay"
                            for e in result["checks"]["wave_manifest"]))

    def test_on_fail_with_all_pass_does_not_replay(self):
        result = run_sim(self._req())
        self.assertEqual(result["status"], "pass", result)
        self.assertNotIn("replay_cases", result["checks"])
        self.assertNotIn("waves", result)

    def test_only_fail_cases_are_replayed_not_errors(self):
        result = run_sim(self._req(defines=["FAIL_BASIC", "ERROR_BASIC"]))
        primary = result["checks"]["executed_cases"]
        self.assertEqual([item["case"] for item in primary if item["result"] == "ERROR"],
                         ["cnt_end"], primary)
        replay = result["checks"]["replay_cases"]
        self.assertEqual([item["case"] for item in replay], ["basic"], replay)
        self.assertIn("replay_log", result["checks"])

    def test_wave_manifest_marks_replay_status(self):
        result = run_sim(self._req(defines=["FAIL_BASIC"]))
        manifest = result["checks"]["wave_manifest"]
        self.assertTrue(manifest, result["checks"])
        self.assertTrue(all(item.get("attempt") == "replay" for item in manifest),
                        manifest)
        self.assertEqual(manifest[0].get("replay_status"), "not_reproduced", manifest)
        rid = record_run(self.root, self.name, result)
        runs = load_state(self.root, self.name)["runs"]
        row = [item for item in runs if item.get("id") == rid][0]
        entry = dict(row["wave_manifest"][0])
        entry["run"] = row["id"]
        fp = __import__("framework.waves", fromlist=["fp_for"]).fp_for(
            {"entry": entry, "run": row["id"], "path": entry["path"],
             "full": "", "format": entry["format"]}, row, None)
        self.assertEqual(fp.get("replay_status"), "not_reproduced", fp)
        text, code = dbg.run_dbg(self.root, self.name, ["waves", "--json"])
        self.assertEqual(code, 0, text)
        rows = json.loads(text)["waves"]
        replay_rows = [item for item in rows if item.get("attempt") == "replay"]
        self.assertTrue(replay_rows, rows)
        self.assertEqual(replay_rows[0].get("replay_status"), "not_reproduced",
                         replay_rows)

    def test_replay_verdicts_classification(self):
        sig = {"identity": {"case": "a"}, "checkpoints": ["FAIL exp/got"],
               "digest": "d1"}
        other_sig = {"identity": {"case": "a"}, "checkpoints": ["多余有效输出"],
                     "digest": "d2"}
        primary = [{"variant": "base", "case": "a", "seed": "7", "result": "FAIL",
                    "fail": 2, "failure_signature": sig}]
        self.assertEqual(_replay_verdicts(primary, [])[0]["status"], "replay_error")
        passed = [{"variant": "base", "case": "a", "seed": "7",
                   "attempt": "replay", "result": "PASS", "fail": 0,
                   "failure_signature": None}]
        self.assertEqual(_replay_verdicts(primary, passed)[0]["status"],
                         "not_reproduced")
        same = [{"variant": "base", "case": "a", "seed": "7",
                 "attempt": "replay", "result": "FAIL", "fail": 5,
                 "failure_signature": sig}]
        self.assertEqual(_replay_verdicts(primary, same)[0]["status"], "reproduced")
        other = [{"variant": "base", "case": "a", "seed": "7",
                  "attempt": "replay", "result": "FAIL", "fail": 2,
                  "failure_signature": other_sig}]
        self.assertEqual(_replay_verdicts(primary, other)[0]["status"], "inconclusive")
        missing = [{"variant": "base", "case": "a", "seed": "7",
                    "attempt": "replay", "result": "FAIL", "fail": 2,
                    "failure_signature": None}]
        self.assertEqual(_replay_verdicts(primary, missing)[0]["status"], "inconclusive")

    def test_record_run_round_trips_waves_and_manifest(self):
        result = run_sim(self._req(defines=["FAIL_BASIC"]))
        rid = record_run(self.root, self.name, result)
        row = load_state(self.root, self.name)["runs"][-1]
        self.assertEqual(row["id"], rid)
        self.assertIn("wave_manifest", row)
        self.assertEqual(row["waves"], [item["path"] for item in row["wave_manifest"]])
        self.assertTrue(row["replay"])
        for item in row["wave_manifest"]:
            self.assertFalse(os.path.isabs(item["path"]))


if __name__ == "__main__":
    unittest.main()
