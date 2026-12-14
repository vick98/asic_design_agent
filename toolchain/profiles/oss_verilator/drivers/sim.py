"""开源剖面仿真驱动：Verilator 本机编译 + 按用例逐个进程执行（P1b）。

日志协议（框架 parse 只认这些行）：
  TOOL_VERSION sim <版本首行>
  VARIANT_COMPILE variant=<v> defines=<csv> rc=<rc>
  CASE_RUN module=<m> variant=<v> case=<c> seed=<s> attempt=<primary|replay> rc=<rc> log=<rel>
  TB_MARK <逐例日志里的真实 TB 标记行（[CASE_START] / [CASE_END] / RESULT : PASS|FAIL）>
  WAVE module=<m> variant=<v> case=<c> seed=<s> attempt=<a> path=<rel>
  COMPILE_FAIL / WALL_TIMEOUT（传输层超时）

R1c：CASE_RUN 只记录“调度与进程退出”的事实；完成身份必须由 TB_MARK 证明——
起止各一次、顺序正确、标记对应被调度用例、结束有唯一 RESULT、进程正常退出。
不再由调度器自己打印的 CASE_BEGIN/CASE_END 自我认证。

约定：每个变体只编译一次；每个 case×seed 一个进程；seed 由 +SEED 与 +verilator+seed 成对下发；
不使用 --bbox-sys。波形格式 fst 用 --trace-fst + TB_DUMP_FST，vcd 用 --trace。
"""

import os
import hashlib
import json
import re
import shlex

CASE_SCHEDULER = True
REPLAY = True
REJECT_SEED_ZERO = True
WAVE_FORMATS = ("fst", "vcd")
# R1d：覆盖率采集尚未适配。入口显式拒绝，不生成可被误用的覆盖率标志或通过证据。
SUPPORTS_COVERAGE = False
COVERAGE_UNSUPPORTED = ("OSS 剖面暂不支持 --coverage：覆盖率采集尚未适配；"
                        "不生成覆盖率标志或通过证据，闸门阈值不变")


def workdir(profile, scenario, sys_name, module):
    root = profile["local_root"].rstrip("/")
    if scenario == "pubip":
        return "%s/pub_code/work/%s" % (root, module)
    if scenario == "module":
        return "%s/%s/work/%s" % (root, sys_name, module)
    if scenario == "sys":
        return "%s/%s/work" % (root, sys_name)
    raise ValueError("未知 scenario：%s" % scenario)


def filelist(profile, scenario, sys_name, module):
    root = profile["local_root"].rstrip("/")
    if scenario == "pubip":
        return "%s/pub_code/testbench/%s/%s_tb.f" % (root, module, module)
    if scenario == "module":
        return "%s/%s/testbench/%s/%s_tb.f" % (root, sys_name, module, module)
    return "%s/%s/testbench/%s_tb.f" % (root, sys_name, sys_name)


def dut_sources(profile, scenario, sys_name, module):
    """DUT 源文件：Verilator 5.048 没有 --libext，所以显式给源文件而不是 -y 库目录。"""
    root = profile["local_root"].rstrip("/")
    found = []
    if scenario == "pubip":
        candidates = ["%s/pub_code/%s.v" % (root, module),
                      "%s/pub_code/%s.sv" % (root, module)]
    elif scenario == "module":
        candidates = ["%s/%s/rtl/%s.v" % (root, sys_name, module),
                      "%s/%s/rtl/%s.sv" % (root, sys_name, module)]
    else:
        rtl = "%s/%s/rtl" % (root, sys_name)
        candidates = sorted(
            os.path.join(rtl, name) for name in os.listdir(rtl)
            if name.endswith((".v", ".sv"))) if os.path.isdir(rtl) else []
        pub = "%s/pub_code" % root
        if os.path.isdir(pub):
            candidates += sorted(os.path.join(pub, name) for name in os.listdir(pub)
                                if name.endswith((".v", ".sv")))
    for path in candidates:
        if os.path.isfile(path):
            found.append(path)
    return found


