# 作者：vick 邮箱：ykun@yk9811.com

"""本地波形选择与查询（P2b/P2c）；只读运行记录与波形文件，不写 state.json。

选择口径（方案 §4.3）：「显式参数 > ctx > 未限定」；零候选 NO_WAVE、多候选
AMBIGUOUS_WAVE（并列可复制的选择参数，不默认选最新/首个）、已定位但失效 STALE_WAVE
（不回退其他记录）。波形身份以 `wave_manifest` 字段为准，不从文件名反解。
"""

import hashlib
import json
import os
from typing import Dict, List, Optional


class WaveError(Exception):
    def __init__(self, code: str, message: str, candidates: Optional[List[str]] = None):
        super().__init__(message)
        self.code = code
        self.candidates = list(candidates or ())

    def as_json(self) -> dict:
        data = {"ok": False, "error": {"code": self.code, "message": str(self)}}
        if self.candidates:
            data["error"]["candidates"] = self.candidates
        return data


def load_runs(root, name) -> List[dict]:
    try:
        from framework.state import load_state
        state = load_state(root, name)
    except FileNotFoundError as exc:
        del exc
        return []
    return state.get("runs") or []


def manifest_entries(runs: List[dict]) -> List[dict]:
    """运行记录里的 wave_manifest 条目；旧记录只有 waves 时给“仅元信息”条目。"""
    rows = []
    for run in runs:
        manifest = run.get("wave_manifest")
        if manifest:
            for entry in manifest:
                row = dict(entry)
                row["run"] = run.get("id")
                row["run_status"] = run.get("status")
                row["manifest"] = True
                rows.append(row)
        elif run.get("waves"):
            for path in run.get("waves") or ():
                rows.append({"run": run.get("id"), "run_status": run.get("status"),
                             "path": path, "format": "", "case": "", "seed": "",
                             "module": "", "variant": "", "attempt": "",
                             "manifest": False})
    return rows


def _opt(opts, key, default=""):
    value = getattr(opts, key, default)
    return "" if value is None else str(value)


def _filters(opts) -> Dict[str, str]:
    wanted = {}
    for key in ("run", "case", "seed", "module", "variant", "attempt", "tag"):
        value = _opt(opts, key)
        if value and value != "None":
            wanted[key] = value
    return wanted


def _matches(entry: dict, wanted: Dict[str, str]) -> bool:
    for key, value in wanted.items():
        if str(entry.get(key) or "") != value:
            return False
    return True


def _copyable(entry: dict) -> str:
    parts = []
    for key in ("run", "case", "seed", "variant"):
        value = str(entry.get(key) or "")
        if value:
            parts.append("--%s %s" % (key, value))
    return " ".join(parts)


def _allowed_roots(root, name) -> List[str]:
    roots = [os.path.join(os.path.abspath(root), name, "work"),
             os.path.join(os.path.abspath(root), "pub_code", "work")]
    return [os.path.realpath(item) for item in roots]


def _inside_work(root, name, rel: str) -> str:
    if not rel or os.path.isabs(rel):
        raise WaveError("STALE_WAVE", "波形路径非法（要求相对工作区路径）：%r" % rel)
    real = os.path.realpath(os.path.join(os.path.abspath(root), rel))
    if not any(real == item or real.startswith(item + os.sep)
               for item in _allowed_roots(root, name)):
        raise WaveError("STALE_WAVE", "波形路径越界（不在本子系统的 work 目录内）：%s" % rel)
    return real


def fresh(entry: dict, full: str) -> bool:
    """manifest 的 size/mtime_ns 与当前文件一致才算新鲜（元数据校验，不是内容哈希）。"""
    try:
        stat = os.stat(full)
    except OSError as exc:
        del exc
        return False
    if entry.get("size") is not None and int(entry["size"]) != stat.st_size:
        return False
    if entry.get("mtime_ns") is not None and int(entry["mtime_ns"]) != stat.st_mtime_ns:
        return False
    return True


def select(root, name, runs: List[dict], opts) -> dict:
    wanted = _filters(opts)
    entries = [entry for entry in manifest_entries(runs) if _matches(entry, wanted)]
    if not entries:
        raise WaveError(
            "NO_WAVE",
            "没有匹配的波形（过滤：%s；先 dbg %s waves 看候选）"
            % (", ".join("%s=%s" % item for item in wanted.items()) or "无", name))
    if len(entries) > 1:
        candidates = ["dbg %s value %s" % (name, _copyable(entry)) for entry in entries]
        raise WaveError(
            "AMBIGUOUS_WAVE",
            "匹配到 %d 份波形，需用 --run/--case/--seed/--variant 指定其一：%s"
            % (len(entries), "；".join(candidates[:8])), candidates)
    entry = entries[0]
    if not entry.get("manifest"):
        raise WaveError(
            "NO_MANIFEST",
            "运行记录 %s 是旧派格式（没有 wave_manifest），只能列元信息；重跑一次以登记清单"
            % entry.get("run"))
    full = _inside_work(root, name, str(entry.get("path") or ""))
    if not os.path.isfile(full):
        raise WaveError("STALE_WAVE", "波形已不存在：%s（记录 %s）"
                        % (entry.get("path"), entry.get("run")))
    if not fresh(entry, full):
        raise WaveError("STALE_WAVE", "波形已变更（size/mtime 与记录不符）：%s（记录 %s）"
                        % (entry.get("path"), entry.get("run")))
    return {"entry": entry, "run": entry.get("run"), "path": entry.get("path"),
            "full": full, "format": entry.get("format") or ""}


