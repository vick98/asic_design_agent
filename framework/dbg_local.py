# 作者：vick 邮箱：ykun@yk9811.com

"""`dbg` 本地模式（P2b/P2c）：waves/signals/value/extract/doctor，不依赖 MCP/SSH。

波形身份以运行记录的 `wave_manifest` 为准；只读 state.json 与波形文件，不写状态。
选择语义见 framework/waves.py（NO_WAVE/AMBIGUOUS_WAVE/STALE_WAVE）。
"""

import csv
import json
import os
import uuid

import importlib

from eda_mcp.wellen_source import WaveSourceError

from framework import waves


def _module(name):
    return importlib.import_module("eda_mcp." + name)


def _open_wave(path):
    from eda_mcp.wellen_source import open_source
    return open_source(path)


class LocalError(Exception):
    """本地 dbg 的用法/读取错误。"""


def _json(data) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True)


def _evidence_target(out_dir, stem):
    """R2c：每次查询在证据目录里分配唯一文件名，不覆盖前次证据。"""
    os.makedirs(out_dir, exist_ok=True)
    return os.path.join(out_dir, "%s_%s" % (stem, uuid.uuid4().hex[:12]))


def _publish(path, writer):
    """同目录临时文件写入 → 原子替换；失败改报 LocalError，不留半成品路径。"""
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    tmp = os.path.join(directory, ".%s.tmp.%s" % (
        os.path.basename(path), uuid.uuid4().hex[:8]))
    try:
        writer(tmp)
        os.replace(tmp, path)
    except (OSError, TypeError, ValueError) as exc:
        try:
            os.remove(tmp)
        except OSError as cleanup:
            del cleanup
            pass
        raise LocalError("EXPORT_FAIL 导出失败（%s）：%s"
                         % (os.path.basename(path), exc)) from exc
    return path


def _publish_json(path, payload):
    def _write(tmp):
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2, sort_keys=True)
            fh.write(chr(10))
    return _publish(path, _write)


def _publish_csv(path, rows):
    def _write(tmp):
        with open(tmp, "w", encoding="utf-8", newline="") as fh:
            csv.writer(fh).writerows(rows)
    return _publish(path, _write)
def _ctx_rev(root, name) -> int:
    from framework import dbg
    return int(dbg._ctx_load(root, name).get("revision") or 0)


def _fp(root, name, sel, opts, tool, sampling="post") -> dict:
    run = None
    for item in waves.load_runs(root, name):
        if item.get("id") == sel.get("run"):
            run = item
            break
    return waves.fp_for(sel, run, opts, ctx_rev=_ctx_rev(root, name),
                        backend_version_text=waves.backend_version(),
                        sampling=sampling, tool=tool)


def _fp_text(fp) -> str:
    return "fp: " + _json(fp)


def _failure(exc, json_mode: bool):
    if isinstance(exc, waves.WaveError):
        if json_mode:
            return _json(exc.as_json()), 1
        return "%s: %s" % (exc.code, exc), 1
    if json_mode:
        data = {"ok": False, "error": {"code": "DBG_ERROR", "message": str(exc)}}
        return _json(data), 1
    return str(exc), 1


def handle(root, name, opts):
    json_mode = bool(getattr(opts, "json", False))
    try:
        action = opts.action
        if action == "waves":
            return _waves(root, name, opts, json_mode)
        if action == "signals":
            return _signals(root, name, opts, json_mode)
        if action == "value":
            return _value(root, name, opts, json_mode)
        if action == "extract":
            return _extract(root, name, opts, json_mode)
        if action == "windows":
            return _windows(root, name, opts, json_mode)
        if action == "fsm":
            return _fsm(root, name, opts, json_mode)
        if action == "wave":
            return _wave(root, name, opts, json_mode)
        if action == "diff":
            return _diff(root, name, opts, json_mode)
        raise LocalError("本地模式未实现 %s" % action)
    except (waves.WaveError, LocalError, KeyError, ValueError, ImportError,
            WaveSourceError) as exc:
        return _failure(exc, json_mode)