def _module_name(scenario, sys_name, module):
    return module or sys_name


def _top_name(scenario, module, sys_name):
    del scenario
    return (_module_name("pubip" if module else "sys", sys_name, module))


def _baked_prefixes(path, sys_name):
    """`.f` 里烘死的绝对根（tb_gen 生成时写入），逐段替换成当前 local_root。"""
    if not os.path.isfile(path):
        return []
    # R1b：系统级绝对清单是 <root>/<sys>/testbench/<平台>/…，必须先把 /<sys>/ 当锚点，
    # 否则会先命中 /testbench/、把 <sys> 也从路径里换掉（换成 <root>/testbench/… 后找不到平台）。
    hints = ["/%s/" % sys_name] if sys_name else []
    hints += ["/tb_common/", "/pub_code/", "/testbench/"]
    prefixes = set()
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            text = line.strip()
            if text.startswith("+incdir+"):
                text = text[len("+incdir+"):]
            if not text.startswith("/"):
                continue
            for hint in hints:
                index = text.find(hint)
                if index > 0:
                    prefixes.add(text[:index])
                    break
    return sorted(prefixes)


def _rewrite_filelist(path, local_root, work, sys_name):
    """派生编译清单：把烘死的绝对根改写成 local_root，并重定基准到 run 目录。

    R2a 起清单副本放在 <work>/run_<id>/tb_local.f（-F 以清单文件目录为基准）。
    tb-gen 生成的清单是相对 <work> 写的（../testbench、../../tb_common），
    所以相对路径要统一加一层 ../ 才是相对 run 目录；绝对路径只做根替换。
    """
    target = "%s/tb_local.f" % work
    prefixes = _baked_prefixes(path, sys_name)
    exprs = ["-e %s" % shlex.quote("s|%s|%s|g" % (prefix, local_root))
             for prefix in prefixes if prefix]
    exprs.append("-e %s" % shlex.quote("s|^+incdir+\\([^/]\\)|+incdir+../\\1|"))
    exprs.append("-e %s" % shlex.quote("s|^\\([^#+/]\\)|../\\1|"))
    return ("sed %s %s > %s || { echo COMPILE_FAIL; exit 2; }"
            % (" ".join(exprs), shlex.quote(path), shlex.quote(target)))


def _trace_flags(wave, wave_format):
    """(编译选项, 额外 define)。off 不带 trace；on-fail 带 trace 供运行时重放。"""
    if wave == "off":
        return [], []
    if wave_format == "fst":
        return ["--trace-fst"], ["TB_DUMP_FST"]
    if wave_format == "vcd":
        return ["--trace"], []
    raise ValueError("未知 wave_format：%s" % wave_format)


def _ext(wave_format):
    return ".fst" if wave_format == "fst" else ".vcd"


def _compile_line(profile, scenario, sys_name, module, variant, defines, wave,
                  wave_format, extra, run_dir=None):
    # R2a：编译目录与编译清单都落在本次运行的 run_<id>/，不与其他运行共享。
    work = run_dir or workdir(profile, scenario, sys_name, module)
    trace_flags, trace_defs = _trace_flags(wave, wave_format)
    all_defs = list(defines or ()) + list(extra or ()) + trace_defs
    if wave != "off":
        # DEBUG_CODE_EN 才把 TB_CASE_BEGIN 里的 dump 块编进来（tb_define.svh 约定）。
        all_defs.append("DEBUG_CODE_EN")
    top = _module_name(scenario, sys_name, module) + "_sim_top"
    obj = "%s/obj_%s" % (work, variant)
    parts = ["verilator", "--binary", "--timing", "-Wno-fatal",
             "--top-module", top, "-Mdir", obj, "-o", "sim_" + variant]
    parts += trace_flags
    parts += ["+define+" + item for item in all_defs]
    # R1b：tb-gen 生成的清单是相对 <sys>/work 的路径；-F 让 Verilator 以清单文件为基准
    # 解析相对路径（-f 以当前目录为基准，会把 ../testbench、../../tb_common 解析错）。
    parts += ["-F", "%s/tb_local.f" % work]
    parts += dut_sources(profile, scenario, sys_name, module)
    return " ".join(parts)


