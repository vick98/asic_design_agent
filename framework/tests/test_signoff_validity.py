# 作者：vick 邮箱：ykun@yk9811.com

"""签核有效性与违例放行口径的用例（上一轮审查第 1、5 项）。

完成态与里程碑的复核采信"完成/放行时那组运行证据"（行上 evidence_digest 基线），
不是"最新一条运行记录是否新鲜"：

- 已登记 SDC 改动、STA 运行日志被改 → 行 11 完成态失效：tick 指纹/证据失效
  退回并级联行 12，M3 派生"需复核"；重新收集通过证据（重跑 synth/sta）后
  重新送审、确认，M3 重新有效；
- 送审到确认之间证据失效 → M3 confirm 拒绝（送审基线含证据段）；
- 非证据噪声（未登记的 SDC 文件、未被引用的 pubip）不冒充采信证据；
- 带违例送审（红线，带裁决号）后，完成/放行前必须修复并重新收集通过证据：
  readiness 与 confirm 同口径，提示不得再次建议 --allow-violation；
  M3 不扩大授权——违例没修就不能确认，重收通过证据后仍要退回重新送审
  （送审基线换了采信记录），再由 M3 确认。
"""

import hashlib
import os
import unittest

from framework.engine import (
    EngineError, advance, milestone_valid, record_run, stale_stops, tick_report,
)
from framework.flow import DONE, PENDING, RUNNING, load
from framework.state import init_sys, load_state, stop_row, sys_dir
from framework.tests.util import (
    RepoTest, confirm_milestone, decide, fake_terminal, force_done, plant_sample,
    review,
)


