# 作者：vick 邮箱：ykun@yk9811.com

"""R1a：带赋值的 --define 必须按宏名匹配变体、按原始赋值传给编译器。

反例（审核给出）：不带赋值时能调度 tc_cycle，带赋值 PUBIP_CNT_CYCLE=1 时静默漏跑，
编译行只剩宏名、配置值丢失。本文件钉住三处同一份有效配置：预期清单、编译参数、记录。
"""

import importlib.util
import os
import subprocess
import sys
import unittest

from framework.gates import tc
from framework.profile_run import _validated_defines
from framework.tests.util import RepoTest, checkout_root

REPO = checkout_root()
DRIVER_PATH = os.path.join(REPO, "toolchain", "profiles", "oss_verilator",
                           "drivers", "sim.py")


def _driver():
    spec = importlib.util.spec_from_file_location("oss_verilator_driver_r1a", DRIVER_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


class AssignDefineCompileTests(RepoTest):
    """驱动直调：带赋值的变体宏不许被丢弃，也不许在 base 编译里出现。"""

    def setUp(self):
        super().setUp()
        self.pub = os.path.join(self.root, "pub_code")
        _write(os.path.join(self.pub, "testbench", "pubip_counter",
                            "pubip_counter_tb.f"),
               "../tb_common/tb_pkg.sv\n")
        self.manifest = tc.case_manifest(self.pub, "pubip_counter")
        self.profile = {"local_root": self.root, "id": "oss_verilator"}

    def _script(self, defines):
        selected = tc.expected_cases(self.manifest, defines=defines, seeds=["7"])
        return (
            _driver().remote_script(
                self.profile, "pubip", "", "pubip_counter", wave="off",
                defines=defines, cases=self.manifest["cases"], selected=selected,
                wave_format="fst"),
            selected,
        )

    def test_assign_value_is_kept_in_variant_compile(self):
        script, selected = self._script(["PUBIP_CNT_CYCLE=1"])
        self.assertEqual(len(selected), 8, selected)
        compile_lines = [line for line in script.splitlines()
                         if line.startswith("verilator ")]
        variant = [line for line in compile_lines if "obj_PUBIP_CNT_CYCLE" in line]
        self.assertEqual(len(variant), 1, compile_lines)
        self.assertIn("+define+PUBIP_CNT_CYCLE=1", variant[0])
        base = [line for line in compile_lines if "obj_base" in line]
        self.assertEqual(len(base), 1, compile_lines)
        self.assertNotIn("PUBIP_CNT_CYCLE", base[0],
                         "base 变体不应带上条件宏")

    def test_variant_compile_record_uses_the_same_effective_config(self):
        script, _selected = self._script(["PUBIP_CNT_CYCLE=1"])
        self.assertIn(
            "VARIANT_COMPILE variant=PUBIP_CNT_CYCLE defines=PUBIP_CNT_CYCLE=1",
            script)
        self.assertNotIn(
            "VARIANT_COMPILE variant=PUBIP_CNT_CYCLE defines=PUBIP_CNT_CYCLE\n",
            script)


class ValidatedDefineTests(unittest.TestCase):
    """同名重复输入：同值去重；异值明确报错，避免同一条编译命令带冲突宏。"""

    def test_identical_repeats_collapse_to_one(self):
        self.assertEqual(_validated_defines({"defines": ["A=1", "A=1", "B"]}),
                         ["A=1", "B"])

    def test_conflicting_same_name_is_rejected(self):
        with self.assertRaises(ValueError):
            _validated_defines({"defines": ["A=1", "A=2"]})


class DryRunCounterexampleTests(RepoTest):
    """审核原令：带赋值宏的 dry-run 必须真的调度 tc_cycle，且编译带配置值。"""

    def setUp(self):
        super().setUp()
        self.active = os.path.join(self.root, "toolchain", "active")
        with open(self.active, encoding="utf-8") as fh:
            self._original_active = fh.read()
        self.addCleanup(_write, self.active, self._original_active)
        _write(self.active, "oss_verilator\n")

    def test_assigned_define_dry_run_schedules_variant_once(self):
        env = os.environ.copy()
        env["ADF_ROOT"] = self.root
        proc = subprocess.run(
            [sys.executable, os.path.join(checkout_root(), "script", "framework.py"),
             "run", "sim", "--scenario", "pubip", "--module", "pubip_counter",
             "--define", "PUBIP_CNT_CYCLE=1", "--dry-run"],
            cwd=self.root, env=env, capture_output=True, text=True,
            stdin=subprocess.DEVNULL)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        output = proc.stdout
        self.assertEqual(output.count("+TC=tc_cycle"), 1,
                         "tc_cycle 应恰好调度一次")
        self.assertEqual(output.count("+TC=tc_"), 8,
                         "7 个 base 用例 + 1 个变体用例")
        self.assertIn("+define+PUBIP_CNT_CYCLE=1", output)
        self.assertIn(
            "VARIANT_COMPILE variant=PUBIP_CNT_CYCLE defines=PUBIP_CNT_CYCLE=1",
            output)


if __name__ == "__main__":
    unittest.main()