def _run_lines(profile, scenario, sys_name, module, variant, case, seed, attempt,
               dump, wave_format, wall, timeout_us, wave=True, wave_id=""):
    work = workdir(profile, scenario, sys_name, module)
    root = profile["local_root"].rstrip("/")
    ext = _ext(wave_format)
    module_name = _module_name(scenario, sys_name, module)
    # §6.4/6.5：每次运行独立波形子目录，目录名由运行分配（不含 R 号），旧记录不被覆盖。
    base = "%s/waves%s" % (work, ("/" + wave_id) if wave_id else "")
    # R2a：逐例日志与可执行文件也在本次运行的 run_<id>/ 里；重放指向同一目录。
    run = "%s/%s" % (work, wave_id) if wave_id else work
    prefix = "%s/%s_%s_%s_seed%s" % (base, module_name, variant, case, seed)
    log = "%s/%s_%s_%s_seed%s.log" % (run, attempt, variant, case, seed)
    rel_prefix = os.path.relpath(prefix, root).replace(os.sep, "/")
    rel_log = os.path.relpath(log, root).replace(os.sep, "/")
    plus = ["+TC=tc_%s" % case, "+SEED=%s" % seed, "+verilator+seed+%s" % seed,
            "+DUMP=%d" % (1 if dump else 0), "+WAVE_FILE=%s" % prefix]
    if timeout_us:
        plus.append("+TB_TIMEOUT_US=%s" % timeout_us)
    binary = "%s/obj_%s/sim_%s" % (run, variant, variant)
    lines = [
        "rm -f %s" % shlex.quote(prefix + ext),
        "( cd %s && timeout %d %s %s > %s 2>&1 )" % (
            shlex.quote(work), int(wall), shlex.quote(binary),
            " ".join(plus), shlex.quote(log)),
        "run_rc=$?",
        # R1c：这里只报“调度了什么、进程怎么退出”的事实；完成与否由 parse 从
        # 逐例日志里的真实 TB 标记判定，不用调度器自己打印的 CASE_* 自我认证。
        'echo "CASE_RUN module=%s variant=%s case=%s seed=%s attempt=%s rc=$run_rc log=%s"' % (
            module_name, variant, case, seed, attempt, rel_log),
        "grep -E %s %s 2>/dev/null | sed 's/^/TB_MARK /' || true" % (
            shlex.quote(r"\[CASE_START\]|\[CASE_END\]|RESULT[[:space:]]*:|ERROR[[:space:]]*:"),
            shlex.quote(log)),
    ]
    if wave and ext:
        lines.append(
            'if [ -f %s ]; then echo "WAVE module=%s variant=%s case=%s seed=%s attempt=%s path=%s"; fi'
            % (shlex.quote(prefix + ext), module_name, variant, case, seed, attempt,
               rel_prefix + ext))
    return lines


def _groups(selected, cases):
    variants = {}
    for row in cases or ():
        variants.setdefault(row["variant"], list(row.get("defines") or []))
    groups = {}
    for module, variant, case, seed in selected or ():
        groups.setdefault(variant, []).append((case, seed))
    return {key: value for key, value in groups.items() if value}, variants


