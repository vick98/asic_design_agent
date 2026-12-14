# 作者：vick 邮箱：ykun@yk9811.com

"""审核修复最终验收：三个真实用例（都走 python3 script/framework.py run）。

1. <sys>_top 系统级：生成器允许的 systop_top 平台 + 系统级清单 <sys>_tb.f，
   不传 --module；断言编译目标 systop_top_sim_top、7 例 PASS、7 份 FST、记录/身份。
2. 带赋值宏条件用例：PUBIP_CNT_CYCLE=1 时 tc_cycle 恰好调度一次、8 例 PASS，
   编译行带 +define+PUBIP_CNT_CYCLE=1、VARIANT_COMPILE 记录同一配置；不带宏不计该例。
3. 故障重放（reproduced / not_reproduced 两场景）：注入计分板比较故障，on-fail 首跑
   7 例 FAIL 保留、重放状态正确、重放日志/波形/运行号可定位、重放不重新编译。

用法：python3 toolchain/profiles/oss_verilator/verify_final_cases.py
证据：work/final_cases/evidence.json；退出码 0 = 全部断言成立。
"""

import json
import os
import re
import shutil
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))
WORK = os.path.join(REPO, "work", "final_cases")
EVIDENCE = os.path.join(WORK, "evidence.json")


def _copy_sandbox(name):
    sandbox = os.path.join(WORK, name, "sandbox")
    if os.path.isdir(sandbox):
        shutil.rmtree(sandbox)
    shutil.copytree(REPO, sandbox, ignore=shutil.ignore_patterns(
        ".git", "work", "docs", ".pytest_cache", "__pycache__", "uvcache"))
    with open(os.path.join(sandbox, "toolchain", "active"), "w", encoding="utf-8") as fh:
        fh.write("oss_verilator\n")
    return sandbox


def _cli(sandbox, *argv):
    env = os.environ.copy()
    env["ADF_ROOT"] = sandbox
    return subprocess.run([sys.executable, "script/framework.py"] + list(argv),
                          cwd=sandbox, env=env, capture_output=True, text=True,
                          errors="replace", timeout=1200)


def _record_id(text):
    for line in text.splitlines():
        if "已记入运行记录" in line:
            return line.rsplit("：", 1)[-1].strip()
    return ""


def _reads(base, rel):
    with open(os.path.join(base, str(rel or "")), encoding="utf-8",
              errors="replace") as fh:
        return fh.read()


def _dbg(sandbox, sysname, *argv):
    from framework.dbg import run_dbg
    return run_dbg(sandbox, sysname, list(argv))


