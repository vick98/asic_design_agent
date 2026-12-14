# 作者：vick 邮箱：ykun@yk9811.com

"""oss_verilator 驱动的逐例判据：超时/非零退出/缺 RESULT 行都不得 PASS（§6.2）。

R1c：判据必须来自子进程日志里真实的 TB 起止标记与 RESULT，不能拿调度器
自己打印的 CASE_BEGIN/CASE_END 当证据。反例全部不得 PASS、不得 full_regression=1。
"""

import importlib.util
import os
import subprocess
import tempfile
import unittest

from framework.profile_run import _case_coverage_expectation, judge

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DRIVER_PATH = os.path.join(REPO, "toolchain", "profiles", "oss_verilator",
                           "drivers", "sim.py")


def _driver():
    spec = importlib.util.spec_from_file_location("oss_verilator_driver_ut", DRIVER_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class CaseVerdictTests(unittest.TestCase):
    """用假可执行文件构造 rc=0 无 RESULT / 超时 / 非零退出，钉住逐例标签。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.driver = _driver()
        self.profile = {"local_root": self.root, "id": "oss_verilator"}

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, body, wall=5):
        work = self.driver.workdir(self.profile, "pubip", "", "pubip_counter")
        obj = os.path.join(work, "obj_base")
        os.makedirs(obj, exist_ok=True)
        binary = os.path.join(obj, "sim_base")
        with open(binary, "w", encoding="utf-8") as fh:
            fh.write("#!/bin/sh\n" + body + "\n")
        os.chmod(binary, 0o755)
        lines = self.driver._run_lines(
            self.profile, "pubip", "", "pubip_counter", "base", "basic", "7",
            "primary", 0, "fst", wall, "")
        proc = subprocess.run(["bash", "-c", "\n".join(lines)], cwd=self.root,
                              capture_output=True, text=True, errors="replace",
                              timeout=60)
        checks = self.driver.parse("sim", (proc.stdout or "") + (proc.stderr or ""), "")
        return checks, proc

    def _run_log(self, log_text, exit_code=0, wall=5):
        """假仿真器把给定内容写进逐例日志（stdout 被驱动重定向到 log）。"""
        work = self.driver.workdir(self.profile, "pubip", "", "pubip_counter")
        os.makedirs(work, exist_ok=True)
        with open(os.path.join(work, "tb_log.txt"), "w", encoding="utf-8") as fh:
            fh.write(log_text)
        body = "cat tb_log.txt"
        if exit_code:
            body += "; exit %d" % exit_code
        return self._run(body, wall=wall)

    def test_missing_result_with_zero_exit_is_error_not_pass(self):
        checks, proc = self._run("exit 0")
        self.assertEqual(checks["executed_cases"], [])
        self.assertEqual(checks["result_pass"], 0)
        output = (proc.stdout or "") + (proc.stderr or "")
        self.assertIn("CASE_RUN", output)
        self.assertIn("log=", output)
        self.assertNotIn("result=PASS pass=0 fail=0", output)
        self.assertEqual(checks["sim_crash"], 1)
        self.assertEqual(judge("sim", checks, self.profile), "error")

    def test_timeout_marks_error_with_run_level_wall_timeout(self):
        checks, _proc = self._run("sleep 5; exit 0", wall=1)
        self.assertEqual(checks["executed_cases"], [])
        self.assertEqual(checks["result_pass"], 0)
        self.assertEqual(checks.get("wall_timeout"), 1)
        self.assertEqual(judge("sim", checks, self.profile), "error")

    def test_nonzero_exit_is_error(self):
        checks, _proc = self._run("echo \"RESULT       : PASS\"; exit 3")
        self.assertEqual(checks["executed_cases"], [])
        self.assertEqual(checks["result_pass"], 0)
        self.assertEqual(checks["sim_crash"], 1)
        self.assertEqual(judge("sim", checks, self.profile), "error")

    def test_result_pass_still_passes(self):
        checks, _proc = self._run(
            "echo 'INFO: 0 - [CASE_START] TC1: basic'; "
            "echo 'INFO: 0 - [CASE_END]   TC1: basic pass=1 fail=0'; "
            "echo '       RESULT       : PASS'")
        self.assertEqual(checks["executed_cases"][0]["result"], "PASS")
        self.assertEqual(checks["result_pass"], 1)
        self.assertEqual(judge("sim", checks, self.profile), "pass")

    def test_result_fail_still_fails(self):
        checks, _proc = self._run(
            "echo 'INFO: 0 - [CASE_START] TC1: basic'; "
            "echo 'INFO: 0 - [CASE_END]   TC1: basic pass=0 fail=1'; "
            "echo '       RESULT       : FAIL'")
        self.assertEqual(checks["executed_cases"][0]["result"], "FAIL")
        self.assertEqual(judge("sim", checks, self.profile), "fail")

    def test_error_case_does_not_count_as_full_regression(self):
        checks, _proc = self._run("exit 0")
        req = {"expected_cases": [{"module": "pubip_counter", "variant": "base",
                                   "case": "basic", "seed": "7"}]}
        out = _case_coverage_expectation(req, checks)
        self.assertEqual(out.get("full_regression"), 0, out)


class CaseMarkerEvidenceTests(CaseVerdictTests):
    """R1c：TB 起止标记与 RESULT 必须成对、有序、身份对得上，进程正常退出。"""

    def _summary(self, log_text, exit_code=0, wall=5):
        return self._run_log(log_text, exit_code=exit_code, wall=wall)

    def _assert_not_pass(self, checks):
        self.assertEqual(checks["result_pass"], 0, checks)
        self.assertEqual(checks["sim_crash"], 1, checks)
        self.assertEqual(checks["executed_cases"], [], checks)
        self.assertEqual(judge("sim", checks, self.profile), "error", checks)

    def test_only_end_without_begin_is_error(self):
        checks, _proc = self._summary(
            "INFO: 0 - [CASE_END]   TC1: basic pass=1 fail=0\n"
            "       RESULT       : PASS\n")
        self._assert_not_pass(checks)

    def test_marker_of_another_case_is_error(self):
        checks, _proc = self._summary(
            "INFO: 0 - [CASE_START] TC8: cnt_end\n"
            "INFO: 0 - [CASE_END]   TC8: cnt_end pass=1 fail=0\n"
            "       RESULT       : PASS\n")
        self._assert_not_pass(checks)

    def test_reversed_markers_are_error(self):
        checks, _proc = self._summary(
            "INFO: 0 - [CASE_END]   TC1: basic pass=1 fail=0\n"
            "INFO: 0 - [CASE_START] TC1: basic\n"
            "       RESULT       : PASS\n")
        self._assert_not_pass(checks)

    def test_duplicate_markers_are_error(self):
        checks, _proc = self._summary(
            "INFO: 0 - [CASE_START] TC1: basic\n"
            "INFO: 0 - [CASE_START] TC1: basic\n"
            "INFO: 0 - [CASE_END]   TC1: basic pass=1 fail=0\n"
            "INFO: 0 - [CASE_END]   TC1: basic pass=1 fail=0\n"
            "       RESULT       : PASS\n")
        self._assert_not_pass(checks)

    def test_duplicate_result_is_error(self):
        checks, _proc = self._summary(
            "INFO: 0 - [CASE_START] TC1: basic\n"
            "INFO: 0 - [CASE_END]   TC1: basic pass=1 fail=0\n"
            "       RESULT       : PASS\n"
            "       RESULT       : PASS\n")
        self._assert_not_pass(checks)

    def test_nonzero_exit_after_valid_markers_is_error(self):
        checks, _proc = self._summary(
            "INFO: 0 - [CASE_START] TC1: basic\n"
            "INFO: 0 - [CASE_END]   TC1: basic pass=1 fail=0\n"
            "       RESULT       : PASS\n", exit_code=3)
        self._assert_not_pass(checks)

    def test_valid_markers_pass(self):
        checks, _proc = self._summary(
            "INFO: 0 - [CASE_START] TC1: basic\n"
            "INFO: 0 - [CASE_END]   TC1: basic pass=1 fail=0\n"
            "       RESULT       : PASS\n")
        self.assertEqual(checks["result_pass"], 1, checks)
        self.assertEqual(checks["executed_cases"][0]["result"], "PASS", checks)
        self.assertEqual(judge("sim", checks, self.profile), "pass", checks)
        req = {"expected_cases": [{"module": "pubip_counter", "variant": "base",
                                   "case": "basic", "seed": "7"}]}
        self.assertEqual(_case_coverage_expectation(req, checks)["full_regression"], 1)

    def test_valid_markers_with_fail_result_fail(self):
        checks, _proc = self._summary(
            "INFO: 0 - [CASE_START] TC1: basic\n"
            "INFO: 0 - [CASE_END]   TC1: basic pass=0 fail=1\n"
            "       RESULT       : FAIL\n")
        self.assertEqual(checks["result_fail"], 1, checks)
        self.assertEqual(checks["executed_cases"][0]["result"], "FAIL", checks)
        self.assertEqual(judge("sim", checks, self.profile), "fail", checks)

    def test_invalid_case_does_not_count_towards_case_coverage(self):
        checks, _proc = self._summary(
            "INFO: 0 - [CASE_END]   TC1: basic pass=1 fail=0\n"
            "       RESULT       : PASS\n")
        req = {"expected_cases": [{"module": "pubip_counter", "variant": "base",
                                   "case": "basic", "seed": "7"}]}
        out = _case_coverage_expectation(req, checks)
        self.assertEqual(out["observed_cases"], 0, out)
        self.assertFalse(out["case_coverage"]["ok"], out)
        self.assertEqual(out["full_regression"], 0, out)


class FailureSignatureTests(CaseMarkerEvidenceTests):
    """R2b：失败签名 = 用例身份 + 稳定检查点，时间/计数不参与等价。"""

    def _fail_log(self, stamp="1000", checkpoints=("scb: FAIL exp=0/1/1 got=0/2/2",)):
        lines = ["INFO: 0 - [CASE_START] TC1: basic"]
        for point in checkpoints:
            lines.append("ERROR: %s - %s" % (stamp, point))
        lines += ["INFO: 0 - [CASE_END]   TC1: basic pass=0 fail=1",
                  "       RESULT       : FAIL"]
        return chr(10).join(lines) + chr(10)

    def test_signature_ignores_timestamp(self):
        first, _proc = self._run_log(self._fail_log("1000"))
        second, _proc = self._run_log(self._fail_log("9000"))
        sig1 = first["executed_cases"][0].get("failure_signature")
        sig2 = second["executed_cases"][0].get("failure_signature")
        self.assertTrue(sig1 and sig2, (sig1, sig2))
        self.assertEqual(sig1["digest"], sig2["digest"], (sig1, sig2))
        self.assertEqual(sig1["checkpoints"], sig2["checkpoints"])
        self.assertEqual(sig1["identity"]["case"], "basic")

    def test_signature_is_none_without_a_stable_checkpoint(self):
        log = ("INFO: 0 - [CASE_START] TC1: basic" + chr(10)
               + "INFO: 0 - [CASE_END]   TC1: basic pass=0 fail=1" + chr(10)
               + "       RESULT       : FAIL" + chr(10))
        checks, _proc = self._run_log(log)
        entry = checks["executed_cases"][0]
        self.assertEqual(entry["result"], "FAIL")
        self.assertIsNone(entry.get("failure_signature"), entry)


class FilelistResolutionTests(unittest.TestCase):
    """R1b：tb-gen 的清单是相对 <sys>/work 的路径，编译须按清单文件为基准解析。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        self.driver = _driver()
        self.profile = {"local_root": self.root, "id": "oss_verilator"}

    def test_compile_line_resolves_filelist_relative_to_work_dir(self):
        _write(os.path.join(self.root, "sys", "testbench", "sys_tb.f"),
               "../../tb_common/tb_pkg.sv\n")
        script = self.driver.remote_script(
            self.profile, "sys", "sys", "sys_top", wave="off",
            compile_only=True, selected=[("sys_top", "base", "basic", "7")],
            cases=[{"variant": "base", "defines": []}])
        work = self.driver.workdir(self.profile, "sys", "sys", "sys_top")
        self.assertIn("-F %s/tb_local.f" % work, script)
        self.assertNotIn("-f %s/tb_local.f" % work, script)

    def test_relative_filelist_is_rebased_to_run_dir(self):
        """R2a 后清单副本在 run_<id>/；tb-gen 的相对路径要加一层 ../ 才能解析。"""
        sys_root = os.path.join(self.root, "sys")
        source = os.path.join(sys_root, "testbench", "sys_tb.f")
        _write(source, "\n".join([
            "# sys 系统级清单",
            "+incdir+../../tb_common",
            "+incdir+../testbench/sys_top",
            "../../tb_common/tb_pkg.sv",
            "../testbench/sys_top/sys_top_sim_top.sv",
        ]) + "\n")
        work = os.path.join(sys_root, "work", "run_aaa")
        os.makedirs(work, exist_ok=True)
        command = self.driver._rewrite_filelist(source, self.root, work, "sys")
        proc = subprocess.run(["bash", "-c", command], cwd=self.root,
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(os.path.join(work, "tb_local.f"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("+incdir+../../../tb_common", text)
        self.assertIn("+incdir+../../testbench/sys_top", text)
        self.assertIn("../../../tb_common/tb_pkg.sv", text)
        self.assertIn("../../testbench/sys_top/sys_top_sim_top.sv", text)
        self.assertIn("# sys 系统级清单", text)

    def test_baked_sys_prefix_is_root_not_root_sys(self):
        path = os.path.join(self.root, "sys", "testbench", "sys_top", "sys_tb.f")
        _write(path, "\n".join([
            "+incdir+%s/sys/testbench/sys_top" % self.root,
            "%s/tb_common/tb_pkg.sv" % self.root,
            "%s/sys/testbench/sys_top/sys_top_sim_top.sv" % self.root,
        ]) + "\n")
        self.assertEqual(self.driver._baked_prefixes(path, "sys"), [self.root])


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


if __name__ == "__main__":
    unittest.main()