def remote_script(profile, scenario, sys_name, module, wave="off", coverage=False,
                  compile_only=False, tc="", seed="", seeds=None, wall=3600,
                  timeout_us="", defines=(), cases=None, selected=None,
                  wave_format="fst", wave_id=""):
    del tc
    if coverage:
        # 不是静默忽略：明确拒绝，连编译行都不下发。
        return "echo \"COVERAGE_UNSUPPORTED %s\"\nexit 2\n" % COVERAGE_UNSUPPORTED
    root = profile["local_root"].rstrip("/")
    work = workdir(profile, scenario, sys_name, module)
    source = filelist(profile, scenario, sys_name, module)
    if not os.path.isfile(source):
        return "echo FILELIST_MISSING path=%s\nexit 2\n" % source
    # R2a：同一次运行的编译清单、编译目录与逐例日志都在 run_<id>/ 内。
    run_dir = "%s/%s" % (work, wave_id) if wave_id else work
    groups, variants = _groups(selected, cases)
    # R1a：请求宏的“宏名 → 原始赋值”只解析一次。变体匹配看宏名；传给编译器的宏
    # 用请求里的原始赋值，不能因为名字属于变体就丢掉配置值。
    requested = {}
    for item in (defines or ()):
        requested[item.split("=", 1)[0]] = item

    def variant_defines(variant):
        return [requested.get(name, name) for name in variants.get(variant, [])]

    extra = [item for item in (defines or ())
             if item.split("=", 1)[0] not in variants]
    lines = [
        "set -u",
        'echo "TOOL_VERSION sim $(verilator --version 2>&1 | head -n 1)"',
        "cd %s" % shlex.quote(root),
        "mkdir -p %s %s/waves %s" % (shlex.quote(work), shlex.quote(work),
                                        shlex.quote(run_dir))
        + ((" %s/waves/%s" % (shlex.quote(work), shlex.quote(wave_id))) if wave_id else ""),
        _rewrite_filelist(source, root, run_dir, sys_name),
    ]
    for variant, items in sorted(groups.items()):
        lines.append("mkdir -p %s/obj_%s" % (shlex.quote(run_dir), variant))
        variant_defs = variant_defines(variant)
        lines.append(_compile_line(profile, scenario, sys_name, module, variant,
                                   variant_defs, wave, wave_format, extra,
                                   run_dir=run_dir))
        lines.append("compile_rc=$?")
        lines.append('if [ "$compile_rc" -ne 0 ]; then echo COMPILE_FAIL; exit 2; fi')
        lines.append('echo "VARIANT_COMPILE variant=%s defines=%s rc=$compile_rc"'
                     % (variant, ",".join(variant_defs) or "-"))
    if compile_only:
        lines.append("echo COMPILE_ONLY")
        return "\n".join(lines) + "\n"
    dump = {"off": 0, "all": 1, "on-fail": 0}.get(wave, 0)
    for variant, items in sorted(groups.items()):
        for case, one_seed in items:
            lines.extend(_run_lines(profile, scenario, sys_name, module, variant,
                                    case, one_seed, "primary", dump,
                                    wave_format, wall, timeout_us,
                                    wave_id=wave_id))
    return "\n".join(lines) + "\n"


def replay_script(profile, scenario, sys_name, module, wave="on-fail",
                  wave_format="fst", failed=None, wall=3600, timeout_us="",
                  wave_id="", **_kwargs):
    """on-fail 重放：复用同一 obj/同一可执行文件，只打开 +DUMP，不重新编译。"""
    root = profile["local_root"].rstrip("/")
    work = workdir(profile, scenario, sys_name, module)
    base = "%s/waves%s" % (work, ("/" + wave_id) if wave_id else "")
    run_dir = "%s/%s" % (work, wave_id) if wave_id else work
    lines = ["set -u", "cd %s" % shlex.quote(root),
             "mkdir -p %s %s" % (shlex.quote(base), shlex.quote(run_dir))]
    for item in failed or ():
        variant = item.get("variant") or "base"
        lines.extend(_run_lines(profile, scenario, sys_name, module, variant,
                                item["case"], str(item.get("seed") or ""), "replay",
                                1, wave_format, wall, timeout_us,
                                wave_id=wave_id))
    return "\n".join(lines) + "\n"