def _rows(root, name, entries) -> list:
    rows = []
    for entry in entries:
        row = {key: entry.get(key) for key in (
            "run", "path", "format", "case", "seed", "module", "variant",
            "attempt", "replay_status", "tag", "size", "mtime_ns")}
        if not entry.get("manifest"):
            row["fresh"] = "legacy"
            rows.append(row)
            continue
        try:
            full = waves._inside_work(root, name, str(entry.get("path") or ""))
        except waves.WaveError as exc:
            del exc
            row["fresh"] = "stale:path"
            rows.append(row)
            continue
        if not os.path.isfile(full):
            row["fresh"] = "missing"
        elif not waves.fresh(entry, full):
            row["fresh"] = "stale:mtime/size"
        else:
            row["fresh"] = "fresh"
        rows.append(row)
    return rows


def _waves(root, name, opts, json_mode):
    entries = waves.manifest_entries(waves.load_runs(root, name))
    wanted = waves._filters(opts)
    entries = [entry for entry in entries if waves._matches(entry, wanted)]
    if wanted.get("run") and not entries:
        raise waves.WaveError("NO_WAVE", "运行记录 %s 名下没有波形" % wanted["run"])
    rows = _rows(root, name, entries)
    if json_mode:
        return _json({"ok": True, "count": len(rows), "waves": rows}), 0
    lines = ["子系统 %s：共 %d 份波形（来源：wave_manifest）" % (name, len(rows))]
    for row in rows:
        lines.append("%s  %s  %s  case=%s seed=%s variant=%s attempt=%s  %s" % (
            row.get("path") or "-", row.get("run") or "-", row.get("format") or "-",
            row.get("case") or "-", row.get("seed") or "-",
            row.get("variant") or "-", row.get("attempt") or "-", row.get("fresh")))
        if row.get("replay_status"):
            lines[-1] += "  replay=%s" % row["replay_status"]
    if not rows:
        lines.append("（无）")
    return "\n".join(lines), 0


def _need(opts, field, message):
    value = getattr(opts, field, None)
    if value in (None, ""):
        raise LocalError(message)
    return value


def _signals(root, name, opts, json_mode):
    sel = waves.select(root, name, waves.load_runs(root, name), opts)
    source = _open_wave(sel["full"])
    try:
        info = source.info()
        found = source.signals(pattern=getattr(opts, "pattern", None),
                               limit=int(getattr(opts, "limit", 0) or 0))
        fp = _fp(root, name, sel, opts, "dbg signals")
    finally:
        source.close()
    rows = [{"hier": sig.hier, "width": sig.width, "type": sig.vtype} for sig in found]
    if json_mode:
        return _json({"ok": True, "format": info["format"],
                      "timescale": info["timescale"].label(), "signals": rows,
                      "fp": fp}), 0
    lines = ["%s（%s，timescale %s）：%d 个信号" % (
        sel["path"], info["format"], info["timescale"].label(), len(rows))]
    for row in rows:
        lines.append("%s  %dbit  %s" % (row["hier"], row["width"], row["type"]))
    if getattr(opts, "as_args", False):
        lines.insert(1, "args: " + " ".join("-s " + row["hier"] for row in rows[:40]))
    lines.append(_fp_text(fp))
    return "\n".join(lines), 0


def _value(root, name, opts, json_mode):
    signal = _need(opts, "signal", "value 需要 -s <信号>（或先 ctx set -s）")
    moment = _need(opts, "time", "value 需要 --time <时刻>")
    sel = waves.select(root, name, waves.load_runs(root, name), opts)
    source = _open_wave(sel["full"])
    try:
        tick = source.timescale.to_ticks(moment)
        hit = waves.resolve_hier(source, signal)
        if hit is None:
            raise waves.WaveError("MISSING_SIGNAL", "波形里没有信号：%s" % signal)
        raw = source.value(hit, tick)
        formatted = waves.decode(raw)
        fp = _fp(root, name, sel, opts, "dbg value")
        info = source.info()
    finally:
        source.close()
    payload = {"ok": True, "signal": hit, "requested": signal,
               "time": str(moment), "tick": tick, "raw": raw,
               "value": formatted, "missing": raw is None,
               "format": info["format"], "fp": fp}
    if json_mode:
        return _json(payload), 0
    if raw is None:
        first = "%s @ %s = missing（无 <= 该时刻的历史值，不补 0）" % (hit, moment)
    else:
        first = "%s @ %s = %s（原始 %s）" % (hit, moment, formatted, raw)
    lines = [first, "file: %s" % sel["path"], _fp_text(fp)]
    return "\n".join(lines), 0


