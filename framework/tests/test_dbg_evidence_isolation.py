# 作者：vick 邮箱：ykun@yk9811.com

"""R2c：dbg 每次查询的证据落盘必须唯一，前次内容与关联 fp 不被覆盖。

覆盖 extract / diff / wave / fsm / windows 的固定路径；模拟导出失败时
不得返回半成品路径或成功结论。
"""

import json
import os
import shutil
import sys
import unittest
from unittest import mock

# 与其它 dbg 本地测试同一引导：先把仓库内 eda_mcp 源码放到 sys.path 最前，
# 避免测试副本/work/deps 里的旧包在收集阶段被缓存，连带影响后续用例。
_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_SRC = os.path.join(_REPO, "toolchain", "eda-mcp", "src")
if os.path.isdir(_SRC):
    # 已在 sys.path 里但不在最前时也要移到最前：work/deps 的旧包不能让位。
    sys.path[:] = [item for item in sys.path
                   if os.path.abspath(item or ".") != os.path.abspath(_SRC)]
    sys.path.insert(0, _SRC)
# 若更早的收集阶段已经把 work/deps 的旧包放进 sys.modules，这里清掉再按源码重载，
# 保证本文件（以及后续用例）用的是仓库内实现。
for _name in [name for name in list(sys.modules)
              if name == "eda_mcp" or name.startswith("eda_mcp.")]:
    sys.modules.pop(_name, None)

from framework import dbg, dbg_local
from framework.engine import record_run
from framework.state import init_sys
from framework.tests.util import RepoTest, checkout_root

REAL_REPO = checkout_root()
DEPS = os.path.join(REAL_REPO, "work", "deps")
if os.path.isdir(DEPS) and DEPS not in sys.path:
    sys.path.insert(0, DEPS)
WAVES = os.path.join(REAL_REPO, "framework", "fixtures", "waves")

FLOW_DOC = """# demodx 处理流程

## 4. 节点表

| 节点 | 说明 | 来源 | 备注 |
|---|---|---|---|
| data | 数据 | TB | — |
| valid | 有效 | TB | — |
"""


