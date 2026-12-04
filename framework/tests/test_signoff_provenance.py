# 作者：vick 邮箱：ykun@yk9811.com

"""中端证据链绑定与签核证据选择（上一轮审查第 2、4 项）。

第 2 项：综合记录绑定本次产出的网表内容（checks.netlist_digest），行 11 闸门
校验 STA 的输入与采信的综合号/网表摘要配套——旧网表、同路径覆盖都拦；老记录
没有实物绑定时跳过（兼容既有驱动契约与非门禁用法）；声明产物缺实物判 error。
第 4 项：闸门与签核渲染共用 engine.runs.evidence_run——pubip 变体回归不得
顶掉 sys 全量回归，闸门与签核两处报告一致。
"""

import os
import subprocess
import unittest

from framework.engine import add_waiver, record_run, render_signoff
from framework.engine.runtime import _file_digest
from framework.engine.runs import evidence_run, run_named_artifact
from framework.gates.run import _latest, run_gates
from framework.profile_run import _declared_product, run_other
from framework.state import init_sys, load_state, sys_dir
from framework.tests.util import RepoTest, decide

SYNTH_CHECKS = {"errors": 0, "latches": 0, "setup_wns": 0.1, "setup_violations": 0, "area": 1.0}
STA_CHECKS = {"corners": [{"name": "slow", "setup_wns": 0.12, "hold_wns": 0.05,
                           "setup_violations": 0, "hold_violations": 0}]}
SYNTH_LOG = ("Design Area: 12.5\n"
             "Design  WNS: 0.10  TNS: 0.00  Number of Violating Paths: 0\n"
             "Latch Count: 0\n")
STA_LOG = ("--- PT_REPORT:qor ---\n"
           "  Timing Path Group 'clk' (max_delay/setup)\n"
           "  Critical Path Slack:                     0.30\n"
           "  No. of Violating Paths:                     0\n"
           "  Timing Path Group 'clk' (min_delay/hold)\n"
           "  Critical Path Slack:                     0.10\n"
           "  No. of Violating Paths:                     0\n")


def _write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def _read_signoff(root, name):
    path = os.path.join(sys_dir(root, name), "signoff", "%s_signoff.md" % name)
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _chain_findings(root, name):
    return [item for item in run_gates(root, name, 11, load_state(root, name))
            if item.get("rule") == "midend-chain"]


class _FakeProc:
    stderr = ""
    returncode = 0

    def __init__(self, stdout=""):
        self.stdout = stdout


