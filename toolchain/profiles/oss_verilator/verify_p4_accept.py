# 作者：vick 邮箱：ykun@yk9811.com

"""P4b 端到端验收（审核修复计划最终验收扩充版）。

对 counter 基线配置（wave all / fst / seed=7）逐项真实验证：
- 计分板 74/74（运行记录 + 逐例日志复算）与 7 份逐例 FST；
- 对每份 FST 校验来源身份与 fp（run/case/seed/module/variant/attempt/format/size/mtime/wave）；
- 用已知有值的时刻查 value（非 null）；
- 从真实 FST extract 逐拍序列（o_cnt_en/o_counter/o_cnt_shift）并与独立期望比对；
- 保留 off 与全通过 on-fail 均零波形、跨运行隔离、probe fsm/diff 等辅助检查。

独立期望来自 TB 用例源（pubip_counter_tc_*.sv 的 seq_item 期望参数），不由提取器生成。

用法：python3 toolchain/profiles/oss_verilator/verify_p4_accept.py
证据：work/p4_accept/evidence.json；退出码 0 = 全部断言成立。
"""

import csv
import json
import os
import re
import shutil
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))
WORK = os.path.join(REPO, "work", "p4_accept")
SANDBOX = os.path.join(WORK, "sandbox")
EVIDENCE = os.path.join(WORK, "evidence.json")
FIXTURES = os.path.join(REPO, "framework", "fixtures", "waves")

PREFIX = "pubip_counter_sim_top"
CLOCK = PREFIX + ".mo_rst_if.clk_in"
NODES = {
    "en": PREFIX + ".mo_pubip_counter_if.o_cnt_en",
    "cnt": PREFIX + ".mo_pubip_counter_if.o_counter",
    "shift": PREFIX + ".mo_pubip_counter_if.o_cnt_shift",
}


def _expected():
    """独立期望：各用例每拍的 (o_cnt_en, o_counter, o_cnt_shift)。

    照 pubip_counter_tc_<case>.sv 的 seq_item 期望参数逐条写出（i 为拍号）：
    basic 14 拍、cnt_end 9、cnt_rst 9、max_end 11、pow2_maxnum 12、rst_clear 8、
    shift_width 11；合计 74 个计分板比对点。
    """
    start = (1, 0, 1)
    def counts(start_i, stop_exclusive):
        return [(1, i, 1 << i) for i in range(start_i, stop_exclusive)]
    return {
        "basic": [start] + counts(1, 9) + [(0, 0, 0)] * 5,
        "cnt_end": [start, (1, 1, 2), (1, 2, 4)] + [(0, 0, 0)] * 6,
        "cnt_rst": [start, (1, 1, 2), (1, 2, 4)] + [(0, 0, 0)] * 6,
        "max_end": [start] + counts(1, 9) + [(0, 0, 0)] * 2,
        "pow2_maxnum": [start] + counts(1, 9) + [(0, 0, 0)] * 3,
        "rst_clear": [start, (1, 1, 2), (1, 2, 4), (1, 3, 8)] + [(0, 0, 0)] * 4,
        "shift_width": [start] + counts(1, 9) + [(0, 0, 0)] * 2,
    }


EXPECTED = _expected()


def _init():
    if os.path.isdir(SANDBOX):
        shutil.rmtree(SANDBOX)
    os.makedirs(WORK, exist_ok=True)
    shutil.copytree(REPO, SANDBOX, ignore=shutil.ignore_patterns(
        ".git", "work", "docs", ".pytest_cache", "__pycache__", "uvcache"))
    with open(os.path.join(SANDBOX, "toolchain", "active"), "w", encoding="utf-8") as fh:
        fh.write("oss_verilator\n")
    os.environ["ADF_ROOT"] = SANDBOX
    for path in (os.path.join(REPO, "work", "deps"),
                 SANDBOX, os.path.join(SANDBOX, "toolchain", "eda-mcp", "src")):
        if path not in sys.path:
            sys.path.insert(0, path)


def _cli(*argv):
    proc = subprocess.run([sys.executable, "script/framework.py"] + list(argv),
                          cwd=SANDBOX, capture_output=True, text=True,
                          errors="replace", timeout=1200)
    return proc


def _record_id(text):
    for line in text.splitlines():
        if "已记入运行记录" in line:
            return line.rsplit("：", 1)[-1].strip()
    return ""


_SEQ = [0]