class EvidenceIsolationTests(RepoTest):
    def setUp(self):
        super().setUp()
        self.name = "demoev" + self._testMethodName.replace("test_", "")
        init_sys(self.root, self.name)
        os.makedirs(os.path.join(self.root, self.name, "flow_doc"), exist_ok=True)
        with open(os.path.join(self.root, self.name, "flow_doc",
                              "%s_flow.md" % self.name), "w", encoding="utf-8") as fh:
            fh.write(FLOW_DOC)
        active = os.path.join(self.root, "toolchain", "active")
        with open(active, encoding="utf-8") as fh:
            self._active_original = fh.read()
        with open(active, "w", encoding="utf-8") as fh:
            fh.write("oss_verilator")
        self.addCleanup(self._restore_active)
        self.r1 = self._record_wave("a.fst", "R001", case=1)
        self.r2 = self._record_wave("b.fst", "R002", case=1)

    def _restore_active(self):
        with open(os.path.join(self.root, "toolchain", "active"), "w",
                  encoding="utf-8") as fh:
            fh.write(self._active_original)

    def _record_wave(self, filename, name, case):
        rel = os.path.join(self.name, "work", "waves", filename)
        full = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        shutil.copyfile(os.path.join(WAVES, "probe_2state.fst"), full)
        stat = os.stat(full)
        return record_run(self.root, self.name, {
            "capability": "sim", "status": "pass", "summary": "sim pass",
            "profile_id": "oss_verilator",
            "scope": {"scenario": "sys", "module": "", "wave": "all",
                      "wave_format": "fst", "seeds": ["7"], "defines": []},
            "waves": [rel.replace(os.sep, "/")],
            "wave_manifest": [{
                "path": rel.replace(os.sep, "/"), "module": "dut", "variant": "base",
                "case": str(case), "seed": "7", "attempt": "primary", "format": "fst",
                "size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "tag": "wave"}],
        })

    def _dbg(self, *argv):
        return dbg.run_dbg(self.root, self.name, list(argv))

    def _evidence_dir(self):
        return os.path.join(self.root, self.name, "work", "dbg")

    def _snapshot(self):
        directory = self._evidence_dir()
        if not os.path.isdir(directory):
            return set()
        return set(os.listdir(directory))

    def _read(self, rel):
        with open(os.path.join(self.root, rel), encoding="utf-8") as fh:
            return fh.read()

    def test_extract_twice_keeps_both_csvs_and_fp(self):
        args = ("extract", "--case", "1", "--seed", "7",
                "--run", self.r1,
                "--clock", "oss_probe_tb.clk",
                "--node", "data=oss_probe_tb.data_in",
                "--node", "valid=oss_probe_tb.valid_in",
                "--start", "45000", "--json")
        text1, code1 = self._dbg(*args)
        self.assertEqual(code1, 0, text1)
        first = json.loads(text1)
        self.assertTrue(os.path.isfile(os.path.join(self.root, first["file"])))
        first_content = self._read(first["file"])
        first_fp = json.dumps(first["fp"], sort_keys=True)
        self.assertTrue(first["file"].startswith("%s/work/dbg/" % self.name), first)

        text2, code2 = self._dbg(*args)
        self.assertEqual(code2, 0, text2)
        second = json.loads(text2)
        self.assertNotEqual(first["file"], second["file"])
        self.assertTrue(os.path.isfile(os.path.join(self.root, second["file"])))
        # 前次 CSV 与它记录里的 fp 都没被覆盖。
        self.assertEqual(self._read(first["file"]), first_content)
        self.assertEqual(json.dumps(first["fp"], sort_keys=True), first_fp)

    def test_diff_twice_with_same_input_count_keeps_history(self):
        args = ("diff", "--run", self.r1, "--run", self.r2, "--json")
        text1, code1 = self._dbg(*args)
        self.assertEqual(code1, 0, text1)
        first = json.loads(text1)
        first_content = self._read(first["file"])
        self.assertTrue(first["file"].startswith("%s/work/dbg/" % self.name), first)
        text2, code2 = self._dbg(*args)
        self.assertEqual(code2, 0, text2)
        second = json.loads(text2)
        self.assertNotEqual(first["file"], second["file"])
        self.assertEqual(self._read(first["file"]), first_content)
        self.assertEqual(len(first["inputs"]), len(second["inputs"]))
        self.assertEqual(json.dumps(first["inputs"][0]["fp"], sort_keys=True),
                         json.dumps(json.loads(first_content)["inputs"][0]["fp"],
                                    sort_keys=True))

    def test_wave_twice_same_label_keeps_json_and_flips(self):
        args = ("wave", "--case", "1", "--seed", "7", "-s", "oss_probe_tb.wide_q",
                "--run", self.r1,
                "--start", "0", "--end", "106000", "--summary", "flip", "--json")
        text1, code1 = self._dbg(*args)
        self.assertEqual(code1, 0, text1)
        first = json.loads(text1)
        first_json = self._read(first["file"])
        first_flips = self._read(first["flips_file"])
        text2, code2 = self._dbg(*args)
        self.assertEqual(code2, 0, text2)
        second = json.loads(text2)
        self.assertNotEqual(first["file"], second["file"])
        self.assertNotEqual(first["flips_file"], second["flips_file"])
        self.assertEqual(self._read(first["file"]), first_json)
        self.assertEqual(self._read(first["flips_file"]), first_flips)

    def test_fsm_and_windows_twice_keep_history(self):
        fsm_args = ("fsm", "--case", "1", "--seed", "7",
                    "--run", self.r1,
                    "-s", "oss_probe_tb.state", "--json")
        text1, code1 = self._dbg(*fsm_args)
        self.assertEqual(code1, 0, text1)
        first = json.loads(text1)
        base = self._read(first["file"])
        text2, _code2 = self._dbg(*fsm_args)
        second = json.loads(text2)
        self.assertNotEqual(first["file"], second["file"])
        self.assertEqual(self._read(first["file"]), base)

        win_args = ("windows", "--case", "1", "--seed", "7",
                    "--run", self.r1,
                    "--expr", "oss_probe_tb.valid_in == 1", "--json")
        text3, code3 = self._dbg(*win_args)
        self.assertEqual(code3, 0, text3)
        third = json.loads(text3)
        win_base = self._read(third["file"])
        text4, _code4 = self._dbg(*win_args)
        fourth = json.loads(text4)
        self.assertNotEqual(third["file"], fourth["file"])
        self.assertEqual(self._read(third["file"]), win_base)

    def test_export_failure_returns_no_path_or_success(self):
        before = self._snapshot()
        args = ("extract", "--case", "1", "--seed", "7",
                "--run", self.r1,
                "--clock", "oss_probe_tb.clk",
                "--node", "data=oss_probe_tb.data_in",
                "--start", "45000", "--json")
        with mock.patch("framework.dbg_local.os.replace",
                        side_effect=OSError("disk full")):
            text, code = self._dbg(*args)
        self.assertEqual(code, 1, text)
        payload = json.loads(text)
        self.assertFalse(payload["ok"], payload)
        self.assertNotIn("file", payload, payload)
        self.assertIn("导出失败", payload["error"]["message"], payload)
        after = self._snapshot()
        # 不返回半成品路径，也不留临时文件。
        self.assertFalse([name for name in (after - before)
                          if name.endswith((".csv", ".json"))], after - before)
        self.assertFalse([name for name in after if ".tmp." in name], after)


if __name__ == "__main__":
    unittest.main()
