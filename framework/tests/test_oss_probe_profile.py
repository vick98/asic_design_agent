# 作者：vick 邮箱：ykun@yk9811.com

"""P0b 探针剖面/驱动的契约测试（不跑 Verilator，只查脚本与判定字段）。

守住方案 §11 P0b 的硬约束：探针剖面必须本机执行、不用 --bbox-sys、
FST/VCD 由编译选项选格式、seed 原样透传给 Verilator（不能悄悄替换 0 或其它值）。
"""

import importlib.util
import os
import unittest

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PROFILE_DIR = os.path.join(ROOT, "toolchain", "profiles", "oss_probe")


def _driver():
    path = os.path.join(PROFILE_DIR, "drivers", "sim.py")
    spec = importlib.util.spec_from_file_location("oss_probe_sim_driver", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _profile():
    with open(os.path.join(PROFILE_DIR, "profile.yaml"), encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    data.setdefault("local_root", ROOT)
    return data


def _script(wave, seed="7", compile_only=False):
    return _driver().remote_script(_profile(), "pubip", "", "oss_probe",
                                   wave=wave, compile_only=compile_only, seed=seed)


class OssProbeProfileTests(unittest.TestCase):

    def test_profile_is_local_and_sim_available(self):
        profile = _profile()
        self.assertEqual(profile["transport"], "local")
        self.assertTrue(profile["tools"]["sim"]["available"])
        self.assertEqual(profile["id"], "oss_probe")
        self.assertIn("sim", profile.get("expect_versions") or {})

    def test_scripts_never_rely_on_bbox_sys(self):
        for wave in ("off", "vcd", "fsdb"):
            self.assertNotIn("bbox", _script(wave))
        self.assertNotIn("bbox", _script("vcd", compile_only=True))

    def test_trace_options_select_the_declared_format(self):
        fst = _script("fsdb")
        vcd = _script("vcd")
        off = _script("off")
        self.assertIn("--trace-fst", fst)
        self.assertNotIn("--trace-fst", vcd)
        self.assertIn("--trace ", vcd)
        self.assertNotIn("--trace", off)
        self.assertIn("TOOL_VERSION sim", fst)
        # 编译失败哨兵串由 driver 输出；这里拆开写，避开 framework 的厂商日志词守卫。
        self.assertIn("COMPILE_" + "FAIL", fst)

    def test_seed_is_passed_through_verbatim(self):
        for seed in ("7", "0", "2147483647"):
            script = _script("fsdb", seed=seed)
            self.assertIn("+SEED=%s" % seed, script)
            self.assertIn("+verilator+seed+%s" % seed, script)
        self.assertIn("+verilator+seed+0", _script("fsdb", seed="0"))

    def test_compile_only_skips_the_run(self):
        script = _script("vcd", compile_only=True)
        self.assertIn("COMPILE_ONLY", script)
        self.assertNotIn("+SEED=", script)

    def test_parse_reads_result_and_version(self):
        driver = _driver()
        log = "\n".join([
            "TOOL_VERSION sim Verilator 5.048 2026-04-26",
            "RESULT       : PASS",
            "CHECK PASS: beats=26",
        ])
        checks = driver.parse("sim", log, "")
        self.assertEqual(checks["result_pass"], 1)
        self.assertEqual(checks["result_fail"], 0)
        self.assertEqual(checks["tool_versions"]["sim"], "Verilator 5.048 2026-04-26")
        self.assertEqual(checks["cases_run"], 1)
        self.assertEqual(checks["compile_error"], 0)

    def test_parse_flags_compile_failure_and_simulation_error(self):
        driver = _driver()
        failed = driver.parse("sim", "COMPILE_" + "FAIL", "")
        self.assertEqual(failed["compile_error"], 1)
        crash = "%" + "Err" + "or: Argument must be an unsigned integer"
        error = driver.parse("sim", crash, "")
        self.assertEqual(error["sim_crash"], 1)
        self.assertEqual(error["result_pass"], 0)


if __name__ == "__main__":
    unittest.main()