class MidendChainTests(RepoTest):
    """第 2 项：行 11 的综合→STA 配套校验（记录级，走真 run_gates）。"""

    def setUp(self):
        self.name = "chaindemo"
        init_sys(self.root, self.name)
        self.dc = "%s/dc" % self.name
        self.netlist = "%s/%s_top_syn.v" % (self.dc, self.name)
        self.sdc = "%s/%s_top_syn.sdc" % (self.dc, self.name)
        _write(self.root, self.sdc, "create_clock -period 5 [get_ports clk_in]\n")

    def _synth(self, netlist_text, rel=None):
        rel = rel or self.netlist
        _write(self.root, rel, netlist_text)
        checks = dict(SYNTH_CHECKS, netlist=os.path.basename(rel),
                      sdc=os.path.basename(self.sdc),
                      netlist_digest=_file_digest(os.path.join(self.root, rel)))
        return record_run(self.root, self.name, {
            "capability": "synth", "status": "pass", "summary": "synth pass",
            "profile_id": "p", "checks": checks, "artifacts": [rel, self.sdc],
        })

    def _sta(self, rel, src="", digest=None):
        path = rel if os.path.isabs(rel) else os.path.join(self.root, rel)
        return record_run(self.root, self.name, {
            "capability": "sta", "status": "pass", "summary": "sta pass", "profile_id": "p",
            "scope": {"scenario": "sys", "module": "", "netlist": rel,
                      "netlist_digest": digest if digest is not None else _file_digest(path),
                      "netlist_src": src},
            "checks": dict(STA_CHECKS),
        })

    def test_sta_on_synth_product_passes_chain(self):
        rid = self._synth("// 本次综合的网表\n")
        self._sta(self.netlist, src=rid)
        self.assertEqual(_chain_findings(self.root, self.name), [])

    def test_sta_on_old_netlist_blocked(self):
        """综合产出新网表（新路径），STA 跑在旧网表上：摘要不一致，拦。"""
        old = "%s/dc/old_top_syn.v" % self.name
        _write(self.root, old, "// 旧网表\n")
        self._synth("// 新网表\n")
        self._sta(old)
        chain = _chain_findings(self.root, self.name)
        self.assertTrue(chain, "STA 跑在旧网表上应被拦下")
        self.assertIn("摘要不一致", chain[0]["detail"])

    def test_same_path_overwrite_blocked(self):
        """同名覆盖：路径不变、内容变了，只有内容摘要能咬住。"""
        first = self._synth("// 第一版网表\n")
        old_digest = _file_digest(os.path.join(self.root, self.netlist))
        self._sta(self.netlist, src=first, digest=old_digest)  # STA 在覆盖之前跑的
        self._synth("// 第二版网表\n")  # 同路径重跑综合，路径不变
        chain = _chain_findings(self.root, self.name)
        self.assertTrue(any("摘要不一致" in item["detail"] for item in chain), chain)

    def test_sta_without_provenance_blocked_when_synth_declares(self):
        """综合已绑定产物而 STA 记录无任何网表溯源：证据缺失，不再静默跳过。"""
        self._synth("// 网表\n")
        record_run(self.root, self.name, {
            "capability": "sta", "status": "pass", "summary": "sta pass", "profile_id": "p",
            "scope": {"scenario": "sys", "module": ""},
            "checks": dict(STA_CHECKS),
        })
        chain = _chain_findings(self.root, self.name)
        self.assertTrue(chain, "STA 无网表溯源应被拦下")
        self.assertIn("没有登记网表", chain[0]["detail"])

    def test_chain_finding_is_not_waivable(self):
        """中端证据链不一致属证据缺失：豁免登记了也不生效（硬拦）。"""
        rid = self._synth("// 网表\n")
        old = "%s/dc/old.v" % self.name
        _write(self.root, old, "// 旧网表\n")
        self._sta(old, src=rid)
        did = decide(self.root, self.name, "链路不配套的处置口径", "方向", 11)
        add_waiver(self.root, self.name, "midend-chain", "sta", did)
        chain = _chain_findings(self.root, self.name)
        self.assertTrue(chain, "豁免不得绕过来源绑定")

    def test_sta_path_only_blocked_under_modern_synth(self):
        """综合有摘要而 STA 只带路径（老口径记录）：无可比内容，拦。"""
        self._synth("// 网表\n")
        self._sta(self.netlist, digest="")
        chain = _chain_findings(self.root, self.name)
        self.assertTrue(any("没有内容摘要" in item["detail"] for item in chain), chain)

    def test_explicit_netlist_same_content_passes(self):
        """显式 --netlist 指向同一实物的另一位置：内容一致按内容放行。"""
        self._synth("// 本次综合的网表\n")
        copy_rel = "%s/dc/hand_copy.v" % self.name
        _write(self.root, copy_rel, "// 本次综合的网表\n")  # 同一内容
        self._sta(copy_rel)  # 无 src（显式指定），摘要与综合产物一致
        self.assertEqual(_chain_findings(self.root, self.name), [])

    def test_synth_digest_without_resolvable_product_blocked(self):
        """综合带摘要但产物清单解析不出声明文件：证据缺失，拦。"""
        rel = self.netlist
        _write(self.root, rel, "// 网表\n")
        record_run(self.root, self.name, {
            "capability": "synth", "status": "pass", "summary": "synth pass", "profile_id": "p",
            "checks": dict(SYNTH_CHECKS, netlist=os.path.basename(rel),
                           netlist_digest=_file_digest(os.path.join(self.root, rel))),
            "artifacts": [self.sdc],  # 清单里没有声明的网表
        })
        self._sta(rel)
        chain = _chain_findings(self.root, self.name)
        self.assertTrue(any("解析不出" in item["detail"] for item in chain), chain)

    def test_legacy_records_without_products_not_blocked(self):
        """老记录（综合没声明产物、STA 没记网表）没有可校验实物：不拦，保持兼容。"""
        record_run(self.root, self.name, {
            "capability": "synth", "status": "pass", "summary": "synth pass", "profile_id": "p",
            "checks": dict(SYNTH_CHECKS), "artifacts": [self.netlist, self.sdc],
        })
        record_run(self.root, self.name, {
            "capability": "sta", "status": "pass", "summary": "sta pass", "profile_id": "p",
            "checks": dict(STA_CHECKS),
        })
        self.assertEqual(_chain_findings(self.root, self.name), [])

    def test_run_named_artifact_resolution(self):
        run = {"checks": {"netlist": "top_syn.v"},
               "artifacts": ["demo/dc/other.v", "demo/dc/top_syn.v"]}
        self.assertEqual(run_named_artifact(run, "netlist"), "demo/dc/top_syn.v")
        self.assertEqual(run_named_artifact({"checks": {}, "artifacts": []}, "netlist"), "")
        self.assertEqual(run_named_artifact({"checks": {"netlist": "gone.v"},
                                             "artifacts": ["x.v"]}, "netlist"), "")

    def test_declared_product_only_trusts_transport_manifest(self):
        """旧文件残留在 dc/ 目录但不在本次产物清单里：不认，防旧实物绑成新运行。"""
        _write(self.root, self.netlist, "// netlist\n")
        self.assertEqual(
            _declared_product(self.root, os.path.basename(self.netlist),
                              ["%s/dc/x.log" % self.name]),
            "")
        self.assertEqual(
            _declared_product(self.root, os.path.basename(self.netlist), [self.netlist]),
            os.path.join(self.root, self.netlist))

    def test_signoff_shows_netlist_binding(self):
        rid = self._synth("// 本次综合的网表\n")
        self._sta(self.netlist, src=rid)
        render_signoff(self.root, self.name, load_state(self.root, self.name))
        text = _read_signoff(self.root, self.name)
        self.assertIn("网表 %s" % self.netlist, text)
        self.assertIn("依据综合 %s" % rid, text)
        self.assertIn(_file_digest(os.path.join(self.root, self.netlist))[:12], text)


