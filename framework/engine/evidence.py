# 作者：vick 邮箱：ykun@yk9811.com

"""停点采信的运行证据：证据组摘要、完成/放行基线比对、失效原因与送审基线。

完成态与已确认里程碑的复核采信"完成/放行时那组运行证据"（行上 evidence_digest
基线，_send_stop 落送审基线、_finish_stop/里程碑确认落完成基线），不是"最新一条
运行记录是否新鲜"：完成或放行之后新挂的失败/通过记录、已登记 SDC/网表改动、
运行日志被改，都会让当前证据组偏离基线。判据与闸门同源但不调用 run_gates
（它反过来调 stale_stops，会递归）。本模块不写 state，只算比对值与失效说明。
"""

import hashlib
import os

from framework.flow import (
    DONE as DONE,
    load as load,
)
from framework.engine.runtime import (
    SIGNOFF_FOLDER,
    _product_digest,
)
from framework.engine.runs import (
    evidence_run,
    inputs_digest,
    run_inputs_digest,
)
from framework.state import stop_row


# 停点闸门采信的运行证据（能力级）。键是 flow_model.yaml 的 gates: 名，值是该闸门
# 实际读的运行记录能力；范围仅限仿真/覆盖率与综合/STA——行 7 的 lint 是逐模块
# 证据（module_digest + module_stale_note 各自判失效），拿最近一条全目录 lint 当
# 行级采信证据会强判整行、还会在写顶层文件（行 8 产物在 rtl/ 之下）后造成反复
# 级联。不在此表的闸门（numeric/docs/rtl/conn/tc/signoff）不采信运行记录——
# work 噪声、未被引用的 pubip/SDC 不在采信范围里，不会冒充证据让完成态或
# 里程碑复核失效。
_EVIDENCE_GATE_CAPS = {
    "sim": ("sim",),
    "coverage": ("coverage",),
    "synth": ("synth",),
    "sta": ("sta",),
}


def _stop_evidence_caps(stop):
    """停点采信的运行能力清单（按 gates: 声明序去重；没有则空表）。"""
    caps = []
    for gate in stop.get("gates") or []:
        for cap in _EVIDENCE_GATE_CAPS.get(gate, ()):
            if cap not in caps:
                caps.append(cap)
    return caps


def _stop_evidence_runs(state, stop):
    """停点实际采信的运行记录 [(能力, 运行记录)]：每个能力取最近一次，选法走
    evidence_run 这一共享单一事实源（sim 跳过非 sys 场景的记录，与闸门/签核
    渲染同口径）。
    """
    runs = []
    for cap in _stop_evidence_caps(stop):
        run = evidence_run(state, cap)
        if run is not None:
            runs.append((cap, run))
    return runs


def _log_file_digest(root, rel):
    """运行日志的当前内容摘要；文件缺失返回空串（缺失本身就算失效）。"""
    path = os.path.join(root, rel)
    if not os.path.isfile(path):
        return ""
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def _run_evidence_note(root, name, run):
    """一条采信运行记录的失效说明（空串 = 仍然作数）。

    输入侧与闸门同口径：按运行自己的能力重算输入摘要，与登记值不一致即失效
    （已登记 SDC/网表/RTL 的改动都落在各自能力的输入集里，不放大到别的目录）；
    输出侧：登记了日志摘要而文件缺失或内容不一致（工具日志被改）即结论不可信。
    """
    rid = run.get("id", "")
    recorded = str(run.get("inputs_digest") or "")
    if recorded and run_inputs_digest(root, name, run) != recorded:
        return "运行记录 %s 的输入已变更，需重跑" % rid
    log = str(run.get("log") or "")
    digest = str(run.get("log_digest") or "")
    if log and digest:
        actual = _log_file_digest(root, log)
        if not actual:
            return "运行记录 %s 的日志 %s 不存在，结论不可信，需重跑" % (rid, log)
        if actual != digest:
            return ("运行记录 %s 的日志 %s 与登记摘要不一致（被改动），"
                    "结论不可信，需重跑" % (rid, log))
    return ""


def _evidence_digest(root, name, state, stop):
    """停点当前采信证据组的摘要：能力、记录号、状态与输入/输出当前重算值。

    送审与完成/确认时各算一次落盘（行上 evidence_digest 基线）；之后复核时
    重算比对。没有采信运行时返回空串。
    """
    parts = []
    for cap, run in _stop_evidence_runs(state, stop):
        log = str(run.get("log") or "")
        log_digest = _log_file_digest(root, log) if log else ""
        parts.append("%s|%s|%s|%s|%s|%s" % (
            cap, run.get("id", ""), run.get("status", ""),
            run_inputs_digest(root, name, run), log, log_digest))
    if not parts:
        return ""
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:16]