def _diff(root, name, opts, json_mode):
    runs = waves.load_runs(root, name)
    entries = waves.manifest_entries(runs)
    from framework import dbg as dbgmod
    ctx = dbgmod._ctx_load(root, name)
    from_ctx = []
    run_ids = list(getattr(opts, "run", None) or [])
    cases = list(getattr(opts, "case", None) or [])
    seeds = list(getattr(opts, "seed", None) or [])
    # §4.3：显式切换 R 号不继承旧身份字段；显式 case/seed 优先，其次 ctx，最后未限定。
    if not run_ids:
        if not cases and ctx.get("case") is not None:
            cases = [str(ctx["case"])]
            from_ctx.append("case")
        if not seeds and ctx.get("seed"):
            seeds = [str(ctx["seed"])]
            from_ctx.append("seed")
    wanted = {}
    # 身份字段只认显式参数（或 dbg._apply_ctx 在未显式 --run 时已按 §4.3 继承的值）；
    # 显式 --run 时不得再回读 ctx 的 module/tag。
    for key in ("module", "tag"):
        value = getattr(opts, key, None)
        if value:
            wanted[key] = str(value)
    for key in ("variant", "attempt"):
        value = getattr(opts, key, None)
        if value:
            wanted[key] = str(value)
    entries = [entry for entry in entries if waves._matches(entry, wanted)]

    if len(run_ids) > 1 and len(cases) > 1:
        raise LocalError("diff 只允许一个维度重复：多 R 号共享一个 case，"
                         "或多 case 共享一个 R 号（禁隐式笛卡尔积）")
    if len(cases) > 1 and len(seeds) > 1:
        raise LocalError("diff 的 case 与 seed 不能同时重复（禁隐式笛卡尔积）")
    # 多 R 号时 seed 列表用于“显式声明跨 seed”，不当作每 R 的过滤条件。

    def _pool(rid=None, case=None, seed=None):
        pool = [entry for entry in entries
                if (rid is None or str(entry.get("run")) == str(rid))
                and (case is None or str(entry.get("case")) == str(case))
                and (seed is None or str(entry.get("seed")) == str(seed))]
        return pool

    def _unique(pool, hint):
        if len(pool) != 1:
            raise waves.WaveError(
                "AMBIGUOUS_WAVE",
                "匹配到 %d 份波形（%s），需用 --run/--case/--seed 精确指定"
                % (len(pool), hint),
                [waves._copyable(entry) for entry in pool])
        return pool[0]

    selected = []
    if run_ids:
        if len(run_ids) > 1:
            case = cases[0] if cases else None
            seed = seeds[0] if len(seeds) == 1 else None
            for rid in run_ids:
                selected.append(_unique(_pool(rid=rid, case=case, seed=seed),
                                        "run=%s" % rid))
        else:
            rid = run_ids[0]
            if cases:
                seed = seeds[0] if seeds else None
                for case in cases:
                    selected.append(_unique(_pool(rid=rid, case=case, seed=seed),
                                            "run=%s case=%s" % (rid, case)))
            elif seeds:
                for seed in seeds:
                    selected.append(_unique(_pool(rid=rid, seed=seed),
                                            "run=%s seed=%s" % (rid, seed)))
            else:
                pool = _pool(rid=rid, case=cases[0] if cases else None)
                selected.append(_unique(pool, "run=%s" % rid))
    elif cases:
        seed = seeds[0] if seeds else None
        for case in cases:
            selected.append(_unique(_pool(case=case, seed=seed),
                                    "case=%s（多 case 比较需共享同一个 R 号）" % case))
    elif seeds:
        for seed in seeds:
            selected.append(_unique(_pool(seed=seed), "seed=%s" % seed))
    else:
        raise LocalError("diff 需要至少两份波形：重复 --run R001 --run R002、"
                         "同一运行重复 --case 1 --case 2，或跨 seed 显式给 --seed + --allow-cross-seed")
    if len(selected) < 2:
        raise LocalError("diff 需要至少两份波形（当前 %d）" % len(selected))
    if len(run_ids) > 1 and len({str(e.get("case") or "") for e in selected}) > 1:
        raise LocalError("跨多个 R 号比较要求同一 case（多 case 只在同一 R 号内比较）")
    if not run_ids and len({str(e.get("run") or "") for e in selected}) > 1:
        raise LocalError("同一组多 case 比较要求共享同一个 R 号")
    paths = [entry.get("path") for entry in selected]
    if len(set(paths)) != len(paths):
        raise LocalError("diff 拒绝重复同一波形：%s" % paths)
    seed_set = {str(entry.get("seed") or "") for entry in selected}
    if len(seed_set) > 1:
        if not getattr(opts, "allow_cross_seed", False):
            raise LocalError("diff 默认不允许跨 seed 比较：显式给 --seed 并加 --allow-cross-seed")
        if not seeds:
            raise LocalError("跨 seed 比较必须显式重复 --seed")
    opts._inherited = list(getattr(opts, "_inherited", []) or []) + from_ctx
    sources, specs = [], []
    from eda_mcp import diffwave
    for entry in selected:
        full = waves._inside_work(root, name, str(entry.get("path") or ""))
        if not os.path.isfile(full):
            raise waves.WaveError("STALE_WAVE", "波形不存在：%s" % entry.get("path"))
        if not waves.fresh(entry, full):
            raise waves.WaveError("STALE_WAVE", "波形已变更：%s" % entry.get("path"))
        sources.append(_open_wave(full))
        specs.append(entry)
    try:
        module = diffwave
        # §4.3 的 --start/--end 必须在本地生效：按第一份文件的时间轴换算成
        # compare_sources 的公共最小单位 tick；不能静默丢弃（窗口外的分歧不得进结果）。
        target_fs = min(source.timescale.tick_fs for source in sources)
        window = {}
        for key in ("start", "end"):
            given = getattr(opts, key, None)
            if given is not None:
                factor = int(sources[0].timescale.tick_fs / target_fs)
                window[key] = sources[0].timescale.to_ticks(given) * factor
        result = module.compare_sources(
            sources, signals=list(getattr(opts, "signal", None) or []) or None,
            signal_filter=getattr(opts, "filter", None),
            clock=getattr(opts, "clock", None),
            start=window.get("start"), end=window.get("end"),
            edge=getattr(opts, "edge", None) or "posedge",
            sample=getattr(opts, "sample", "post"),
            max_report=int(getattr(opts, "max_report", 50) or 50))
        if result.get("status") != "ok":
            code = str(result.get("reason") or "NOT_COMPARABLE").upper()
            raise waves.WaveError(code, result.get("detail") or "不可比较", [])
    finally:
        for source in sources:
            source.close()
    inputs = []
    for entry in specs:
        run = next((item for item in runs if item.get("id") == entry.get("run")), None)
        inputs.append({"fp": waves.fp_for(
            {"entry": entry, "run": entry.get("run"), "path": entry.get("path"),
             "full": "", "format": entry.get("format") or ""},
            run, opts, ctx_rev=_ctx_rev(root, name),
            backend_version_text=waves.backend_version(),
            sampling=("clock_edge:%s:%s" % (getattr(opts, "edge", None) or "posedge",
                                            getattr(opts, "sample", "post"))
                      if getattr(opts, "clock", None) else "event_merge"),
            tool="dbg diff")})
    out_dir = os.path.join(root, name, "work", "dbg")
    os.makedirs(out_dir, exist_ok=True)
    sidecar = _evidence_target(out_dir, "diff_%d_files" % len(selected)) + ".json"
    payload = dict(result)
    payload.update({"ok": True, "inputs": inputs,
                    "cross_seed": len(seeds) > 1,
                    "file": os.path.relpath(sidecar, root).replace(os.sep, "/")})
    _publish_json(sidecar, payload)
    if json_mode:
        return _json(payload), 0
    first = result.get("first_divergence")
    window_text = "窗口 [%s, %s)" % (result["window"]["start"], result["window"]["end"])
    if first is None:
        lines = ["没有发现分歧（compared=%s，%s）→ %s" % (
            result.get("compared"), window_text, payload["file"])]
    else:
        lines = ["首分歧时刻 %s（compared=%s 份信号，分歧 %s 条，%s）→ %s" % (
            first, result.get("compared"), result.get("diverging_signals"),
            window_text, payload["file"])]
        for row in (result.get("signals") or [])[:10]:
            lines.append("  %s @ %s： %s" % (
                row["hier"], row["time"],
                " | ".join("file%d=%s" % (index + 1, value)
                           for index, value in enumerate(row["values"]))))
        if result.get("truncated_report"):
            lines.append("  …更多分歧信号见 JSON")
    lines.append(_fp_text(inputs[0]["fp"]))
    return "\n".join(lines), 0