def _kv(text):
    return dict(item.split("=", 1) for item in text.split() if "=" in item)


CASE_END_COUNTS_RE = re.compile(r"\s+pass=(\d+)\s+fail=(\d+)\s*$")


def _case_marks(raw_lines):
    """逐例日志里的真实 TB 标记：[(kind, 行序, 名字/结果, pass, fail)…]。"""
    marks = []
    for index, line in enumerate(raw_lines):
        start = line.find("[CASE_START]")
        end = line.find("[CASE_END]")
        matched = re.search(r"RESULT\s*:\s*(PASS|FAIL)", line)
        failed = re.match(r"ERROR\s*:", line.strip())
        if start >= 0:
            marks.append(("start", index,
                          line[start + len("[CASE_START]"):].strip(), 0, 0))
        elif end >= 0:
            name = line[end + len("[CASE_END]"):].strip()
            counts = CASE_END_COUNTS_RE.search(name)
            pass_n = int(counts.group(1)) if counts else 0
            fail_n = int(counts.group(2)) if counts else 0
            name = CASE_END_COUNTS_RE.sub("", name).strip()
            marks.append(("end", index, name, pass_n, fail_n))
        elif matched:
            marks.append(("result", index, matched.group(1), 0, 0))
        elif failed:
            # R2b：稳定检查点 = 去掉时间戳后的 ERROR 文本（时间/路径不参与签名）。
            text = re.sub(r"^ERROR:\s+\S+\s+-\s+", "", line.strip())
            marks.append(("error", index, text, 0, 0))
    return marks


def _case_problems(run, marks):
    """起止各一次、顺序正确、标记对得上被调度用例、结束有唯一 RESULT。"""
    problems = []
    starts = [item for item in marks if item[0] == "start"]
    ends = [item for item in marks if item[0] == "end"]
    results = [item for item in marks if item[0] == "result"]
    if len(starts) != 1:
        problems.append("CASE_START 出现 %d 次（应恰好 1 次）" % len(starts))
    if len(ends) != 1:
        problems.append("CASE_END 出现 %d 次（应恰好 1 次）" % len(ends))
    if len(results) != 1:
        problems.append("RESULT 出现 %d 次（应恰好 1 次）" % len(results))
    if starts and ends:
        if starts[0][1] >= ends[0][1]:
            problems.append("CASE_END 不在 CASE_START 之后")
        if starts[0][2] != ends[0][2]:
            problems.append("CASE_START/CASE_END 标记名不一致：%r / %r"
                            % (starts[0][2], ends[0][2]))
        scheduled = str(run.get("case") or "")
        if scheduled and not re.search(
                r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9])" % re.escape(scheduled),
                starts[0][2]):
            problems.append("TB 标记不属于被调度用例 %r：%r"
                            % (scheduled, starts[0][2]))
    if results and ends and results[0][1] <= ends[0][1]:
        problems.append("RESULT 不在 CASE_END 之后")
    return problems, results, ends


def _case_entry(run):
    """按日志证据生成一条首跑/重放身份；证据不成立时 result=ERROR 并带问题。"""
    marks = _case_marks(run.get("marks") or [])
    problems, results, ends = _case_problems(run, marks)
    rc = int(run.get("rc") or 0)
    if rc == 124:
        problems.append("进程超时（rc=124）")
    elif rc != 0:
        problems.append("进程异常退出（rc=%d）" % rc)
    pass_n, fail_n = (ends[0][3], ends[0][4]) if ends else (0, 0)
    entry = {
        "module": run.get("module") or "",
        "variant": run.get("variant") or "base",
        "case": run.get("case") or "",
        "seed": run.get("seed") or "",
        "attempt": run.get("attempt") or "primary",
        "result": results[0][2] if results else "ERROR",
        "pass": pass_n,
        "fail": fail_n,
        "log": run.get("log") or "",
    }
    if problems:
        entry["result"] = "ERROR"
        entry["problems"] = problems
    checkpoints = [item[2] for item in marks if item[0] == "error"]
    identity = {"module": entry["module"], "variant": entry["variant"],
                "case": entry["case"], "seed": entry["seed"]}
    if checkpoints and entry.get("result") == "FAIL":
        payload = {"identity": identity, "checkpoints": checkpoints}
        entry["failure_signature"] = {
            "identity": identity,
            "checkpoints": checkpoints,
            "digest": hashlib.sha256(
                json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
            ).hexdigest(),
        }
    else:
        entry["failure_signature"] = None
    return entry