def _evidence_stale_notes(root, name, state, stop, row=None):
    """停点采信证据与完成/放行基线的比对说明（空列表 = 一致或不适用）。

    - 完成基线在行上 evidence_digest：基线不一致即失效——完成或放行之后新挂
      的运行记录（无论通过与否）、已登记输入改动、日志被改都算；
    - 迁移兼容：存量完成态行上没有基线时跳过证据复核（只保留产物指纹口径），
      退回重推完成时基线自然落盘；
    - 基线不一致时附当前采信运行的输入摘要/日志与登记值的比对说明，点名
      可疑改动（"日志"指运行日志文件本身，不是整份 STA 报告）。
    """
    if row is None:
        row = stop_row(state, int(stop["id"]))
    baseline = str(row.get("evidence_digest") or "")
    notes = []
    if not baseline:
        return notes
    current = _evidence_digest(root, name, state, stop)
    if current != baseline:
        notes.append("采信的运行证据组与完成/放行基线不一致（%s → %s）"
                     % (baseline[:12], current[:12] or "（无采信运行）"))
    for _cap, run in _stop_evidence_runs(state, stop):
        note = _run_evidence_note(root, name, run)
        if note:
            notes.append(note)
    return notes


_PENDING_EV_MARK = "|ev:"


def _pending_digest(root, name, stop, state=None):
    """送审基线。签核产物本身随确认原话变化，用输入摘要当基线。

    有采信运行证据的停点再拼一段证据摘要（_evidence_digest，按送审时的当前
    重算值）：送审到完成/确认之间证据失效（SDC、日志被改、换了采信记录）
    同样算"送审后已改动"。没有采信运行时保持旧格式，存量基线不受影响。
    """
    if str(stop.get("product") or "").startswith(SIGNOFF_FOLDER + "/"):
        base = "inputs:" + inputs_digest(root, name)
    else:
        base = _product_digest(root, name, stop)
    if state is not None:
        ev = _evidence_digest(root, name, state, stop)
        if ev:
            base += _PENDING_EV_MARK + ev
    return base


def _pending_changed(root, name, state, stop):
    """送审基线是否已对不上当前产物/证据（_finish_stop、tick 相位③与里程碑
    readiness/confirm 共用，不要另写比较）。

    兼容口径：旧格式基线（没有证据段）按旧口径比较——签核停点只比输入摘要、
    其余只比产物指纹，升级不把在途送审误判成"已改动"；新格式基线整体比较。
    """
    row = stop_row(state, int(stop["id"]))
    stored = str(row.get("pending_digest") or "")
    if not stored:
        return False
    if _PENDING_EV_MARK in stored:
        return _pending_digest(root, name, stop, state) != stored
    if str(stop.get("product") or "").startswith(SIGNOFF_FOLDER + "/"):
        return ("inputs:" + inputs_digest(root, name)) != stored
    return _product_digest(root, name, stop) != stored


def stale_stops(root, name, state, skip=None):
    """已完成、但产物或采信证据在完成后有改动的停点号；不一致即阻断推进。

    对称回滚（2026-10-18 开发者裁决）：凡已完成且行上指纹与当前产物不一致的停点
    全部列出——同一批产物被相邻停点共同覆盖（行 5/6 共用 spec_doc/，行 4 的子系统
    规格书在其下）时，只退"负责送审的那个停点"会让被豁免一侧的指纹永久陈旧，毒化
    里程碑复核。行 8 顶层文件在行 7 目录之下的子路径豁免由 _product_digest 的
    后继产物摘要排除承担，不在本函数重复。改动落在行 5/6 完成之后的行为是
    5、6 一起退回重推；落在行 4 完成之后则是 4、5、6 一起退回。
    产物未变而采信证据失效（已登记 SDC、运行日志被改）的完成态停点同样
    列入（原因见 stale_reasons）。
    """
    return sorted(stale_reasons(root, name, state, skip=skip))


def stale_reasons(root, name, state, skip=None):
    """stale_stops 的带原因版：{停点号: 失效原因}。

    原因区分两类：产物指纹失效（"产物与完成时指纹不一致"）与采信证据失效
    （闸门采信的运行记录输入或日志在完成后被改——已登记 SDC、日志改动在
    这里使完成态失效，tick 相位①据此退回并级联）。判据与闸门同源
    （_evidence_stale_notes），不调用 run_gates，避免递归。
    """
    model = load()
    reasons = {}
    for stop in model["stops"]:
        sid = stop["id"]
        row = stop_row(state, sid)
        if sid == skip or row["state"] != DONE or not row.get("fingerprint"):
            continue
        if _product_digest(root, name, stop) != row["fingerprint"]:
            reasons[sid] = "产物与完成时指纹不一致"
            continue
        notes = _evidence_stale_notes(root, name, state, stop, row)
        if notes:
            reasons[sid] = "采信的运行证据失效（%s）" % "；".join(notes)
    return reasons


def stale_message(name, sids):
    first = min(sids)
    return ("停点 %s 的产物在完成后有改动，先退回停点 %d 重新送审"
            "（其依赖闭包下游已启动的行会按依赖级联退回）："
            "python3 script/framework.py advance %s --stop %d --to 进行中") % (
        "、".join(str(sid) for sid in sids), first, name, first)


def stale_status_message(root, name, state):
    """status_data 的"阻断"行文案：通用消息 + 逐停点点名采信证据失效的原因。

    通用消息只讲"产物有改动"；产物指纹未变而采信证据失效的停点单独点名，
    让人知道是哪条运行记录的输入/日志被改了。
    """
    stale = stale_stops(root, name, state)
    if not stale:
        return ""
    message = stale_message(name, stale)
    evidence = ["停点 %d：%s" % (sid, reason)
                for sid, reason in sorted(stale_reasons(root, name, state).items())
                if "运行证据" in reason]
    if evidence:
        message += "；" + "；".join(evidence)
    return message
