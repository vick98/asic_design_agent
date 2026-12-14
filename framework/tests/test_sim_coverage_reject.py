# 作者：vick 邮箱：ykun@yk9811.com

"""R1d：OSS 覆盖率不能静默接受——入口显式拒绝，不生成可被误用的覆盖率证据。

反例（审核给出）：驱动接收 --coverage 后忽略，仍照常编译/运行并给出可用结论。
本文件钉住：拒绝发生在 OSS 仿真入口、诊断可读、无覆盖率标志或通过证据，
正常 run sim 不受影响，闸门阈值不变。
"""

import importlib.util
import os
import tempfile
import unittest

from framework.profile_run import judge, run_sim
from framework.tests.util import RepoTest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DRIVER_PATH = os.path.join(REPO, "toolchain", "profiles", "oss_verilator",
                           "drivers", "sim.py")


def _driver():
    spec = importlib.util.spec_from_file_location("oss_verilator_driver_r1d", DRIVER_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


class DriverCoverageGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_coverage_script_refuses_instead_of_running(self):
        profile = {"local_root": self.tmp.name, "id": "oss_verilator"}
        work = _driver().workdir(profile, "pubip", "", "pubip_counter")
        os.makedirs(work, exist_ok=True)
        # 构造一个“本来能编译”的最小清单，确认 --coverage 时根本不下发编译。
        pub = os.path.join(profile["local_root"], "pub_code")
        os.makedirs(os.path.join(pub, "testbench", "pubip_counter"), exist_ok=True)
        _write(os.path.join(pub, "testbench", "pubip_counter", "pubip_counter_tb.f"),
               "../tb_common/tb_pkg.sv\n")
        script = _driver().remote_script(profile, "pubip", "", "pubip_counter",
                                         wave="off", coverage=True, compile_only=False)
        self.assertIn("COVERAGE_UNSUPPORTED", script)
        self.assertIn("exit 2", script)
        self.assertNotIn("verilator", script)
        checks = _driver().parse("sim", script, "")
        self.assertEqual(checks.get("coverage_unsupported"), 1, checks)
        self.assertEqual(checks["result_pass"], 0, checks)
        self.assertEqual(judge("sim", checks, {"id": "oss_verilator"}), "error")


class RunSimCoverageGuardTests(RepoTest):
    def setUp(self):
        super().setUp()
        self.active = os.path.join(self.root, "toolchain", "active")
        with open(self.active, encoding="utf-8") as fh:
            self._original_active = fh.read()
        self.addCleanup(_write, self.active, self._original_active)
        _write(self.active, "oss_verilator\n")

    def _sim(self, **overrides):
        req = {"scenario": "pubip", "sys": "", "module": "pubip_counter",
               "wave": "off", "wave_format": "fst", "seed": "7", "seeds": [],
               "defines": [], "coverage": False, "compile_only": False,
               "dry_run": True, "wall": 60, "timeout_us": "", "tc": "",
               "no_sync": True, "no_record": True}
        req.update(overrides)
        return run_sim(req)

    def test_coverage_is_rejected_at_the_entry(self):
        result = self._sim(coverage=True)
        self.assertEqual(result["status"], "error", result)
        self.assertIn("--coverage", result["summary"])
        self.assertIn("暂不支持", result["summary"])
        # 不生成可被误用的覆盖率标志或通过证据：没有脚本、没有覆盖率字段。
        self.assertNotIn("+define+", result["summary"])
        self.assertEqual(result["artifacts"], [], result)
        self.assertFalse(any("coverage" in key for key in result["checks"]),
                         result["checks"])

    def test_coverage_rejection_also_applies_to_compile_only(self):
        result = self._sim(coverage=True, compile_only=True)
        self.assertEqual(result["status"], "error", result)
        self.assertIn("暂不支持", result["summary"])

    def test_normal_run_sim_is_unaffected(self):
        result = self._sim()
        self.assertEqual(result["status"], "dry_run", result)
        self.assertIn("verilator --binary", result["summary"])


if __name__ == "__main__":
    unittest.main()
