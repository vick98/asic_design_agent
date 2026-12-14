# 作者：vick 邮箱：ykun@yk9811.com

"""R1b：默认系统级入口从 <sys>_tb.f 解析实际平台 DUT，不猜仿真顶层。

反例（审核给出）：<sys>_tb.f 引用的平台叫 <sys>_top，但默认入口按 <sys> 拼顶层
<sys>_sim_top，找不到目标、身份与用例清单也对不上。正例：不传 --module 时
顶层应为 <sys>_top_sim_top，执行身份与波形都用工号 <sys>_top 的实际用例。
"""

import os
import unittest

from framework.profile_run import run_sim
from framework.state import sys_dir
from framework.tests.util import RepoTest


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def _platform(sys_root, dut, cases):
    """生成平台最少的可枚举要件：<dut>_tc_all.sv + 逐用例文件（只读枚举）。"""
    base = os.path.join(sys_root, "testbench", dut)
    tc_dir = os.path.join(base, "tc")
    rows = []
    for index, case in enumerate(cases, 1):
        _write(os.path.join(tc_dir, "%s_tc_%s.sv" % (dut, case)),
               "class %s_tc_%s;\nendclass\n" % (dut, case))
        rows.append('    %s_tc_%s tc%d = new("tc%d");' % (dut, case, index, index))
        rows.append("    tc%d.body();" % index)
    _write(os.path.join(tc_dir, "%s_tc_all.sv" % dut),
           "class %s_tc_all;\n  task body();\n%s\n  endtask\nendclass\n"
           % (dut, "\n".join(rows)))
    return base


def _sys_filelist(sys_root, sys_name, platform_duts):
    lines = ["+incdir+../tb_common"]
    for dut in platform_duts:
        lines.append("../testbench/%s/%s_tc_all.sv" % (dut, dut))
        lines.append("../testbench/%s/%s_sim_top.sv" % (dut, dut))
    _write(os.path.join(sys_root, "testbench", "%s_tb.f" % sys_name),
           "\n".join(lines) + "\n")


REQ = {"scenario": "sys", "module": "", "wave": "off", "wave_format": "fst",
       "seed": "7", "seeds": [], "defines": [], "coverage": False,
       "compile_only": False, "dry_run": True, "wall": 60, "timeout_us": "",
       "tc": "", "no_sync": True, "no_record": True}


class SysEntryTests(RepoTest):
    def setUp(self):
        super().setUp()
        self.active = os.path.join(self.root, "toolchain", "active")
        with open(self.active, encoding="utf-8") as fh:
            self._original_active = fh.read()
        self.addCleanup(_write, self.active, self._original_active)
        _write(self.active, "oss_verilator\n")

    def _sim(self, sys_name, **overrides):
        req = dict(REQ, sys=sys_name)
        req.update(overrides)
        return run_sim(req)

    def test_top_platform_resolves_to_its_dut(self):
        name = "systop"
        root = sys_dir(self.root, name)
        _platform(root, name + "_top", ["basic", "cnt_end"])
        _sys_filelist(root, name, [name + "_top"])
        result = self._sim(name)
        self.assertEqual(result["status"], "dry_run", result)
        summary = result["summary"]
        # 顶层来自 <sys>_tb.f 实际引用的平台，不是把 --sys 名直接拼成顶层。
        self.assertIn("--top-module %s_top_sim_top" % name, summary)
        self.assertIn("testbench/%s_tb.f" % name, summary)
        # 执行身份与波形清单也用工号平台的实际用例。
        self.assertIn("module=%s_top" % name, summary)
        self.assertEqual(summary.count("+TC=tc_"), 2, summary)
        self.assertIn("+TC=tc_basic", summary)
        self.assertIn("+TC=tc_cnt_end", summary)

    def test_sys_named_platform_keeps_working(self):
        name = "systop2"
        root = sys_dir(self.root, name)
        _platform(root, name, ["basic"])
        _sys_filelist(root, name, [name])
        result = self._sim(name)
        self.assertEqual(result["status"], "dry_run", result)
        self.assertIn("--top-module %s_sim_top" % name, result["summary"])
        self.assertEqual(result["summary"].count("+TC=tc_"), 1)

    def test_missing_sys_filelist_is_an_explicit_error(self):
        name = "sysmissing"
        os.makedirs(sys_dir(self.root, name), exist_ok=True)
        result = self._sim(name)
        self.assertEqual(result["status"], "error", result)
        self.assertIn("%s_tb.f" % name, result["summary"])

    def test_ambiguous_platform_reference_is_an_explicit_error(self):
        name = "sysambiguous"
        root = sys_dir(self.root, name)
        _platform(root, name + "_top", ["basic"])
        _platform(root, "mod_a", ["basic"])
        _sys_filelist(root, name, [name + "_top", "mod_a"])
        result = self._sim(name)
        self.assertEqual(result["status"], "error", result)
        self.assertIn("无法唯一", result["summary"])

    def test_referenced_platform_not_found_is_an_explicit_error(self):
        name = "sysghost"
        root = sys_dir(self.root, name)
        os.makedirs(os.path.join(root, "testbench"), exist_ok=True)
        _sys_filelist(root, name, ["ghost_plat"])
        result = self._sim(name)
        self.assertEqual(result["status"], "error", result)
        self.assertIn("ghost_plat", result["summary"])


if __name__ == "__main__":
    unittest.main()