def _make_sys_top(sandbox, sysname="systop"):
    """按 tb-gen 允许的 <sys>_top 平台造一个真实系统级用例（RTL/TB 来自 counter）。"""
    dut = sysname + "_top"
    root = os.path.join(sandbox, sysname)
    os.makedirs(os.path.join(root, "rtl"))
    text = open(os.path.join(sandbox, "pub_code", "pubip_counter.v"),
                encoding="utf-8").read().replace("pubip_counter", dut)
    with open(os.path.join(root, "rtl", dut + ".v"), "w", encoding="utf-8") as fh:
        fh.write(text)
    src_dir = os.path.join(sandbox, "pub_code", "testbench", "pubip_counter")
    dst_dir = os.path.join(root, "testbench", dut)
    for dirpath, _dirs, files in os.walk(src_dir):
        rel = os.path.relpath(dirpath, src_dir)
        for name in files:
            raw = open(os.path.join(dirpath, name), encoding="utf-8",
                       errors="replace").read().replace("pubip_counter", dut)
            out = os.path.join(dst_dir, rel, name.replace("pubip_counter", dut))
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with open(out, "w", encoding="utf-8") as fh:
                fh.write(raw)
    tc_dir = os.path.join(dst_dir, "tc")
    cases = sorted(name[len(dut) + 4:-3] for name in os.listdir(tc_dir)
                   if name.startswith(dut + "_tc_") and name.endswith(".sv")
                   and name not in (dut + "_tc_base.sv", dut + "_tc_all.sv"))
    plat_rel = "../testbench/" + dut
    tc_rel = plat_rel + "/tc"
    common_rel = "../../tb_common"
    lines = ["# " + dut + " 系统级编译清单（与 tb-gen _filelist 同序，相对 <sys>/work）",
             "+incdir+" + common_rel, "+incdir+" + plat_rel, "+incdir+" + tc_rel,
             common_rel + "/tb_define.svh", common_rel + "/tb_clk_rst_if.sv",
             common_rel + "/tb_pkg.sv",
             plat_rel + "/" + dut + "_if.sv",
             plat_rel + "/" + dut + "_tb_pkg.sv",
             tc_rel + "/" + dut + "_tc_base.sv"]
    lines += [tc_rel + "/%s_tc_%s.sv" % (dut, case) for case in cases]
    lines += [tc_rel + "/" + dut + "_tc_all.sv",
              tc_rel + "/" + dut + "_tc_factory.svh",
              plat_rel + "/" + dut + "_sim_top.sv"]
    with open(os.path.join(root, "testbench", sysname + "_tb.f"), "w",
              encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return dut


def _case_sys_top(checks):
    name = "sys_top"
    sandbox = _copy_sandbox(name)
    from framework.state import init_sys, load_state
    sysname = "systop"
    dut = _make_sys_top(sandbox, sysname)
    init_sys(sandbox, sysname)
    proc = _cli(sandbox, "run", "sim", "--scenario", "sys", "--sys", sysname,
                "--wave", "all", "--seed", "7")
    text = proc.stdout + proc.stderr
    record = _record_id(text)
    state = load_state(sandbox, sysname)
    run = next((item for item in state.get("runs") or []
                if item.get("id") == record), None) or {}
    scope = run.get("scope") or {}
    checks_map = run.get("checks") or {}
    executed = checks_map.get("executed_cases") or []
    manifest = run.get("wave_manifest") or []
    run_id = scope.get("run_id") or ""
    log_text = _reads(sandbox, run.get("log"))
    log_rel = str(run.get("log") or "")
    detail = {
        "rc": proc.returncode, "record": record, "run_id": run_id,
        "scope": {k: scope.get(k) for k in ("scenario", "module", "sys_platform",
                                            "wave", "wave_format", "seeds", "run_id")},
        "executed_cases": [{"module": e.get("module"), "variant": e.get("variant"),
                            "case": e.get("case"), "seed": str(e.get("seed")),
                            "result": e.get("result"), "pass": e.get("pass"),
                            "log": e.get("log")} for e in executed],
        "compiled_variants": checks_map.get("compiled_variants"),
        "log": log_rel,
        "wave_manifest": [{"path": m.get("path"), "module": m.get("module"),
                           "variant": m.get("variant"), "case": m.get("case"),
                           "seed": str(m.get("seed")), "attempt": m.get("attempt"),
                           "format": m.get("format")} for m in manifest],
        "out": text.strip().splitlines()[-4:],
    }
    ok = (proc.returncode == 0 and record != "" and run_id != ""
          and scope.get("scenario") == "sys" and scope.get("module") == ""
          and scope.get("sys_platform") == dut
          and len(executed) == 7
          and all(e.get("module") == dut and e.get("result") == "PASS"
                  and e.get("variant") == "base" for e in executed)
          and checks_map.get("full_regression") == 1
          and len(manifest) == 7
          and all(m.get("format") == "fst" and m.get("attempt") == "primary"
                  and m.get("module") == dut and run_id in str(m.get("path"))
                  for m in manifest))
    # 真实运行日志不含回显的编译命令行：同参数 --dry-run 打印驱动将执行的脚本，
    # 用其中的编译行核对 --top-module/-Mdir/-F/+TC；真实产物目录另行核对。
    dry = _cli(sandbox, "run", "sim", "--scenario", "sys", "--sys", sysname,
               "--wave", "all", "--seed", "7", "--dry-run")
    dry_text = dry.stdout + dry.stderr
    verbose = [line for line in dry_text.splitlines() if line.startswith("verilator ")]
    emit = [line for line in log_text.splitlines() if line.startswith("VARIANT_COMPILE ")]
    real_run_dir = os.path.join(sandbox, sysname, "work", run_id)
    compile_ok = (dry.returncode == 0 and len(verbose) == 1
                  and ("--top-module %s_sim_top" % dut) in verbose[0]
                  and ("--top-module %s_sim_top" % sysname) not in verbose[0]
                  and ("run_" in verbose[0] and "obj_base" in verbose[0]
                       and "tb_local.f" in verbose[0])
                  and any("+TC=tc_basic" in line for line in dry_text.splitlines())
                  and "+TC=tc_cycle" not in dry_text
                  and len(emit) == 1 and "variant=base" in emit[0]
                  and os.path.isdir(os.path.join(real_run_dir, "obj_base"))
                  and os.path.isfile(os.path.join(real_run_dir, "tb_local.f")))
    detail["compile_line"] = verbose[0] if verbose else ""
    detail["dry_run_rc"] = dry.returncode
    checks.append({"case": "sys_top", "item": "系统级执行/记录 7 例 PASS、身份 module=systop_top",
                   "ok": bool(ok), "detail": detail})
    checks.append({"case": "sys_top", "item": "系统级编译目标 --top-module systop_top_sim_top 且不传 --module",
                   "ok": bool(compile_ok),
                   "detail": {"log": log_rel,
                              "compile_lines": verbose[:1],
                              "variant_compile": emit,
                              "run_dir_artifacts": sorted(os.listdir(real_run_dir))
                              if os.path.isdir(real_run_dir) else []}})
    # dbg 能按旧记录定位系统级波形（身份 module=systop_top）
    text, code = _dbg(sandbox, sysname, "waves", "--run", record, "--json")
    waves = json.loads(text) if code == 0 else {}
    rows = waves.get("waves") or []
    dbg_ok = (code == 0 and len(rows) == 7
              and all(row.get("attempt") == "primary" for row in rows)
              and all(row.get("fresh") == "fresh" for row in rows))
    sig_text, sig_code = _dbg(sandbox, sysname, "signals", "--run", record,
                              "--case", "basic", "--json")
    sig = json.loads(sig_text) if sig_code == 0 else {}
    en = next((item.get("hier") for item in (sig.get("signals") or [])
               if str(item.get("hier", "")).endswith(".o_cnt_en")), "")
    val_text, val_code = _dbg(sandbox, sysname, "value", "--run", record,
                              "--case", "basic", "-s", en, "--time", "100000",
                              "--json")
    value = json.loads(val_text) if val_code == 0 else {}
    dbg_ok = dbg_ok and sig_code == 0 and bool(en) and val_code == 0
    dbg_ok = dbg_ok and value.get("missing") is False and value.get("raw") is not None
    dbg_ok = dbg_ok and (value.get("fp") or {}).get("run") == record
    checks.append({"case": "sys_top", "item": "dbg 查询系统级记录（waves fresh 7 + value 非 null）",
                   "ok": bool(dbg_ok),
                   "detail": {"waves": len(rows), "signal": en,
                              "raw": value.get("raw"), "value": value.get("value")}})
    return {"ok": all(item["ok"] for item in checks if item["case"] == "sys_top"),
            "sandbox": sandbox, "detail": detail}


def _case_macro_define(checks):
    sandbox = _copy_sandbox("macro_define")
    from framework.state import init_sys, load_state
    sysname = "acc"
    init_sys(sandbox, sysname)
    proc0 = _cli(sandbox, "run", "sim", "--scenario", "pubip",
                 "--module", "pubip_counter", "--sys", sysname,
                 "--wave", "off", "--seed", "7")
    state0 = load_state(sandbox, sysname)
    run0 = (state0.get("runs") or [])[-1] if state0.get("runs") else {}
    ex0 = ((run0.get("checks") or {}).get("executed_cases") or [])
    base_ok = (proc0.returncode == 0 and len(ex0) == 7
               and not any(e.get("case") == "cycle" for e in ex0))
    proc = _cli(sandbox, "run", "sim", "--scenario", "pubip",
                "--module", "pubip_counter", "--sys", sysname,
                "--define", "PUBIP_CNT_CYCLE=1", "--wave", "all", "--seed", "7")
    text = proc.stdout + proc.stderr
    record = _record_id(text)
    state = load_state(sandbox, sysname)
    run = next((item for item in state.get("runs") or []
                if item.get("id") == record), None) or {}
    checks_map = run.get("checks") or {}
    executed = checks_map.get("executed_cases") or []
    manifest = run.get("wave_manifest") or []
    run_id = (run.get("scope") or {}).get("run_id") or ""
    cycle = [e for e in executed if e.get("case") == "cycle"]
    log_text = _reads(sandbox, run.get("log"))
    log_rel = str(run.get("log") or "")
    variant_rows = checks_map.get("compiled_variants") or []
    detail = {
        "base_record": run0.get("id"), "base_executed": len(ex0),
        "record": record, "run_id": run_id,
        "executed_cases": [{"module": e.get("module"), "variant": e.get("variant"),
                            "case": e.get("case"), "seed": str(e.get("seed")),
                            "result": e.get("result"), "pass": e.get("pass")}
                           for e in executed],
        "compiled_variants": variant_rows,
        "log": log_rel,
        "wave_manifest_count": len(manifest),
        "cycle_manifest": [{"path": m.get("path"), "variant": m.get("variant"),
                            "case": m.get("case")} for m in manifest
                           if m.get("case") == "cycle"],
        "out": text.strip().splitlines()[-4:],
    }
    ok = (base_ok and proc.returncode == 0 and record != "" and run_id != ""
          and len(executed) == 8 and len(cycle) == 1
          and cycle[0].get("variant") == "PUBIP_CNT_CYCLE"
          and cycle[0].get("result") == "PASS"
          and int(cycle[0].get("pass") or 0) == 22
          and checks_map.get("full_regression") == 1
          and len(manifest) == 8
          and any(m.get("case") == "cycle" and m.get("variant") == "PUBIP_CNT_CYCLE"
                  and run_id in str(m.get("path")) for m in manifest))
    variant_ok = (any(v.get("variant") == "PUBIP_CNT_CYCLE"
                      and v.get("defines") == "PUBIP_CNT_CYCLE=1" for v in variant_rows)
                  and any(v.get("variant") == "base" and v.get("defines") == "-"
                          for v in variant_rows))
    dry = _cli(sandbox, "run", "sim", "--scenario", "pubip",
               "--module", "pubip_counter", "--sys", sysname,
               "--define", "PUBIP_CNT_CYCLE=1", "--wave", "all", "--seed", "7",
               "--dry-run")
    dry_text = dry.stdout + dry.stderr
    verbose = [line for line in dry_text.splitlines() if line.startswith("verilator ")]
    emit = [line for line in log_text.splitlines()
            if line.startswith("VARIANT_COMPILE ")]
    log_ok = ("VARIANT_COMPILE variant=PUBIP_CNT_CYCLE defines=PUBIP_CNT_CYCLE=1 rc=0"
              in log_text
              and dry_text.count("+TC=tc_cycle") == 1
              and dry_text.count("+TC=tc_") == 8
              and len(verbose) == 2
              and any("+define+PUBIP_CNT_CYCLE=1" in line and "obj_PUBIP_CNT_CYCLE" in line
                      for line in verbose)
              and any("obj_base" in line and "PUBIP_CNT_CYCLE" not in line
                      for line in verbose)
              and "+define+PUBIP_CNT_CYCLE " not in dry_text)
    detail["compile_lines"] = verbose
    detail["dry_run_rc"] = dry.returncode
    checks.append({"case": "macro_define", "item": "带赋值宏：tc_cycle 恰好调度一次、8 例 PASS、不带宏不计",
                   "ok": bool(ok), "detail": detail})
    checks.append({"case": "macro_define", "item": "编译参数保留赋值：+define+PUBIP_CNT_CYCLE=1 且 VARIANT_COMPILE 记录同一配置",
                   "ok": bool(variant_ok and log_ok),
                   "detail": {"variant_rows": variant_rows,
                              "compile_lines": verbose,
                              "variant_compile": emit}})
    return {"ok": all(item["ok"] for item in checks if item["case"] == "macro_define"),
            "sandbox": sandbox, "detail": detail}


def _patch_fail(sandbox, transform):
    path = os.path.join(sandbox, "pub_code", "testbench", "pubip_counter",
                        "pubip_counter_tb_scoreboard.svh")
    text = open(path, encoding="utf-8").read()
    fixed = transform(text)
    assert fixed != text, "故障注入没有匹配到计分板比较条件"
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(fixed)


def _case_fail_replay(checks, name, transform, expect_status):
    sandbox = _copy_sandbox(name)
    from framework.state import init_sys, load_state
    _patch_fail(sandbox, transform)
    init_sys(sandbox, "acc")
    proc = _cli(sandbox, "run", "sim", "--scenario", "pubip",
                "--module", "pubip_counter", "--sys", "acc",
                "--wave", "on-fail", "--seed", "7")
    text = proc.stdout + proc.stderr
    record = _record_id(text)
    state = load_state(sandbox, "acc")
    run = next((item for item in state.get("runs") or []
                if item.get("id") == record), None) or {}
    checks_map = run.get("checks") or {}
    executed = checks_map.get("executed_cases") or []
    replay = checks_map.get("replay_cases") or []
    manifest = run.get("wave_manifest") or []
    run_id = (run.get("scope") or {}).get("run_id") or ""
    log_text = _reads(sandbox, run.get("log"))
    log_rel = str(run.get("log") or "")
    replay_logs = checks_map.get("replay_log") or []
    replay_log_rel = replay_logs[0] if replay_logs else ""
    replay_log_text = _reads(sandbox, replay_log_rel) if replay_log_rel else ""
    replay_waves = [m for m in manifest if m.get("attempt") == "replay"]
    detail = {
        "rc": proc.returncode, "record": record, "run_id": run_id,
        "primary_executed": [{"case": e.get("case"), "result": e.get("result"),
                              "pass": e.get("pass"), "fail": e.get("fail"),
                              "has_signature": bool(e.get("failure_signature"))}
                             for e in executed],
        "replay_cases": [{"case": r.get("case"), "status": r.get("status"),
                          "primary_result": r.get("primary_result"),
                          "replay_result": r.get("replay_result"),
                          "replay_log": r.get("replay_log")} for r in replay],
        "replay_log": replay_log_rel,
        "log": log_rel,
        "wave_manifest": len(manifest),
        "compiled_variants": checks_map.get("compiled_variants"),
        "out": text.strip().splitlines()[-4:],
    }
    statuses = {r.get("status") for r in replay}
    ok = (proc.returncode == 1 and record != "" and run_id != ""
          and len(executed) == 7
          and all(e.get("result") == "FAIL" for e in executed)
          and (run.get("status") == "fail")
          and len(replay) == 7 and statuses == {expect_status}
          and all(r.get("primary_result") == "FAIL" for r in replay)
          and replay_log_rel and run_id in replay_log_rel
          and os.path.isfile(os.path.join(sandbox, replay_log_rel))
          and len(replay_waves) == 7
          and all(m.get("format") == "fst" for m in replay_waves)
          and len(manifest) == 7)
    dry = _cli(sandbox, "run", "sim", "--scenario", "pubip",
               "--module", "pubip_counter", "--sys", "acc",
               "--wave", "on-fail", "--seed", "7", "--dry-run")
    dry_text = dry.stdout + dry.stderr
    verbose = [line for line in dry_text.splitlines() if line.startswith("verilator ")]
    replay_ok = (replay_log_text != ""
                 and "verilator --binary" not in replay_log_text
                 and "VARIANT_COMPILE" not in replay_log_text
                 and "WAVE " in replay_log_text
                 and log_text.count("VARIANT_COMPILE variant=base defines=- rc=0") == 1
                 and len(verbose) == 1
                 and "--top-module pubip_counter_sim_top" in verbose[0]
                 and "obj_base" in verbose[0]
                 and "+DUMP=0" in dry_text
                 and len(replay_waves) == 7)
    # 波形列表/查询要带重放状态：replay 波形 attempt=replay 且 replay_status 与判定一致
    text2, code2 = _dbg(sandbox, "acc", "waves", "--run", record, "--json")
    waves = json.loads(text2) if code2 == 0 else {}
    rows = waves.get("waves") or []
    dbg_ok = (code2 == 0 and len(rows) == 7
              and all(row.get("attempt") == "replay"
                      and row.get("replay_status") == expect_status
                      and row.get("fresh") == "fresh" for row in rows))
    if expect_status == "reproduced":
        sig_ok = all(r.get("replay_result") == "FAIL" for r in replay) and any(
            e.get("has_signature") for e in detail["primary_executed"])
    else:
        sig_ok = all(r.get("replay_result") == "PASS" for r in replay)
    ok = ok and sig_ok and replay_ok and dbg_ok
    checks.append({"case": name, "item": "故障重放 %s：首跑 FAIL 保留、重放 %s、7 份重放波形"
                   % (name, expect_status), "ok": bool(ok), "detail": detail})
    detail["compile_line"] = verbose[0] if verbose else ""
    detail["dry_run_rc"] = dry.returncode
    checks.append({"case": name, "item": "故障重放 %s：重放复用首跑 run 目录/二进制、不重新编译、DUMP 运行时开关"
                   % name, "ok": bool(replay_ok),
                   "detail": {"compile_count": log_text.count("VARIANT_COMPILE"),
                              "replay_has_compile": "verilator --binary" in replay_log_text,
                              "compile_lines": verbose[:1],
                              "replay_log": replay_log_rel,
                              "replay_waves": len(replay_waves)}})
    checks.append({"case": name, "item": "故障重放 %s：dbg waves 显式标注 attempt=replay 与 replay_status"
                   % name, "ok": bool(dbg_ok),
                   "detail": {"rows": len(rows),
                              "statuses": sorted({r.get("replay_status") for r in rows})}})
    return {"ok": all(item["ok"] for item in checks if item["case"] == name),
            "sandbox": sandbox, "detail": detail}


def main():
    os.makedirs(WORK, exist_ok=True)
    os.environ["ADF_ROOT"] = REPO
    for path in (os.path.join(REPO, "work", "deps"),
                 REPO, os.path.join(REPO, "toolchain", "eda-mcp", "src")):
        if path not in sys.path:
            sys.path.insert(0, path)
    checks = []
    results = {}
    results["sys_top"] = _case_sys_top(checks)
    results["macro_define"] = _case_macro_define(checks)
    results["fail_replay_reproduced"] = _case_fail_replay(
        checks, "fail_replay_reproduced",
        lambda text: text.replace("dut_it.m_out_cnt !== exp_it.m_exp_cnt",
                                  "dut_it.m_out_cnt !== (exp_it.m_exp_cnt ^ 1)"),
        "reproduced")
    results["fail_replay_not_reproduced"] = _case_fail_replay(
        checks, "fail_replay_not_reproduced",
        lambda text: text.replace(
            "else if (dut_it.m_out_en !== exp_it.m_exp_en ||",
            "else if (!tb_pkg::tb_dump_on() || dut_it.m_out_en !== exp_it.m_exp_en ||"),
        "not_reproduced")
    ok = all(item["ok"] for item in checks)
    payload = {"ok": ok, "checks": checks,
               "cases": {name: {"ok": item.get("ok"),
                                "sandbox": item.get("sandbox"),
                                "detail": item.get("detail")}
                         for name, item in results.items()}}
    with open(EVIDENCE, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    for item in checks:
        print("%s [%s] %s" % ("PASS" if item["ok"] else "FAIL", item["case"], item["item"]))
    print("结论：%s" % ("PASS" if ok else "FAIL"))
    print("证据：%s" % EVIDENCE)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