def fp_for(sel: dict, run: Optional[dict], opts, ctx_rev: int = 0,
           backend: str = "pywellen", backend_version_text: str = "",
           sampling: str = "post", tool: str = "dbg") -> dict:
    """§5.3 出处指纹：R 号、相对路径、格式、mtime/size、身份字段、输入摘要、
    ctx 继承与 rev、后端与版本、采样口径。"""
    entry = sel["entry"]
    query = {}
    for key in ("run", "case", "seed", "module", "variant", "attempt", "pattern",
                "time", "start", "end", "signal", "expr", "clock", "valid",
                "node", "edge", "sample", "filter", "limit", "allow_cross_seed"):
        value = _opt(opts, key)
        if value and value != "None":
            query[key] = value
    digest = hashlib.sha1(json.dumps(query, sort_keys=True).encode("utf-8")).hexdigest()
    return {
        "tool": tool,
        "run": entry.get("run"),
        "wave": entry.get("path"),
        "format": entry.get("format") or sel.get("format") or "",
        "size": entry.get("size"),
        "mtime_ns": entry.get("mtime_ns"),
        "case": entry.get("case"),
        "seed": str(entry.get("seed") or ""),
        "module": entry.get("module"),
        "variant": entry.get("variant"),
        "attempt": entry.get("attempt"),
        "replay_status": entry.get("replay_status") or "",
        "tag": entry.get("tag") or "",
        "inputs_digest": (run or {}).get("inputs_digest") or "",
        "query_digest": digest,
        "from_ctx": list(getattr(opts, "_inherited", []) or ()),
        "ctx_rev": int(ctx_rev),
        "backend": backend,
        "backend_version": backend_version_text,
        "sampling": sampling,
    }


def decode(raw):
    """内部编码 → 数值/四态串/实数（供 dbg 格式化；导出仍写原始编码）。"""
    from eda_mcp.wave_source import decode_value
    return decode_value(raw)


def resolve_hier(source, wanted: str):
    """按全名或唯一叶子名解析信号层次；缺失/歧义返回 None。"""
    exact = [sig.hier for sig in source.signals() if sig.hier == wanted]
    if exact:
        return exact[0]
    leaf = [sig.hier for sig in source.signals() if sig.name == wanted.split(".")[-1]]
    return leaf[0] if len(leaf) == 1 else None


def backend_version() -> str:
    """pywellen 实际版本：先取模块 __version__，没有就查发行元数据（0.25.x 无 __version__）。"""
    try:
        import pywellen
    except ImportError as exc:
        del exc
        return ""
    version = str(getattr(pywellen, "__version__", "") or "").strip()
    if version and version != "unknown":
        return version
    try:
        import importlib.metadata as metadata
        return metadata.version("pywellen")
    except Exception as exc:
        del exc
        return "unknown"


def doctor_items(root=None) -> List[dict]:
    """本地开源调试环境自检（§7.1）：逐项 ok/warn/fail；GUI 缺失只 warn。"""
    import shutil
    import sys

    items = [
        {"name": "python", "status": "ok", "detail": sys.version.split()[0]},
    ]
    pywellen_version = backend_version()
    items.append({"name": "pywellen", "status": "ok" if pywellen_version else "fail",
                  "detail": pywellen_version or "未安装（pip install pywellen）"})
    try:
        from framework.setup_env import verilator_probe
        probe = verilator_probe()
        items.append({"name": "verilator", "status": "ok" if probe["ok"] else "fail",
                      "detail": probe["detail"]})
    except Exception as exc:
        verilator = shutil.which("verilator")
        items.append({"name": "verilator", "status": "ok" if verilator else "fail",
                      "detail": verilator or ("不在 PATH 上：%s" % exc)})
    try:
        import eda_mcp.wavedrom  # noqa: F401
        wavedrom = "ok"
    except ImportError as exc:
        del exc
        wavedrom = "fail"
    items.append({"name": "wavedrom", "status": wavedrom,
                  "detail": "仓库内 eda_mcp.wavedrom（WaveDrom JSON 生成）"})
    for gui in ("surfer", "gtkwave"):
        found = shutil.which(gui)
        items.append({"name": gui, "status": "ok" if found else "warn",
                      "detail": found or "可选 GUI 未安装（批处理调试不需要）"})
    items.append(_smoke(root))
    return items


def _smoke(root=None) -> dict:
    from framework.paths import project_root

    harness = os.path.join(project_root(), "framework", "fixtures", "waves")
    fst = os.path.join(harness, "probe_2state.fst")
    vcd = os.path.join(harness, "probe_2state.vcd")
    if not (os.path.isfile(fst) and os.path.isfile(vcd)):
        return {"name": "wave_smoke", "status": "warn",
                "detail": "缺公开 fixture（framework/fixtures/waves），跳过 FST/VCD 冒烟"}
    try:
        from eda_mcp.wellen_source import open_source
        joined = []
        for path in (fst, vcd):
            src = open_source(path)
            try:
                info = src.info()
                names = [sig.hier for sig in src.signals(limit=3)]
                start = int(info.get("start_time") or 0)
                end = int(info.get("end_time") or 0)
                value = src.value(names[0], start)
                ticks = sum(1 for _ in src.iter_changes(names[:1], start, end + 1))
            finally:
                src.close()
            joined.append("%s:%s值=%s/时刻%d" % (info["format"], names[0].split(".")[-1],
                                               value, ticks))
        return {"name": "wave_smoke", "status": "ok",
                "detail": "FST/VCD 列信号/取值/遍历值变：" + "；".join(joined)}
    except Exception as exc:
        return {"name": "wave_smoke", "status": "fail", "detail": str(exc)}