def parse(capability, log_text, artifact_dir=""):
    del capability, artifact_dir
    text = log_text or ""
    checks = {
        "result_pass": 0,
        "result_fail": 0,
        "compile_error": 1 if "COMPILE_FAIL" in text else 0,
        "coverage_unsupported": 1 if "COVERAGE_UNSUPPORTED" in text else 0,
        "sim_crash": 0,
        "executed_cases": [],
        "compiled_variants": [],
        "waves": [],
    }
    versions = re.search(r"(?m)^TOOL_VERSION sim (.+)$", text)
    if versions:
        checks["tool_versions"] = {"sim": versions.group(1).strip()}
    for matched in re.finditer(r"(?m)^VARIANT_COMPILE (\S.*)$", text):
        checks["compiled_variants"].append(_kv(matched.group(1)))
    replay = []
    run = None

    def flush(current):
        nonlocal checks
        if current is None:
            return
        entry = _case_entry(current)
        if entry["attempt"] == "replay":
            replay.append(entry)
            return
        if entry.get("problems"):
            # 实际完成身份才进首跑多重集：证据不成立的进程不算“跑过”。
            checks["sim_crash"] = 1
            if int(current.get("rc") or 0) == 124:
                checks["wall_timeout"] = 1
            checks.setdefault("case_evidence", []).append({
                "case": entry["case"], "seed": entry["seed"],
                "log": entry["log"], "problems": entry["problems"],
            })
            return
        checks["executed_cases"].append(entry)
        if entry["result"] == "PASS":
            checks["result_pass"] += 1
        elif entry["result"] == "FAIL":
            checks["result_fail"] += 1

    for line in text.splitlines():
        if line.startswith("CASE_RUN "):
            flush(run)
            fields = _kv(line[len("CASE_RUN "):])
            run = {
                "module": fields.get("module") or "",
                "variant": fields.get("variant") or "base",
                "case": fields.get("case") or "",
                "seed": fields.get("seed") or "",
                "attempt": fields.get("attempt") or "primary",
                "rc": int(fields.get("rc") or 0),
                "log": fields.get("log") or "",
                "marks": [],
            }
        elif line.startswith("TB_MARK ") and run is not None:
            run["marks"].append(line[len("TB_MARK "):])
        elif line.startswith("WAVE "):
            fields = _kv(line[len("WAVE "):])
            checks["waves"].append({
                "module": fields.get("module") or "",
                "variant": fields.get("variant") or "base",
                "case": fields.get("case") or "",
                "seed": fields.get("seed") or "",
                "attempt": fields.get("attempt") or "primary",
                "path": fields.get("path") or "",
            })
    flush(run)
    if replay:
        checks["replay_cases"] = replay
    if "WALL_TIMEOUT" in text:
        checks["wall_timeout"] = 1
    if checks["sim_crash"]:
        checks["crashes"] = ["CASE_CRASH"]
    if checks["result_fail"]:
        checks["seeds_failed"] = checks["result_fail"]
    return checks


def rsync_line(profile):
    del profile
    return "echo LOCAL_TRANSPORT_NO_SYNC"


def pull_line(profile, sys_name, capability, scope=None):
    del profile, sys_name, capability, scope
    return "echo LOCAL_TRANSPORT_NO_PULL"
