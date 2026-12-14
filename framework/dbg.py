# 作者：vick 邮箱：ykun@yk9811.com

"""dbg —— 开源调试观察面（本地 WaveSource，无 MCP/SSH）。

最终命令集（方案 §12 第 2 条）：doctor/ctx/waves/signals/wave/value/extract/windows/diff/fsm。

边界：
- 只读运行记录与波形文件，绝不写 state.json；导出文件落 <sys>/work/dbg/；
- 波形查询全部走 eda_mcp.wellen_source/wave_source（FST/VCD），不调用任何外部波形读取进程；
- 不提供 design/npi/trace/active/X 根因能力，也不以其他名称伪装。
"""

import argparse
import json
import os

from framework.paths import project_root

_CTX_WANTED = {
    "waves": ("case", "seed", "module", "tag"),
    "signals": ("case", "seed", "module", "tag"),
    "wave": ("case", "signals", "clock", "start", "end", "seed", "module", "tag"),
    "value": ("case", "signal", "seed", "module", "tag"),
    "extract": ("case", "clock", "valid", "start", "end", "seed", "module", "tag"),
    "windows": ("case", "start", "end", "seed", "module", "tag"),
    "diff": ("signals", "clock", "start", "end", "seed", "module", "tag"),
    "fsm": ("case", "clock", "start", "end", "seed", "module", "tag"),
}

_CTX_REL = ("work", "dbg", "ctx.json")


class DbgError(Exception):
    """面向用户的 dbg 错误（退出码 2）。"""


def _ctx_path(root, name):
    return os.path.join(root, name, *_CTX_REL)