class RunBindingTests(RepoTest):
    """run_other 真路径（stub transport）：综合记录带产物摘要，STA 记录带来源绑定。"""

    def setUp(self):
        self.name = "binddemo"
        init_sys(self.root, self.name)
        self.sdc_rel = "%s/dc/%s_top_syn.sdc" % (self.name, self.name)
        _write(self.root, self.sdc_rel, "create_clock -period 0.2 [get_ports clk_in]\n")
        _write(self.root, "%s/rtl/alu.sv" % self.name, "module alu; endmodule\n")
        self.netlist_rel = "%s/dc/%s_top_syn.v" % (self.name, self.name)

    def _run(self, capability, req, stdout):
        real = subprocess.run
        subprocess.run = lambda argv, **kwargs: _FakeProc(stdout)
        try:
            return run_other(capability, req)
        finally:
            subprocess.run = real

    def test_synth_binds_product_digest_and_sta_binds_source(self):
        _write(self.root, self.netlist_rel, "// 本次综合的网表\n")
        synth = self._run("synth", {"sys": self.name, "sdc": os.path.join(self.root, self.sdc_rel),
                                    "top": "%s_top" % self.name}, SYNTH_LOG)
        self.assertEqual(synth["status"], "pass", synth)
        self.assertEqual(synth["checks"]["netlist_digest"],
                         _file_digest(os.path.join(self.root, self.netlist_rel)))
        rid = record_run(self.root, self.name, synth)
        sta = self._run("sta", {"sys": self.name}, STA_LOG)
        self.assertEqual(sta["status"], "pass", sta)
        self.assertEqual(sta["scope"]["netlist_src"], rid)
        self.assertEqual(sta["scope"]["netlist_digest"], synth["checks"]["netlist_digest"])
        self.assertEqual(sta["scope"]["netlist"], self.netlist_rel)
        record_run(self.root, self.name, sta)
        self.assertEqual(_chain_findings(self.root, self.name), [])

    def test_missing_declared_product_is_error(self):
        """声明了产物名却没有实物（回拉失败/驱动声明不符）：不能静默当 pass。"""
        synth = self._run("synth", {"sys": self.name, "sdc": os.path.join(self.root, self.sdc_rel),
                                    "top": "%s_top" % self.name}, SYNTH_LOG)
        self.assertEqual(synth["status"], "error", synth)
        self.assertIn("没有对应实物", synth["summary"])
        self.assertEqual(synth["checks"].get("netlist_missing"), 1)
        self.assertTrue(synth["checks"].get("sdc_digest"), "在场的实物仍要落摘要")
        record_run(self.root, self.name, synth)
        findings = run_gates(self.root, self.name, 11, load_state(self.root, self.name))
        self.assertTrue(any(item.get("where") == "synth" and "未通过" in item.get("detail", "")
                            for item in findings), findings)
        self.assertEqual(_chain_findings(self.root, self.name), [])


class EvidenceSelectionTests(RepoTest):
    """第 4 项：闸门与签核渲染共用 evidence_run，公共 IP 与系统报告一致。"""

    def _sim(self, name, scenario):
        return record_run(self.root, name, {
            "capability": "sim", "status": "pass", "summary": "RESULT : PASS", "profile_id": "p",
            "scope": {"scenario": scenario, "module": "" if scenario == "sys" else "alu",
                      "tc": "", "seeds": ["1"]},
            "checks": {"result_pass": 1, "result_fail": 0, "full_regression": 1},
        })

    def test_pubip_sim_does_not_preempt_sys_regression(self):
        name = "pubsign"
        init_sys(self.root, name)
        sys_rid = self._sim(name, "sys")
        pub_rid = self._sim(name, "pubip")
        state = load_state(self.root, name)
        self.assertEqual(evidence_run(state, "sim")["id"], sys_rid)
        self.assertEqual(_latest(state, "sim")["id"], sys_rid)
        render_signoff(self.root, name, state)
        text = _read_signoff(self.root, name)
        self.assertIn("全量回归：%s" % sys_rid, text)
        self.assertNotIn("全量回归：%s" % pub_rid, text)

    def test_row10_gate_judges_sys_regression_not_pubip(self):
        name = "pubgate"
        init_sys(self.root, name)
        self._sim(name, "sys")
        self._sim(name, "pubip")
        findings = run_gates(self.root, name, 10, load_state(self.root, name))
        self.assertFalse(any(item.get("where") == "sim" for item in findings), findings)

    def test_pubip_only_sim_still_blocked(self):
        """只有 pubip 变体回归时行 10 仍不得放行（闸门口径不变）。"""
        name = "pubonly"
        init_sys(self.root, name)
        self._sim(name, "pubip")
        findings = run_gates(self.root, name, 10, load_state(self.root, name))
        self.assertTrue(any(item.get("where") == "sim" for item in findings), findings)


if __name__ == "__main__":
    unittest.main()