_CHAR = {"b0": "0", "b1": "1", "bx": "x", "bz": "z"}


def _segments(changes, begin, end):
    breaks = sorted({begin} | {tick for tick, _value in changes if begin < tick < end})
    points = breaks + [end]
    segments = []
    for index in range(len(breaks)):
        start, stop = points[index], points[index + 1]
        value = None
        for tick, item in changes:
            if tick <= start:
                value = item
            else:
                break
        segments.append((start, stop, value))
    return segments


def _clock_period(source, clock):
    """时钟整周期：优先用同向沿（posedge→posedge）的间隔，否则用两次跳变 ×2。"""
    wave = source.wave([clock], 0, None)[0]
    if not wave.found:
        raise waves.WaveError("MISSING_SIGNAL", "波形里没有时钟：%s" % clock)
    module = _module("sampling")
    edges = [tick for tick, _pre, _post in module.find_edges(
        wave.changes, int(source.info().get("start_time") or 0),
        int(source.info().get("end_time") or 0) + 1, "posedge")]
    if len(edges) >= 2:
        diffs = sorted(b - a for a, b in zip(edges, edges[1:]) if b > a)
        if diffs:
            return diffs[len(diffs) // 2]
    times = [tick for tick, _value in wave.changes]
    diffs = sorted(b - a for a, b in zip(times, times[1:]) if b > a)
    if not diffs:
        raise LocalError("无法从 %s 的变化推断周期（请给 --start/--end）" % clock)
    return diffs[len(diffs) // 2] * 2


def _wave(root, name, opts, json_mode):
    requested = list(getattr(opts, "signal", None) or [])
    if not requested:
        raise LocalError("wave 需要 -s <信号>（可重复；或先 ctx set -s）")
    sel = waves.select(root, name, waves.load_runs(root, name), opts)
    source = _open_wave(sel["full"])
    try:
        info = source.info()
        if getattr(opts, "start", None) is not None or getattr(opts, "end", None) is not None:
            begin = source.timescale.to_ticks(opts.start) if opts.start is not None else 0
            end = (source.timescale.to_ticks(opts.end) if opts.end is not None
                   else int(info.get("end_time") or 0) + 1)
        else:
            moment = _need(opts, "time", "wave 需要 -t <时刻> -c <周期数>，或 --start/--end")
            clock = getattr(opts, "clock", None)
            if not clock:
                raise LocalError("-t/-c 需要 --clock 以推断周期（或用 --start/--end）")
            period = _clock_period(source, clock)
            begin = source.timescale.to_ticks(moment)
            end = begin + max(1, int(getattr(opts, "cycles", 20) or 20)) * period
            end = min(end, int(info.get("end_time") or end) + 1)
        if end <= begin:
            raise LocalError("wave 窗口无效：start=%s end=%s" % (begin, end))
        wavedrom = _module("wavedrom")
        diagrams = wavedrom.wave_from_source(
            source, requested, begin, end,
            clock=getattr(opts, "clock", None))["signal"]
        wide = []
        for wanted in requested:
            hit = source.wave([wanted], begin, end)[0]
            if not hit.found:
                raise waves.WaveError("MISSING_SIGNAL", "波形里没有信号：%s" % wanted)
            if hit.width > 32:
                wide.append(hit.resolved or wanted)
        flips = None
        if getattr(opts, "summary", None) == "flip":
            flips = {}
            for wanted in requested:
                hit = source.wave([wanted], begin, end)[0]
                flips[hit.resolved or wanted] = [
                    {"time": tick, "value": value} for tick, value in hit.changes
                    if begin < tick < end]
        fp = _fp(root, name, sel, opts, "dbg wave", sampling="event_segments")
    finally:
        source.close()
    case = str(getattr(opts, "case", None) or 0)
    label = "".join(ch if (ch.isalnum() or ch in "._-") else "_"
                    for ch in "_".join(item.split(".")[-1] for item in requested))[:50]
    out_dir = os.path.join(root, name, "work", "dbg")
    os.makedirs(out_dir, exist_ok=True)
    stem = _evidence_target(out_dir, "case%s_%s" % (case, label or "wave"))
    sidecar = stem + ".json"
    payload = {"ok": True, "file": os.path.relpath(sidecar, root).replace(os.sep, "/"),
               "signal": diagrams, "window": {"start": begin, "end": end},
               "timescale": source.timescale.label(), "format": info["format"],
               "width_truncated_labels": wide,
               "data_note": "宽总线完整值保留在 data 中；标签是否缩短不改变导出数据",
               "fp": fp}
    if flips is not None:
        flip_path = stem + "_flips.json"
        _publish_json(flip_path, {"window": payload["window"], "signals": flips})
        payload["summary"] = "flip"
        payload["flips_file"] = os.path.relpath(flip_path, root).replace(os.sep, "/")
        payload["flips"] = flips
    _publish_json(sidecar, payload)
    if json_mode:
        return _json(payload), 0
    lines = ["已写入 %s（窗口 %s~%s，timescale %s）" % (
        payload["file"], begin, end, payload["timescale"])]
    for entry in diagrams[:6]:
        lines.append("  %s: %s" % (entry["name"], entry["wave"][:60]))
    if wide:
        lines.append("提示：宽总线 %s 的完整值保留在 data 中（标签不改变数据）" % ", ".join(wide))
    if payload.get("flips") is not None:
        total = sum(len(items) for items in payload["flips"].values())
        lines.append("翻转段摘要：%d 个翻转，明细 %s" % (total, payload["flips_file"]))
        for sig_name, items in list(payload["flips"].items())[:4]:
            for item in items[:4]:
                lines.append("  %s @ %s = %s" % (sig_name, item["time"], item["value"]))
    lines.append(_fp_text(fp))
    return "\n".join(lines), 0


def _fsm(root, name, opts, json_mode):
    signal = _need(opts, "signal", "fsm 需要 -s <状态寄存器>")
    sel = waves.select(root, name, waves.load_runs(root, name), opts)
    source = _open_wave(sel["full"])
    try:
        begin = (source.timescale.to_ticks(opts.start)
                 if getattr(opts, "start", None) is not None else None)
        end = (source.timescale.to_ticks(opts.end)
               if getattr(opts, "end", None) is not None else None)
        module = _module("fsm")
        clock = getattr(opts, "clock", None)
        edge = getattr(opts, "edge", None)
        if not clock and edge is not None:
            raise LocalError("fsm 没有 --clock 时不能指定 --edge（沿参数只用于时钟模式）")
        try:
            result = module.state_transitions(
                source, signal, clock=clock, edge=edge,
                start=begin, end=end, sample=getattr(opts, "sample", "post"),
                limit=int(getattr(opts, "limit", 200) or 200))
        except KeyError as exc:
            raise waves.WaveError("MISSING_SIGNAL", str(exc)) from exc
        fp = _fp(root, name, sel, opts, "dbg fsm",
                 sampling=("%s:%s" % (result["sampling"], result["sample"])
                           if result["sampling"] == "clock_edge"
                           else result["sampling"]))
    finally:
        source.close()
    case = str(getattr(opts, "case", None) or 0)
    out_dir = os.path.join(root, name, "work", "dbg")
    os.makedirs(out_dir, exist_ok=True)
    label = waves.decode(result["signal"]) if isinstance(result["signal"], str) else "state"
    label = "".join(ch if (ch.isalnum() or ch in "._-") else "_" for ch in str(label))[:40]
    sidecar = _evidence_target(out_dir, "case%s_fsm_%s" % (case, label or "state")) + ".json"
    payload = dict(result)
    payload.update({"ok": True, "fp": fp,
                    "timescale": source.timescale.label(),
                    "file": os.path.relpath(sidecar, root).replace(os.sep, "/")})
    _publish_json(sidecar, payload)
    if json_mode:
        return _json(payload), 0
    lines = ["状态寄存器 %s（sampling=%s，edge=%s）窗口 %s~%s：值变 %d 次、转移 %d 种、"
             "X 进入 %d 次 → %s" % (
                 result["signal"], result["sampling"], result["edge"],
                 result["window"]["start"], result["window"]["end"],
                 result["changes"], result["count"], result["x_entries"],
                 payload["file"])]
    for row in (result.get("transitions") or [])[:12]:
        lines.append("  %s → %s  ×%s  首现 %s" % (
            row["from"], row["to"], row["count"], row["first_time"]))
    if result.get("truncated"):
        lines.append("警告：转移表达到 --limit，显示被截断（truncated=true）")
    lines.append(_fp_text(fp))
    return "\n".join(lines), 0


def _windows(root, name, opts, json_mode):
    expr = _need(opts, "expr", "windows 需要 --expr <布尔表达式>")
    sel = waves.select(root, name, waves.load_runs(root, name), opts)
    source = _open_wave(sel["full"])
    try:
        info = source.info()
        begin = (source.timescale.to_ticks(opts.start)
                 if getattr(opts, "start", None) is not None
                 else int(info.get("start_time") or 0))
        end = (source.timescale.to_ticks(opts.end)
               if getattr(opts, "end", None) is not None
               else max(1, int(info.get("end_time") or 0)))
        minimum = (source.timescale.to_ticks(opts.min_duration)
                   if getattr(opts, "min_duration", None) else 0)
        module = _module("timequery")
        result = module.find_time_windows(source, expr, begin, end,
                                          min_duration=minimum,
                                          max_hits=int(getattr(opts, "limit", 200) or 200))
        if result.get("status") != "ok":
            error = result.get("error_type") or "windows_error"
            message = result.get("error") or "windows 未成功"
            if error == "signal_not_found":
                raise waves.WaveError("MISSING_SIGNAL", message)
            raise LocalError("%s: %s" % (error, message))
        fp = _fp(root, name, sel, opts, "dbg windows",
                 sampling="event_scan:%s" % expr)
    finally:
        source.close()
    case = str(getattr(opts, "case", None) or 0)
    out_dir = os.path.join(root, name, "work", "dbg")
    os.makedirs(out_dir, exist_ok=True)
    sidecar = _evidence_target(out_dir, "case%s_windows" % case) + ".json"
    payload = dict(result)
    payload.update({"ok": True, "file": os.path.relpath(sidecar, root).replace(os.sep, "/"),
                    "fp": fp, "timescale": source.timescale.label()})
    _publish_json(sidecar, payload)
    if json_mode:
        return _json(payload), 0
    rel = payload["file"]
    lines = ["区间 %d 条，不可决 %s（窗口 %s~%s，timescale %s）→ %s" % (
        result.get("total_hits", 0), result.get("undecidable_time", 0),
        result["window"]["start"], result["window"]["end"],
        source.timescale.label(), rel)]
    for hit in (result.get("hits") or [])[:10]:
        lines.append("  [%s, %s) 持续 %s%s" % (
            hit["start"], hit["end"], hit["duration"],
            "（窗口末端仍成立）" if hit.get("open_ended") else ""))
    if len(result.get("hits") or []) > 10:
        lines.append("  …其余 %d 条见 JSON" % (len(result["hits"]) - 10))
    if result.get("truncated"):
        lines.append("警告：命中数达到 --limit，结果被截断（truncated=true，不代表无更多命中）")
    lines.append(_fp_text(fp))
    return "\n".join(lines), 0


def _extract(root, name, opts, json_mode):
    from framework import dbg
    clock = _need(opts, "clock", "extract 需要 --clock <时钟>（或先 ctx set --clock）")
    known = dbg.node_names(root, name)
    if not known:
        raise LocalError("在 flow_doc/%s_flow.md 里取不到节点表（行 2 的「节点表」章节）" % name)
    pairs = []
    for item in (getattr(opts, "node", None) or []):
        if "=" not in item:
            raise LocalError("--node 需要 节点名=层次路径 形式：%r" % item)
        node, hier = (part.strip() for part in item.split("=", 1))
        if node not in known:
            raise LocalError("节点名不在行 2 节点表里：%s（节点表里有：%s）"
                             % (node, "、".join(known)))
        pairs.append((node, hier))
    sel = waves.select(root, name, waves.load_runs(root, name), opts)
    source = _open_wave(sel["full"])
    try:
        begin = (source.timescale.to_ticks(opts.start)
                 if getattr(opts, "start", None) is not None else None)
        end = (source.timescale.to_ticks(opts.end)
               if getattr(opts, "end", None) is not None else None)
        module = _module("sampling")
        config = module.SampleConfig(
            edge=getattr(opts, "edge", "posedge") or "posedge",
            sample=getattr(opts, "sample", "post") or "post",
            valid_sample=getattr(opts, "valid_sample", "pre") or "pre",
            valid=getattr(opts, "valid", None),
        )
        try:
            result = module.extract(source, clock, pairs, begin, end, config)
        except KeyError as exc:
            raise waves.WaveError("MISSING_SIGNAL", str(exc)) from exc
        fp = _fp(root, name, sel, opts, "dbg extract",
                 sampling=result["sample_semantics"])
        info = source.info()
    finally:
        source.close()
    case = str(getattr(opts, "case", None) or 0)
    out_dir = os.path.join(root, name, "work", "dbg")
    os.makedirs(out_dir, exist_ok=True)
    csv_path = _evidence_target(out_dir, "case%s_extract" % case) + ".csv"
    rows = module.csv_rows(result)
    _publish_csv(csv_path, rows)
    rel = os.path.relpath(csv_path, root).replace(os.sep, "/")
    payload = {"ok": True, "file": rel, "samples": result["beats"],
               "edges": result["edges"], "skipped": result["skipped"],
               "edge": result["edge"], "sample_semantics": result["sample_semantics"],
               "timescale": result["timescale"], "window": result["window"],
               "nodes": result["nodes"], "format": info["format"], "fp": fp,
               "truncated": False, "preview": rows[1:4],
               "preview_omitted": result["beats"] > 3}
    if json_mode:
        return _json(payload), 0
    skipped = result["skipped"]
    lines = [
        "导出完成：%d 拍（时钟沿 %d 个；edge=%s，%s）→ %s" % (
            result["beats"], result["edges"], result["edge"],
            result["sample_semantics"], rel),
        "跳过：valid=0 %d、valid x/z %d、valid 无历史值 %d、节点无历史值 %d、节点 x/z %d" % (
            skipped["valid_zero"], skipped["valid_xz"], skipped["valid_missing"],
            skipped["node_missing"], skipped["node_xz"]),
        "timescale=%s 窗口=[%s,%s)" % (result["timescale"],
                                       result["window"]["start"],
                                       result["window"]["end"]),
        _fp_text(fp),
    ]
    for row in rows[1:4]:
        lines.append("  " + ",".join(row))
    if result["beats"] > 3:
        lines.append("  …其余 %d 拍见 CSV" % (result["beats"] - 3))
    return "\n".join(lines), 0


def doctor(root, opts):
    items = waves.doctor_items(root)
    failed = [item for item in items if item["status"] == "fail"]
    if getattr(opts, "json", False):
        return _json({"ok": not failed, "env": items}), (1 if failed else 0)
    lines = ["本地开源调试环境："]
    for item in items:
        lines.append("[%-4s] %-10s %s" % (item["status"], item["name"], item["detail"]))
    state = "ok" if not failed else "fail（%d 项）" % len(failed)
    lines.append("结论：" + state)
    return "\n".join(lines), (1 if failed else 0)