def _ctx_load(root, name):
    try:
        with open(_ctx_path(root, name), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        del exc
        return {"revision": 0}
    if not isinstance(data, dict):
        return {"revision": 0}
    data.setdefault("revision", 0)
    return data


def _ctx_save(root, name, data):
    path = _ctx_path(root, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)


def _apply_ctx(root, name, opts, wanted):
    """把 ctx 默认值填进未显式给出的字段；返回继承字段名列表。"""
    ctx = _ctx_load(root, name)
    revision = int(ctx.get("revision") or 0)
    want_rev = getattr(opts, "ctx_rev", None)
    if want_rev is not None and int(want_rev) != revision:
        raise DbgError("ctx_conflict：查询默认值已更新（rev %s → %s），先看 dbg %s ctx get"
                       % (want_rev, revision, name))
    inherited = []
    # §4.3：显式切换 R 号时身份字段（case/seed/module/tag/variant/attempt）一律不继承；
    # 信号/时钟/窗口/valid 等查询项仍可继承并在 from_ctx 标注。
    explicit_run = bool(str(getattr(opts, "run", "") or ""))
    if not explicit_run:
        if "case" in wanted and getattr(opts, "case", None) is None and ctx.get("case") is not None:
            opts.case = ctx["case"]
            inherited.append("case")
        if "seed" in wanted and getattr(opts, "seed", None) in (None, "") and ctx.get("seed"):
            opts.seed = ctx["seed"]
            inherited.append("seed")
        for key in ("module", "tag"):
            if key in wanted and not getattr(opts, key, None) and ctx.get(key):
                setattr(opts, key, ctx[key])
                inherited.append(key)
    if "signal" in wanted and not getattr(opts, "signal", None) and ctx.get("signals"):
        opts.signal = ctx["signals"][0]
        inherited.append("signal")
    if "signals" in wanted and not getattr(opts, "signal", None):
        opts.signal = list(ctx.get("signals") or [])
        if opts.signal:
            inherited.append("signals")
    if "clock" in wanted and not getattr(opts, "clock", None) and ctx.get("clock"):
        opts.clock = ctx["clock"]
        inherited.append("clock")
    if "valid" in wanted and not getattr(opts, "valid", None) and ctx.get("valid"):
        opts.valid = ctx["valid"]
        inherited.append("valid")
    if "start" in wanted and getattr(opts, "start", None) is None and ctx.get("start") is not None:
        opts.start = ctx["start"]
        inherited.append("start")
    if "end" in wanted and getattr(opts, "end", None) is None and ctx.get("end") is not None:
        opts.end = ctx["end"]
        inherited.append("end")
    return inherited


def cmd_ctx(root, name, opts):
    data = _ctx_load(root, name)
    if opts.ctx_action == "get":
        return json.dumps(data, ensure_ascii=False, sort_keys=True), 0
    changed = []
    if opts.ctx_action == "clear":
        if opts.field:
            for key in opts.field:
                if key in data and key != "revision":
                    data.pop(key)
                    changed.append(key)
        else:
            fields = [key for key in data if key != "revision"]
            data = {"revision": int(data.get("revision") or 0)}
            changed = fields
    else:
        for key, value in (("case", opts.case), ("module", opts.module), ("tag", opts.tag)):
            if value not in (None, ""):
                data[key] = value
                changed.append(key)
        for key in ("valid", "clock", "seed", "start", "end"):
            value = getattr(opts, key)
            if value is not None:
                data[key] = str(value) if key == "seed" else value
                changed.append(key)
        if opts.signal:
            data["signals"] = list(opts.signal)
            changed.append("signals")
    data["revision"] = int(data.get("revision") or 0) + 1
    _ctx_save(root, name, data)
    return ("已写入查询默认值（rev=%d；changed: %s；signals=%s）"
            % (data["revision"], "、".join(changed) or "无", data.get("signals") or [])), 0


def node_names(root, name):
    """行 2 节点表里的节点名（flow_doc/<sys>_flow.md）。"""
    path = os.path.join(root, name, "flow_doc", "%s_flow.md" % name)
    if not os.path.isfile(path):
        return []
    names = []
    inside = False
    for line in open(path, encoding="utf-8"):
        if line.startswith("## "):
            inside = "节点表" in line
            continue
        if not inside or not line.strip().startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if not cells or set("".join(cells)) <= set("-: "):
            continue
        if cells[0] in ("节点", "名字", "名称"):
            continue
        names.append(cells[0])
    return names


def _add_ctx_rev(sp):
    sp.add_argument("--ctx-rev", dest="ctx_rev", type=int, default=None,
                    help="钉住查询默认值版本；ctx 被改动时报 ctx_conflict，不静默换口径")


def _json_flag(sp):
    sp.add_argument("--json", action="store_true", dest="json",
                    help="stdout 只输出一个 JSON 对象（诊断走 stderr）")


def _select_args(sp, seed_append=False):
    sp.add_argument("--run", default="", help="只看该运行记录（R0xx）名下的波形")
    sp.add_argument("--seed", default=None)
    sp.add_argument("--variant", default=None)
    sp.add_argument("--attempt", default=None)
    sp.add_argument("--module", default="")
    sp.add_argument("--tag", default=None, help="波形标签（缺省不过滤）")
    _add_ctx_rev(sp)


def build_parser():
    parser = argparse.ArgumentParser(
        prog="dbg", description="开源调试观察面（本地 FST/VCD，无 MCP/SSH）")
    sub = parser.add_subparsers(dest="action", required=True)

    sp = sub.add_parser("waves", help="列运行记录登记的 FST/VCD 与新鲜度")
    _select_args(sp)
    sp.add_argument("--case", default=None)
    _json_flag(sp)

    sp = sub.add_parser("signals", help="列波形信号（不加载值变）")
    _select_args(sp)
    sp.add_argument("--case", default=None)
    sp.add_argument("--pattern", default=None)
    sp.add_argument("--as-args", action="store_true", dest="as_args",
                    help="输出可直接粘进 wave -s 的参数串")
    sp.add_argument("--limit", type=int, default=0, help="最多列多少信号（0=全部）")
    _json_flag(sp)

    sp = sub.add_parser("wave", help="WaveDrom JSON 导出到 <sys>/work/dbg/")
    _select_args(sp)
    sp.add_argument("--case", default=None)
    sp.add_argument("-s", "--signal", action="append", default=[], help="信号（可重复）")
    sp.add_argument("-t", "--time", default=None, help="中心时间点（如 500ns）")
    sp.add_argument("-c", "--cycles", type=int, default=20)
    sp.add_argument("--start", default=None)
    sp.add_argument("--end", default=None)
    sp.add_argument("--clock", default=None)
    sp.add_argument("--summary", default=None, choices=["flip"],
                    help="翻转段摘要（写 sidecar 并列出翻转时刻+值）")
    _json_flag(sp)

    sp = sub.add_parser("value", help="单信号单时刻取值（<= 时刻最近值）")
    _select_args(sp)
    sp.add_argument("--case", default=None)
    sp.add_argument("-s", "--signal", default=None)
    sp.add_argument("--time", default=None)
    _json_flag(sp)

    sp = sub.add_parser("extract", help="时钟沿采样导出节点序列（共享采样器）")
    _select_args(sp)
    sp.add_argument("--case", default=None)
    sp.add_argument("--clock", default=None)
    sp.add_argument("--valid", default=None)
    sp.add_argument("--node", action="append", default=[], metavar="NAME=PATH",
                    help="节点名=层次路径（可重复；节点名必须在行 2 节点表里）")
    sp.add_argument("--start", default=None)
    sp.add_argument("--end", default=None)
    sp.add_argument("--edge", default="posedge", choices=["posedge", "negedge"])
    sp.add_argument("--sample", default="post", choices=["pre", "post"])
    sp.add_argument("--valid-sample", dest="valid_sample", default="pre",
                    choices=["pre", "post"])
    _json_flag(sp)

    sp = sub.add_parser("windows", help="布尔条件成立的时间区间（四值）")
    _select_args(sp)
    sp.add_argument("--case", default=None)
    sp.add_argument("--expr", required=True)
    sp.add_argument("--start", default=None)
    sp.add_argument("--end", default=None)
    sp.add_argument("--min-duration", dest="min_duration", default=None)
    sp.add_argument("--limit", type=int, default=200)
    _json_flag(sp)

    sp = sub.add_parser("diff", help="N 份波形首分歧定位（回归 pass/fail 第一入口）")
    sp.add_argument("--case", action="append", default=[])
    sp.add_argument("--run", action="append", default=[])
    sp.add_argument("--seed", action="append", default=[])
    sp.add_argument("--allow-cross-seed", dest="allow_cross_seed", action="store_true")
    sp.add_argument("-s", "--signal", action="append", default=[])
    sp.add_argument("--filter", dest="filter", default=None)
    sp.add_argument("--clock", default=None)
    sp.add_argument("--start", default=None)
    sp.add_argument("--end", default=None)
    sp.add_argument("--max-report", dest="max_report", type=int, default=50)
    sp.add_argument("--edge", default=None, choices=["posedge", "negedge"])
    sp.add_argument("--sample", default="post", choices=["pre", "post"])
    sp.add_argument("--module", default="")
    sp.add_argument("--tag", default=None, help="波形标签（缺省不过滤）")
    _add_ctx_rev(sp)
    _json_flag(sp)

    sp = sub.add_parser("fsm", help="状态寄存器实际转移（纯波形，无 NPI/驱动值）")
    _select_args(sp)
    sp.add_argument("--case", default=None)
    sp.add_argument("-s", "--signal", default=None, help="状态寄存器层次路径")
    sp.add_argument("--clock", default=None)
    sp.add_argument("--edge", default=None, choices=["posedge", "negedge"],
                    help="时钟沿方向；不给 clock 时禁止显式给 --edge")
    sp.add_argument("--sample", default="post", choices=["pre", "post"])
    sp.add_argument("--start", default=None)
    sp.add_argument("--end", default=None)
    sp.add_argument("--limit", type=int, default=200)
    _json_flag(sp)

    sp = sub.add_parser("ctx", help="查询默认值：case/信号/时钟/valid/窗口/seed")
    sp.add_argument("ctx_action", choices=["get", "set", "clear"])
    sp.add_argument("--case", default=None)
    sp.add_argument("-s", "--signal", action="append", default=[])
    sp.add_argument("--clock", default=None)
    sp.add_argument("--valid", default=None)
    sp.add_argument("--seed", default=None)
    sp.add_argument("--start", type=int, default=None)
    sp.add_argument("--end", type=int, default=None)
    sp.add_argument("--module", default="")
    sp.add_argument("--tag", default="")
    sp.add_argument("--field", action="append", default=[])

    sp = sub.add_parser("doctor", help="本地开源调试环境自检")
    _json_flag(sp)
    return parser


def _profile():
    from framework.profile_run import load_profile
    return load_profile()


def _run_local(root, name, opts, profile):
    from framework import dbg_local
    del profile
    if opts.action == "doctor":
        if name and name != "doctor":
            raise DbgError("dbg doctor 不需要子系统名")
        return dbg_local.doctor(root, opts)
    if not name or name == "doctor":
        raise DbgError("该命令需要子系统名：dbg <sys> %s ..." % opts.action)
    wanted = _CTX_WANTED.get(opts.action)
    opts._inherited = _apply_ctx(root, name, opts, wanted) if wanted else []
    if opts.action == "ctx":
        return cmd_ctx(root, name, opts)
    return dbg_local.handle(root, name, opts)


def run_dbg(root, name, argv, run=None):
    """dbg 唯一入口：返回 (输出文本, 退出码)。只读，不写 state.json。"""
    del run
    root = root or project_root()
    opts = build_parser().parse_args(list(argv))
    try:
        try:
            profile = _profile()
        except FileNotFoundError as exc:
            return "失败 %s" % exc, 2
        if str(profile.get("transport") or "").strip() != "local":
            raise DbgError("dbg 需要本地开源剖面（transport: local）；当前剖面 %s 不是本地执行"
                           % profile.get("id", ""))
        return _run_local(root, name, opts, profile)
    except DbgError as exc:
        return str(exc), 2
    except FileNotFoundError as exc:
        return "失败 %s" % exc, 2