class SignoffValidityBase(RepoTest):
    def _plant(self, name):
        init_sys(self.root, name)
        plant_sample(self.root, name)

    def _walk_to(self, name, upto):
        """行 1–5 用 review + tick 推完（行 4 前确认 M1）。"""
        for sid in range(1, upto + 1):
            if sid == 4:
                confirm_milestone(self.root, name, "M1")
            tick_report(self.root, name)
            review(self.root, name, sid)
            tick_report(self.root, name)

    def _sdc(self, name):
        """登记进运行记录的 SDC（绝对路径进 sdc_paths）。"""
        path = os.path.join(sys_dir(self.root, name), "sdc", "%s_const.sdc" % name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("set_units ns\ncreate_clock -period 10 -name clk clk\n")
        return path

    def _append(self, name, rel, text):
        with open(os.path.join(sys_dir(self.root, name), rel), "a",
                  encoding="utf-8") as fh:
            fh.write(text)

    def _sta_log(self, name):
        """STA 运行日志（root 相对路径；放在 sta_out/ 下，不进任何停点产物目录）。"""
        rel = os.path.join(name, "sta_out", "sta.log")
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("Timing analysis PASS：all corners met\n")
        return rel

    def _midend(self, name, sdc="", sta_log="", status="pass"):
        """行 11 的综合/时序运行记录；sdc 登记、sta 带日志与内容摘要。"""
        synth = {"capability": "synth", "status": status, "summary": "synth",
                 "profile_id": "example",
                 "checks": {"errors": 0, "latches": 0, "setup_wns": 0.1,
                            "setup_violations": 0, "area": 1.0}}
        sta = {"capability": "sta", "status": status, "summary": "sta",
               "profile_id": "example",
               "checks": {"corners": [{"setup_wns": 0.1, "hold_wns": 0.1,
                                       "setup_violations": 0,
                                       "hold_violations": 0}]}}
        if sdc:
            synth["sdc_paths"] = [sdc]
            sta["sdc_paths"] = [sdc]
        if sta_log:
            with open(os.path.join(self.root, sta_log), "rb") as fh:
                sta["log"] = sta_log
                sta["log_digest"] = hashlib.sha256(fh.read()).hexdigest()
        record_run(self.root, name, synth)
        record_run(self.root, name, sta)

    def _to_m3_pending(self, name, sdc=False, sta_log=False):
        """行 1–6 完成、行 7–10 造完成态、行 11/12 由 tick 送到送审态。"""
        self._plant(name)
        self._walk_to(name, 5)
        review(self.root, name, 6)
        tick_report(self.root, name)
        confirm_milestone(self.root, name, "M2", confirm="规格冻结通过")
        for sid in range(7, 11):
            force_done(self.root, name, sid)
        self._midend(name, sdc=self._sdc(name) if sdc else "",
                     sta_log=self._sta_log(name) if sta_log else "")
        tick_report(self.root, name)
        tick_report(self.root, name)
        state = load_state(self.root, name)
        self.assertEqual(stop_row(state, 11)["state"], PENDING)
        self.assertEqual(stop_row(state, 12)["state"], PENDING)

    def _to_m3_confirmed(self, name, sdc=False, sta_log=False):
        self._to_m3_pending(name, sdc=sdc, sta_log=sta_log)
        quote = "%s 签核放行" % name
        with fake_terminal(quote):
            confirm_milestone(self.root, name, "M3", confirm=quote)
        state = load_state(self.root, name)
        for sid in range(7, 13):
            self.assertEqual(stop_row(state, sid)["state"], DONE)


class EvidenceBaselineTests(SignoffValidityBase):
    def test_signoff_send_writes_evidence_baseline(self):
        # _send_stop 落新格式送审基线（有采信运行的停点带证据段）与证据基线；
        # 没有采信运行的停点（行 12 signoff）保持旧格式，不虚造证据段。
        name = "sgbase"
        self._to_m3_pending(name, sdc=True)
        state = load_state(self.root, name)
        row11 = stop_row(state, 11)
        row12 = stop_row(state, 12)
        self.assertIn("|ev:", row11["pending_digest"])
        self.assertTrue(row11["evidence_digest"])
        self.assertNotIn("|ev:", row12["pending_digest"])
        self.assertEqual(row12["evidence_digest"], "")

    def test_sdc_change_after_signoff_retreats_midend_and_m3_needs_review(self):
        # 签核后只改已登记 SDC：综合和 STA 闸门要重跑——完成基线比对判失效，
        # tick 退回行 11 并级联行 12（旧行为 tick 不退、M3 仍有效）。
        name = "sgsdc"
        self._to_m3_confirmed(name, sdc=True)
        self._append(name, os.path.join("sdc", "%s_const.sdc" % name),
                     "set_max_delay 5 -to {dout*}\n")
        state = load_state(self.root, name)
        self.assertEqual(stale_stops(self.root, name, state), [11])
        self.assertTrue(milestone_valid(self.root, name, state, "M3")["needs_review"])
        self.assertIn(11, milestone_valid(self.root, name, state, "M3")["changed"])
        text = tick_report(self.root, name)
        self.assertIn("指纹失效退回停点 11", text)
        state = load_state(self.root, name)
        self.assertEqual(stop_row(state, 11)["state"], RUNNING)
        self.assertEqual(stop_row(state, 12)["state"], RUNNING,
                         "行 12 依赖行 11，随级联退回")
        events = [e for e in self._events(name) if e["action"] == "指纹失效退回"]
        self.assertIn("采信的运行证据失效", events[-1]["evidence"])
        # 重新收集通过证据（重跑 synth/sta，输入新鲜）→ tick 重新送审两行，
        # M3 复核确认后覆盖停点全部重新完成、里程碑重新有效。
        self._midend(name, sdc=self._sdc(name))
        text = tick_report(self.root, name)
        self.assertIn("自动送审停点 11、12", text)
        quote = "%s 签核放行" % name
        with fake_terminal(quote):
            confirm_milestone(self.root, name, "M3", confirm=quote)
        state = load_state(self.root, name)
        for sid in range(7, 13):
            self.assertEqual(stop_row(state, sid)["state"], DONE)
        self.assertTrue(milestone_valid(self.root, name, state, "M3")["valid"])

    def test_sta_log_tamper_after_signoff_invalidates(self):
        # STA 运行日志在签核后被改（与登记摘要不一致）→ 行 11 完成态失效，
        # M3 需复核；完成基线咬住的是采信记录的输出日志本身。
        name = "sglog"
        self._to_m3_confirmed(name, sdc=True, sta_log=True)
        with open(os.path.join(self.root, name, "sta_out", "sta.log"), "a",
                  encoding="utf-8") as fh:
            fh.write("事后补写一行\n")
        state = load_state(self.root, name)
        self.assertEqual(stale_stops(self.root, name, state), [11])
        self.assertTrue(milestone_valid(self.root, name, state, "M3")["needs_review"])
        tick_report(self.root, name)
        events = [e for e in self._events(name) if e["action"] == "指纹失效退回"]
        self.assertIn("日志", events[-1]["evidence"])
        self.assertIn("不一致", events[-1]["evidence"])

    def test_sdc_change_between_send_and_confirm_rejected(self):
        # 送审到确认之间证据失效：送审基线（含证据段）与闸门同时拦，
        # M3 confirm 拒绝且不让开发者照抄原话。
        name = "sggap"
        self._to_m3_pending(name, sdc=True)
        self._append(name, os.path.join("sdc", "%s_const.sdc" % name),
                     "set_max_delay 5 -to {dout*}\n")
        state = load_state(self.root, name)
        # 行 11 还停在送审态：拦它的不是完成态 stale 清单，而是送审基线
        # （含证据段）与闸门输入新鲜度。
        from framework.engine.stops import _pending_changed
        self.assertTrue(_pending_changed(self.root, name, state,
                                         load()["by_id"][11]))
        text = tick_report(self.root, name)
        self.assertIn("产物与送审时不一致", text)
        quote = "%s 签核放行" % name
        with fake_terminal(quote) as term:
            with self.assertRaises(EngineError) as ctx:
                confirm_milestone(self.root, name, "M3", confirm=quote)
            self.assertEqual(term.calls, 0,
                             "机器检查不过就不让开发者照抄")
        message = str(ctx.exception)
        self.assertTrue("不一致" in message or "输入已变更" in message, message)
        self.assertNotIn("M3", load_state(self.root, name).get("milestones") or {})
        state = load_state(self.root, name)
        self.assertEqual(stop_row(state, 11)["state"], PENDING)
        self.assertEqual(stop_row(state, 12)["state"], PENDING)

    def test_non_evidence_noise_does_not_invalidate(self):
        # 非证据噪声不冒充采信证据：未登记的 SDC 文件、未被引用的 pubip 改动
        # 不进任何采信运行记录的输入集——完成态与 M3 都不受扰。
        name = "sgnoise"
        self._to_m3_confirmed(name, sdc=True)
        self._append(name, os.path.join("sdc", "other.sdc"), "create_clock -period 3 w\n")
        with open(os.path.join(self.root, "pub_code", "unused_ip.sv"), "w",
                  encoding="utf-8") as fh:
            fh.write("module unused_ip;\nendmodule\n")
        state = load_state(self.root, name)
        self.assertEqual(stale_stops(self.root, name, state), [])
        self.assertTrue(milestone_valid(self.root, name, state, "M3")["valid"])
        text = tick_report(self.root, name)
        self.assertNotIn("指纹失效退回", text)

    def _events(self, name):
        import json
        path = os.path.join(self.root, name, "events.jsonl")
        with open(path, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]


class ViolationReleaseTests(SignoffValidityBase):
    def _violation_sent(self, name):
        """行 1–10 完成、行 11 带违例送审（红线，带裁决号）、行 12 送审。"""
        self._plant(name)
        self._walk_to(name, 5)
        review(self.root, name, 6)
        tick_report(self.root, name)
        confirm_milestone(self.root, name, "M2", confirm="规格冻结通过")
        for sid in range(7, 12):
            force_done(self.root, name, sid)
        self._midend(name, status="fail")
        did = decide(self.root, name, "行 11 带违例送审的口径", "方向", 11)
        advance(self.root, name, 11, RUNNING)
        advance(self.root, name, 11, PENDING, allow_violation=True, decision=did)
        state = load_state(self.root, name)
        self.assertTrue(stop_row(state, 11)["allow_violation"])
        tick_report(self.root, name)
        return did

    def test_violation_send_then_m3_requires_fixed_evidence(self):
        # 第 5 项：已有裁决且带违例送审后，readiness 与 confirm 同口径——
        # 提示修复并重新收集通过证据，不再建议 --allow-violation；
        # M3 不扩大授权：违例没修就不能确认（终端照抄都不发生）。
        name = "sgviol"
        self._violation_sent(name)
        text = tick_report(self.root, name)
        self.assertIn("未就绪", text)
        self.assertIn("重新收集通过证据", text)
        self.assertIn("不得再次带违例送审", text)
        self.assertNotIn("--allow-violation", text)
        quote = "%s 签核放行" % name
        with fake_terminal(quote) as term:
            with self.assertRaises(EngineError) as ctx:
                confirm_milestone(self.root, name, "M3", confirm=quote)
            self.assertEqual(term.calls, 0)
        message = str(ctx.exception)
        self.assertIn("重新收集通过证据", message)
        self.assertNotIn("--allow-violation", message)
        self.assertNotIn("M3", load_state(self.root, name).get("milestones") or {})
        # 重新收集通过证据后：送审基线换了采信记录，仍要退回重新送审（不得
        # 就地确认），再由 M3 确认放行；退回同时清掉行上的违例授权。
        self._midend(name)
        with fake_terminal(quote) as term:
            with self.assertRaises(EngineError) as ctx:
                confirm_milestone(self.root, name, "M3", confirm=quote)
        self.assertIn("不一致", str(ctx.exception))
        advance(self.root, name, 11, RUNNING)
        state = load_state(self.root, name)
        self.assertFalse(stop_row(state, 11)["allow_violation"])
        self.assertEqual(stop_row(state, 12)["state"], PENDING,
                         "行 12 已送审在先：从送审态退回行 11 不级联未完成的行 12")
        text = tick_report(self.root, name)
        self.assertIn("自动送审停点 11", text)
        with fake_terminal(quote):
            confirm_milestone(self.root, name, "M3", confirm=quote)
        state = load_state(self.root, name)
        for sid in (11, 12):
            self.assertEqual(stop_row(state, sid)["state"], DONE)


if __name__ == "__main__":
    unittest.main()