def _record_wave(name, case, seed, fixture, transform=None):
    from framework.engine import record_run
    _SEQ[0] += 1
    rel = os.path.join(name, "work", "waves",
                       "%s_%s_%s_%d.vcd" % (fixture, case, seed, _SEQ[0]))
    full = os.path.join(SANDBOX, rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    src = os.path.join(FIXTURES, fixture)
    if transform:
        with open(src, encoding="utf-8") as fh:
            text = transform(fh.read())
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(text)
    else:
        shutil.copyfile(src, full)
    stat = os.stat(full)
    return record_run(SANDBOX, name, {
        "capability": "sim", "status": "pass", "summary": "fixture",
        "profile_id": "oss_verilator",
        "scope": {"scenario": "sys", "module": "", "wave": "all",
                  "wave_format": "vcd", "seeds": [seed], "defines": []},
        "waves": [rel.replace(os.sep, "/")],
        "wave_manifest": [{
            "path": rel.replace(os.sep, "/"), "module": "fixture", "variant": "base",
            "case": str(case), "seed": str(seed), "attempt": "primary",
            "format": "vcd", "size": stat.st_size,
            "mtime_ns": stat.st_mtime_ns, "tag": "wave"}],
    })


def _dbg(action, *argv):
    from framework.dbg import run_dbg
    return run_dbg(SANDBOX, "demo", [action] + list(argv))


def _decode_bits(text):
    text = str(text or "").strip().lower()
    if text.startswith("b"):
        return int(text[1:], 2) if text[1:] and set(text[1:]) <= set("01") else None
    try:
        return int(text, 0)
    except ValueError:
        return None


def _read_extract_beats(path):
    with open(path, encoding="utf-8", newline="") as fh:
        rows = list(csv.reader(fh))
    header = rows[0]
    index = {name: i for i, name in enumerate(header)}
    beats = []
    for row in rows[1:]:
        beats.append((int(row[index["tick"]]),
                      _decode_bits(row[index["en"]]),
                      _decode_bits(row[index["cnt"]]),
                      _decode_bits(row[index["shift"]])))
    return beats


def _fp_identity_ok(fp, record, entry):
    return (fp.get("run") == record and fp.get("case") == entry.get("case")
            and str(fp.get("seed")) == str(entry.get("seed"))
            and fp.get("module") == entry.get("module")
            and fp.get("variant") == entry.get("variant")
            and fp.get("attempt") == entry.get("attempt")
            and fp.get("format") == entry.get("format")
            and fp.get("wave") == entry.get("path")
            and fp.get("size") == entry.get("size")
            and fp.get("mtime_ns") == entry.get("mtime_ns"))


def main():
    _init()
    checks = []

    def add(item, ok, detail=None):
        checks.append({"item": item, "ok": bool(ok), "detail": detail})

    from framework.state import init_sys, load_state
    init_sys(SANDBOX, "demo")
    flow = os.path.join(SANDBOX, "demo", "flow_doc")
    os.makedirs(flow, exist_ok=True)
    with open(os.path.join(flow, "demo_flow.md"), "w", encoding="utf-8") as fh:
        fh.write("# demo\n\n## 4. 节点表\n\n| 节点 | 说明 |\n|---|---|\n"
                 "| en | 使能 |\n| cnt | 计数 |\n| shift | 移位 |\n"
                 "| data | 数据 |\n| valid | 有效 |\n")

    # ---------- 1) counter 基线：wave all / fst / seed=7 ----------
    proc = _cli("run", "sim", "--scenario", "pubip", "--module", "pubip_counter",
                "--sys", "demo", "--wave", "all", "--wave-format", "fst",
                "--seed", "7")
    text = proc.stdout + proc.stderr
    add("counter 基线运行（wave all fst seed=7）", proc.returncode == 0,
        text.strip().splitlines()[-3:])
    record = _record_id(text)
    state = load_state(SANDBOX, "demo")
    run = next((item for item in (state.get("runs") or [])
                if item.get("id") == record), None)
    manifest = (run or {}).get("wave_manifest") or []
    executed = ((run or {}).get("checks") or {}).get("executed_cases") or []
    run_id = (((run or {}).get("scope") or {}).get("run_id") or "")
    add("wave all 逐例 FST = 7", len(manifest) == 7 and record != "",
        {"record": record, "run_id": run_id, "count": len(manifest),
         "cases": [m.get("case") for m in manifest]})
    add("FST 覆盖 7 个标准用例且各一次",
        sorted(m.get("case") for m in manifest) == sorted(EXPECTED),
        [m.get("case") for m in manifest])

    # 74/74：运行记录复算 + 逐例日志 PASS 行复算
    pass_from_record = sum(int(item.get("pass") or 0) for item in executed)
    record_shape_ok = (len(executed) == 7
                       and all(item.get("result") == "PASS" for item in executed)
                       and all(int(item.get("pass") or 0) == len(EXPECTED.get(item.get("case"), []))
                               for item in executed)
                       and pass_from_record == 74
                       and ((run or {}).get("checks") or {}).get("full_regression") == 1
                       and (((run or {}).get("checks") or {}).get("case_coverage") or {}).get("ok") is True)
    add("计分板 74/74（运行记录 executed_cases）", record_shape_ok,
        {"sum": pass_from_record,
         "per_case": {item.get("case"): item.get("pass") for item in executed}})
    log_sum = 0
    log_detail = {}
    logs_ok = True
    for item in executed:
        log_path = os.path.join(SANDBOX, str(item.get("log") or ""))
        log_text = ""
        if os.path.isfile(log_path):
            with open(log_path, encoding="utf-8", errors="replace") as fh:
                log_text = fh.read()
        matched = re.search(r"PASS\s+:\s+(\d+)", log_text)
        count = int(matched.group(1)) if matched else 0
        log_sum += count
        log_detail[item.get("case")] = count
        if (not os.path.isfile(log_path)
                or ("/%s/" % run_id) not in str(item.get("log"))
                or count != int(item.get("pass") or 0)):
            logs_ok = False
    add("计分板 74/74（逐例日志 PASS 行复算，且日志在本次 run_<id>/ 内）",
        logs_ok and log_sum == 74, {"sum": log_sum, "per_case": log_detail})

    # ---------- 2) 每份 FST：身份与 fp、已知有值时刻 value、真实 extract 逐拍 ----------
    text, code = _dbg("waves", "--run", record, "--json")
    waves_payload = json.loads(text) if code == 0 else {}
    rows = waves_payload.get("waves") or []
    manifest_by_path = {item.get("path"): item for item in manifest}
    waves_list_ok = (code == 0 and len(rows) == 7
                     and all(row.get("fresh") == "fresh" for row in rows)
                     and {row.get("path") for row in rows} == set(manifest_by_path))
    add("dbg waves 关联 R 号：7 份全部 fresh 且路径与 manifest 一致",
        waves_list_ok,
        {"count": len(rows), "fresh": sorted({r.get("fresh") for r in rows})})

    for case in sorted(EXPECTED):
        entry = next((m for m in manifest if m.get("case") == case), None)
        if entry is None:
            add("FST %s：身份与 fp" % case, False, "manifest 缺该用例")
            add("FST %s：已知有值时刻 value" % case, False, "manifest 缺该用例")
            add("FST %s：真实 extract 逐拍 = 独立期望" % case, False, "manifest 缺该用例")
            continue
        # 2a) 身份与 fp
        text, code = _dbg("signals", "--run", record, "--case", case, "--json")
        sig = json.loads(text) if code == 0 else {}
        fp = sig.get("fp") or {}
        identity_ok = (code == 0 and _fp_identity_ok(fp, record, entry)
                       and str(fp.get("tag")) == str(entry.get("tag"))
                       and len(sig.get("signals") or []) > 0)
        add("FST %s：身份与 fp（run/case/seed/module/variant/attempt/format/size/mtime/wave）"
            % case, identity_ok,
            {"fp": {k: fp.get(k) for k in ("run", "case", "seed", "module", "variant",
                                           "attempt", "format", "size", "mtime_ns", "wave")},
             "signals": len(sig.get("signals") or [])})

        # 2b) 真实 extract：整文件逐拍，比对 TB 源给出的独立期望
        text, code = _dbg(
            "extract", "--run", record, "--case", case, "--seed", "7",
            "--clock", CLOCK,
            "--node", "en=" + NODES["en"],
            "--node", "cnt=" + NODES["cnt"],
            "--node", "shift=" + NODES["shift"],
            "--json")
        ex = json.loads(text) if code == 0 else {}
        ex_fp = ex.get("fp") or {}
        beats = []
        if code == 0:
            try:
                beats = _read_extract_beats(os.path.join(SANDBOX, str(ex.get("file"))))
            except (OSError, ValueError, KeyError):
                beats = []
        expected = EXPECTED[case]
        got_seq = [tuple(item[1:]) for item in beats]
        tail = got_seq[len(expected):]
        extract_ok = (code == 0 and ex.get("samples") == ex.get("edges")
                      and ex.get("samples") == len(beats)
                      and _fp_identity_ok(ex_fp, record, entry)
                      and len(got_seq) > len(expected)
                      and got_seq[:len(expected)] == expected
                      and all(item == (0, 0, 0) for item in tail)
                      and os.path.isfile(os.path.join(SANDBOX, str(ex.get("file")))))
        add("FST %s：真实 extract 逐拍 = 独立期望（%d 拍 + 尾随零）"
            % (case, len(expected)), extract_ok,
            {"samples": ex.get("samples"), "edges": ex.get("edges"),
             "expected_beats": len(expected), "extracted_beats": len(got_seq),
             "prefix_match": got_seq[:len(expected)] == expected,
             "tail": tail[:6], "file": ex.get("file")})

        # 2c) 已知有值时刻 value 查询（非 null、对应本次 FST 的 fp）
        en_checks = []
        if beats:
            first_tick = beats[0][0]
            second_tick = beats[1][0] if len(beats) > 1 else first_tick
            probes = [("en", first_tick, "b1"), ("cnt", second_tick, "b0001"),
                      ("shift", second_tick, "b000000010")]
            for key, tick, want_raw in probes:
                text, code = _dbg("value", "--run", record, "--case", case,
                                  "-s", NODES[key], "--time", str(tick), "--json")
                val = json.loads(text) if code == 0 else {}
                en_checks.append({"signal": key, "time": tick, "code": code,
                                  "raw": val.get("raw"), "missing": val.get("missing"),
                                  "ok": (code == 0 and val.get("raw") == want_raw
                                         and val.get("missing") is False
                                         and _fp_identity_ok(val.get("fp") or {},
                                                             record, entry))})
        value_ok = bool(en_checks) and all(item["ok"] for item in en_checks)
        add("FST %s：已知有值时刻 value 非 null（en/cnt/shift）" % case, value_ok,
            en_checks)

    # ---------- 3) 原有辅助检查：wave 导出、probe fsm、真实多 case diff、diff 首分歧 ----------
    first = ""
    text, code = _dbg("signals", "--run", record, "--case", "basic", "--json")
    if code == 0:
        listed = (json.loads(text).get("signals") or [])
        first = listed[0]["hier"] if listed else ""
    text, code = _dbg("wave", "--run", record, "--case", "basic",
                      "-s", first, "--start", "0", "--end", "100000", "--json")
    wave = json.loads(text) if code == 0 else {}
    wave_ok = (code == 0 and isinstance(wave.get("file"), str)
               and os.path.isfile(os.path.join(SANDBOX, wave["file"]))
               and (wave.get("fp") or {}).get("run") == record)
    add("wave 导出（真实首例 FST，唯一证据文件）", wave_ok,
        wave if not wave_ok else {"file": wave["file"], "fp_run": wave["fp"].get("run")})

    probe = _record_wave("demo", "1", "7", "probe_2state.vcd")
    text, code = _dbg("extract", "--run", probe, "--case", "1", "--seed", "7",
                      "--clock", "oss_probe_tb.clk",
                      "--node", "data=oss_probe_tb.data_in",
                      "--node", "valid=oss_probe_tb.valid_in",
                      "--start", "45000", "--json")
    probe_ex = json.loads(text) if code == 0 else {}
    add("辅助：probe VCD extract 逐拍（26 拍，非主证据）",
        code == 0 and probe_ex.get("samples") == 26
        and (probe_ex.get("fp") or {}).get("run") == probe,
        {"samples": probe_ex.get("samples"), "file": probe_ex.get("file")})
    text, code = _dbg("fsm", "--run", probe, "--case", "1", "--seed", "7",
                      "-s", "oss_probe_tb.state", "--clock", "oss_probe_tb.clk", "--json")
    fsm = json.loads(text) if code == 0 else {}
    add("fsm 已知状态序列（probe fixture）", code == 0 and fsm.get("count") == 1
        and fsm.get("sampling") == "clock_edge",
        {"count": fsm.get("count"), "sampling": fsm.get("sampling")})

    text, code = _dbg("diff", "--run", record, "--case", "basic",
                      "--case", "cnt_end", "--json")
    multi = json.loads(text) if code == 0 else {}
    add("真实多 case diff 选择",
        code == 0 and len(multi.get("inputs") or []) == 2
        and all(item["fp"]["run"] == record for item in multi["inputs"]),
        {"inputs": [item["fp"]["case"] for item in multi.get("inputs") or []]})
    base = _record_wave("demo", "2", "7", "fourstate.vcd")
    changed = _record_wave("demo", "2", "7", "fourstate.vcd",
                           transform=lambda t: t.replace(
                               "b0000000000001001 #", "b0000000000001000 #"))
    text, code = _dbg("diff", "--run", base, "--run", changed, "--json")
    diff = json.loads(text) if code == 0 else {}
    add("diff 首分歧（fixture 已知差异）", code == 0 and diff.get("first_divergence") == 10,
        {"first": diff.get("first_divergence")})

    # ---------- 4) off 与全通过 on-fail 均零波形；跨运行隔离 ----------
    proc = _cli("run", "sim", "--scenario", "pubip", "--module", "pubip_counter",
                "--sys", "demo", "--wave", "off", "--seed", "7")
    state = load_state(SANDBOX, "demo")
    off_run = (state.get("runs") or [])[-1]
    off_run_id = ((off_run.get("scope") or {}).get("run_id") or "")
    off_waves_dir = os.path.join(SANDBOX, "pub_code", "work", "pubip_counter",
                                 "waves", off_run_id)
    off_files = [n for n in os.listdir(off_waves_dir)
                 if n.endswith((".fst", ".vcd"))] if os.path.isdir(off_waves_dir) else []
    add("off 零波形", proc.returncode == 0
        and not (off_run.get("wave_manifest") or [])
        and not (off_run.get("waves") or []) and not off_files,
        {"rc": proc.returncode, "record": off_run.get("id"),
         "waves": len(off_run.get("wave_manifest") or []),
         "files": off_files})

    proc = _cli("run", "sim", "--scenario", "pubip", "--module", "pubip_counter",
                "--sys", "demo", "--wave", "on-fail", "--seed", "7")
    state = load_state(SANDBOX, "demo")
    new_run = (state.get("runs") or [])[-1]
    new_run_id = ((new_run.get("scope") or {}).get("run_id") or "")
    new_waves_dir = os.path.join(SANDBOX, "pub_code", "work", "pubip_counter",
                                 "waves", new_run_id)
    new_files = [n for n in os.listdir(new_waves_dir)
                 if n.endswith((".fst", ".vcd"))] if os.path.isdir(new_waves_dir) else []
    add("on-fail 全通过零波形",
        proc.returncode == 0
        and not (new_run.get("wave_manifest") or [])
        and not new_files,
        {"rc": proc.returncode, "record": new_run.get("id"),
         "waves": len(new_run.get("wave_manifest") or []), "files": new_files})

    text, code = _dbg("waves", "--run", record, "--json")
    old = json.loads(text) if code == 0 else {}
    old_rows = old.get("waves") or []
    add("跨运行波形隔离（R001 的 7 份在后续 off/on-fail 后仍 fresh）",
        code == 0 and len(old_rows) == 7
        and all(row.get("fresh") == "fresh" for row in old_rows)
        and {row.get("path") for row in old_rows} == set(manifest_by_path),
        {"count": len(old_rows),
         "fresh": sorted({row.get("fresh") for row in old_rows})})

    ok = all(item["ok"] for item in checks)
    payload = {
        "ok": ok,
        "checks": checks,
        "record": record,
        "run_id": run_id,
        "executed_cases": [{"case": item.get("case"), "variant": item.get("variant"),
                            "seed": str(item.get("seed")), "result": item.get("result"),
                            "pass": item.get("pass"), "log": item.get("log")}
                           for item in executed],
        "compiled_variants": ((run or {}).get("checks") or {}).get("compiled_variants"),
        "wave_manifest": [{"path": m.get("path"), "case": m.get("case"),
                           "seed": m.get("seed"), "attempt": m.get("attempt"),
                           "format": m.get("format"), "size": m.get("size")}
                          for m in manifest],
    }
    with open(EVIDENCE, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    for item in checks:
        print("%s %s" % ("PASS" if item["ok"] else "FAIL", item["item"]))
    print("结论：%s" % ("PASS" if ok else "FAIL"))
    print("证据：%s" % EVIDENCE)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
