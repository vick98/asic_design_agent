#!/usr/bin/env python3
"""P0b 探针 runner：在 ADF_ROOT 沙箱里用 `framework.py run` 跑最小 OSS 剖面并取证。

不切换仓库的生产入口：`toolchain/active` 在仓库里仍是 example；本脚本把仓库（不含 work/docs/.git）
复制到 `work/oss_probe/sandbox/`，只改副本里的 active 为 `oss_probe`，再在副本里跑 `run sim`。

覆盖项（对照方案 §11 P0b 行的通过条件）：
- 真实 FST/VCD 各一份，并用 pywellen 读回，和 TB 日志的逐拍预期序列（含提交的 golden CSV）比对；
- dump 开关：off/无 trace 编译不产文件；trace 编译 + `+DUMP=0` 运行时也不产文件；
- 同刻样例 t=105000：clk 0->1、valid_in 1->0、data_in 7->9（8 不可见），并记录同刻值变数；
- 同 seed 激励可复算：seed=7 跑两次 STIM_DIGEST 与逐拍 BEAT 行一致；seed=8 digest 不同；
- seed=0 的实测行为（Verilator 5.048 拒绝 0，见 evidence）；
- 实测版本：Verilator 与 pywellen（写进 summary）。

用法：`python3 framework/fixtures/oss_probe/probe.py [--keep-sandbox]`
证据落 `work/oss_probe/evidence/`（Git 忽略）；退出码 0=全部符合预期。
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
FIXTURE = Path(__file__).resolve().parent
WORK = REPO / "work" / "oss_probe"
SANDBOX = WORK / "sandbox"
EVIDENCE = WORK / "evidence"
IGNORE = {".git", "work", "docs", ".venv", "__pycache__", ".pytest_cache",
          "vendor", "site", ".uvcache", "locks"}

RUNS = [
    ("off", ["--wave", "off", "--seed", "7"], 0),
    ("fst_seed7", ["--wave", "fsdb", "--seed", "7"], 0),
    ("fst_seed7_repeat", ["--wave", "fsdb", "--seed", "7"], 0),
    ("vcd_seed7", ["--wave", "vcd", "--seed", "7"], 0),
    ("fst_seed8", ["--wave", "fsdb", "--seed", "8"], 0),
    ("fst_seed0", ["--wave", "fsdb", "--seed", "0"], 1),
]


def _copy_ignore(directory, names):
    base = Path(directory).name
    return [name for name in names
            if name in IGNORE or name == "work"
            or (base == "install" and name in ("vendor", "site"))
            or (base == "profiles" and name in ("_template",))]


def prepare_sandbox():
    if SANDBOX.exists():
        shutil.rmtree(SANDBOX)
    shutil.copytree(REPO, SANDBOX, ignore=_copy_ignore)
    (SANDBOX / "toolchain" / "active").write_text("oss_probe\n", encoding="utf-8")
    EVIDENCE.mkdir(parents=True, exist_ok=True)


def run_framework(name, extra):
    argv = [sys.executable, "script/framework.py", "run", "sim",
            "--scenario", "pubip", "--module", "oss_probe",
            "--no-record", "--wall", "300"] + list(extra)
    proc = subprocess.run(argv, cwd=SANDBOX, capture_output=True, text=True,
                          errors="replace", timeout=600)
    dest = EVIDENCE / name
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "framework_stdout.txt").write_text(proc.stdout, encoding="utf-8")
    (dest / "framework_stderr.txt").write_text(proc.stderr, encoding="utf-8")
    sim_log = SANDBOX / "pub_code" / "work" / "oss_probe" / "sim.log"
    if sim_log.is_file():
        shutil.copy2(sim_log, dest / "sim.log")
    waves = sorted((SANDBOX / "framework" / "fixtures" / "oss_probe" / "work" / "waves").glob("*"))
    for path in waves:
        if path.suffix in (".fst", ".vcd"):
            shutil.copy2(path, dest / path.name)
            path.unlink()
    return proc, dest


def readback(name, wave_suffix):
    dest = EVIDENCE / name
    log = dest / "sim.log"
    waves = sorted(dest.glob("*.fst" if wave_suffix == "fst" else "*.vcd"))
    if not log.is_file() or not waves:
        return {"ok": False, "reason": "缺 sim.log 或波形"}, None
    wave = waves[0]
    argv = [sys.executable, str(FIXTURE / "readback.py"),
            "--wave", str(wave), "--log", str(log),
            "--expect-csv", str(FIXTURE / "expected" / "beats_seed7.csv"),
            "--csv", str(dest / "beats.csv"), "--json"]
    env = dict(os.environ, PYTHONPATH=str(REPO / "work" / "deps"))
    proc = subprocess.run(argv, capture_output=True, text=True, errors="replace", env=env)
    (dest / "readback.json").write_text(proc.stdout or proc.stderr, encoding="utf-8")
    try:
        data = json.loads(proc.stdout)
    except ValueError as exc:
        del exc
        return {"ok": False, "reason": "readback 输出不是 JSON：%s" % proc.stderr[-300:]}, wave
    data["exit"] = proc.returncode
    return data, wave


def digest_of(log_path):
    text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else ""
    hit = re.search(r"STIM_DIGEST digest=([0-9a-f]+)", text)
    beats = [line for line in text.splitlines() if line.startswith("BEAT t=")]
    return (hit.group(1) if hit else None), beats


def direct_binary(prefix, dump, wave_file):
    """绕开 framework 直接跑已编译的探针二进制（验证运行时 dump 开关）。"""
    binary = SANDBOX / "framework" / "fixtures" / "oss_probe" / "work" / ("obj_" + prefix) / "probe_sim"
    if not binary.is_file():
        return {"ok": False, "reason": "没有二进制 %s" % binary}
    if wave_file.exists():
        wave_file.unlink()
    argv = [str(binary), "+SEED=7", "+verilator+seed+7", "+DUMP=%d" % dump,
            "+WAVE_FILE=%s" % wave_file]
    proc = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=300)
    return {"ok": proc.returncode == 0 and not wave_file.exists(),
            "exit": proc.returncode, "wave_exists": wave_file.exists(),
            "log_tail": (proc.stdout or "")[-400:]}


def counter_lint():
    """P0b 先跑 counter 的尝试：原样 TB 在 Verilator 5.048 上因 $srandom 编译失败。

    不用 --bbox-sys（方案禁止）；把最小失败样例存进 evidence，交 P1b 的 TB 播种适配宏。
    """
    sources = [
        "tb_common/tb_define.svh", "tb_common/tb_clk_rst_if.sv", "tb_common/tb_pkg.sv",
        "pub_code/testbench/pubip_counter/pubip_counter_if.sv",
        "pub_code/testbench/pubip_counter/pubip_counter_tb_pkg.sv",
        "pub_code/testbench/pubip_counter/tc/pubip_counter_tc_base.sv",
        "pub_code/testbench/pubip_counter/tc/pubip_counter_tc_basic.sv",
        "pub_code/testbench/pubip_counter/tc/pubip_counter_tc_max_end.sv",
        "pub_code/testbench/pubip_counter/tc/pubip_counter_tc_pow2_maxnum.sv",
        "pub_code/testbench/pubip_counter/tc/pubip_counter_tc_shift_width.sv",
        "pub_code/testbench/pubip_counter/tc/pubip_counter_tc_rst_clear.sv",
        "pub_code/testbench/pubip_counter/tc/pubip_counter_tc_cnt_rst.sv",
        "pub_code/testbench/pubip_counter/tc/pubip_counter_tc_cnt_end.sv",
        "pub_code/testbench/pubip_counter/tc/pubip_counter_tc_cycle.sv",
        "pub_code/testbench/pubip_counter/tc/pubip_counter_tc_all.sv",
        "pub_code/testbench/pubip_counter/pubip_counter_sim_top.sv",
        "pub_code/pubip_counter.v",
    ]
    argv = ["verilator", "--lint-only", "--timing", "-Wno-fatal",
            "-Itb_common", "-Ipub_code/testbench/pubip_counter",
            "-Ipub_code/testbench/pubip_counter/tc"] + sources
    proc = subprocess.run(argv, cwd=SANDBOX, capture_output=True, text=True, errors="replace",
                          timeout=600)
    text = (proc.stdout or "") + (proc.stderr or "")
    (EVIDENCE / "counter_lint.txt").write_text(text, encoding="utf-8")
    return {"ok": "'$srandom'" in text and "--bbox-sys" not in argv,
            "exit": proc.returncode,
            "error": [line for line in text.splitlines() if "$srandom" in line][:2],
            "evidence": str(EVIDENCE / "counter_lint.txt")}


def default_seed_runs():
    """不给 +verilator+seed 时跑两次：看默认 RNG 是否可复算（方案 §6.3 要求核实）。"""
    binary = SANDBOX / "framework" / "fixtures" / "oss_probe" / "work" / "obj_fst" / "probe_sim"
    if not binary.is_file():
        return {"ok": False, "reason": "没有二进制 %s" % binary}
    digests = []
    for _ in range(2):
        proc = subprocess.run([str(binary), "+SEED=7", "+DUMP=0"],
                              capture_output=True, text=True, errors="replace", timeout=300)
        hit = re.search(r"STIM_DIGEST digest=([0-9a-f]+)", proc.stdout or "")
        digests.append(hit.group(1) if hit else None)
    return {"ok": digests[0] is not None and digests[0] == digests[1],
            "digests": digests,
            "note": "相等说明 Verilator 默认种子固定；P1b 仍应在首跑前显式确定并保存 seed"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep-sandbox", action="store_true")
    args = ap.parse_args()
    prepare_sandbox()

    checks = []
    runs = {}
    for name, extra, expected in RUNS:
        proc, dest = run_framework(name, extra)
        runs[name] = {"exit": proc.returncode, "expected": expected,
                      "ok": proc.returncode == expected, "dir": str(dest)}
        checks.append({"check": "%s::framework_exit" % name,
                       "ok": proc.returncode == expected,
                       "expected": expected, "observed": proc.returncode})

    versions = {}
    for name in ("fst_seed7", "vcd_seed7"):
        text = (EVIDENCE / name / "sim.log").read_text(encoding="utf-8", errors="replace")
        hit = re.search(r"TOOL_VERSION sim (.+)$", text, re.MULTILINE)
        if hit:
            versions[name] = hit.group(1).strip()
        checks.append({"check": "%s::tool_version" % name, "ok": bool(hit),
                       "observed": hit.group(1).strip() if hit else None})

    # 1) off：无 trace 编译、不产波形
    off_log = (EVIDENCE / "off" / "sim.log").read_text(encoding="utf-8", errors="replace")
    checks.append({"check": "off::no_trace_compile",
                   "ok": "NO_TRACE_COMPILE" in off_log,
                   "observed": "NO_TRACE_COMPILE" if "NO_TRACE_COMPILE" in off_log else off_log[-160:]})
    checks.append({"check": "off::no_wave_file",
                   "ok": not list((EVIDENCE / "off").glob("*.fst")) + list((EVIDENCE / "off").glob("*.vcd"))})

    # 2) FST / VCD：真实波形 + pywellen 读回 + golden 逐拍比对
    fst, fst_wave = readback("fst_seed7", "fst")
    vcd, vcd_wave = readback("vcd_seed7", "vcd")
    for label, data, wave in (("fst", fst, fst_wave), ("vcd", vcd, vcd_wave)):
        ok = bool(data) and data.get("ok") and data.get("format", "").lower() == label
        checks.append({"check": "%s::readback_and_golden" % label, "ok": ok,
                       "observed": {"file": str(wave), "format": data.get("format"),
                                    "beats": data.get("beats_wave"),
                                    "mismatch_count": data.get("mismatch_count")}});
    same = (fst or {}).get("same_edge") or {}
    checks.append({"check": "same_time_edge",
                   "ok": bool(same) and same.get("clk") == {"pre": 0, "post": 1}
                         and same.get("valid_in") == {"pre": 1, "post": 0}
                         and same.get("data_in") == {"pre": 7, "post": 9}
                         and same.get("data_8_visible") is False,
                   "observed": same})
    checks.append({"check": "fst_vs_vcd_beats_equal",
                   "ok": (EVIDENCE / "fst_seed7" / "beats.csv").read_bytes()
                         == (EVIDENCE / "vcd_seed7" / "beats.csv").read_bytes()})

    # 3) 同 seed 复算与不同 seed / seed=0
    d7, b7 = digest_of(EVIDENCE / "fst_seed7" / "sim.log")
    d7r, b7r = digest_of(EVIDENCE / "fst_seed7_repeat" / "sim.log")
    d8, b8 = digest_of(EVIDENCE / "fst_seed8" / "sim.log")
    checks.append({"check": "same_seed_digest_equal",
                   "ok": bool(d7) and d7 == d7r, "observed": [d7, d7r]})
    checks.append({"check": "same_seed_beats_equal",
                   "ok": bool(b7) and b7 == b7r, "observed": [len(b7), len(b7r)]})
    checks.append({"check": "different_seed_digest_differs",
                   "ok": bool(d7) and bool(d8) and d7 != d8, "observed": [d7, d8]})
    seed0 = (EVIDENCE / "fst_seed0" / "sim.log").read_text(encoding="utf-8", errors="replace")
    seed0_errors = [line for line in seed0.splitlines()
                    if "must be an unsigned integer" in line]
    checks.append({"check": "seed0_rejected_by_verilator",
                   "ok": bool(seed0_errors),
                   "observed": seed0_errors[0] if seed0_errors else seed0[-200:]})

    # 4) 运行时 dump 开关（直接跑 trace 编译出的二进制）
    runtime_off = direct_binary("fst", 0, SANDBOX / "framework" / "fixtures" / "oss_probe" / "work" / "waves" / "runtime_off.fst")
    checks.append({"check": "runtime_dump_off_produces_no_file",
                   "ok": runtime_off["ok"], "observed": runtime_off})
    compile_off = direct_binary("off", 1, SANDBOX / "framework" / "fixtures" / "oss_probe" / "work" / "waves" / "compile_off.fst")
    checks.append({"check": "no_trace_binary_ignores_dump",
                   "ok": compile_off["ok"], "observed": compile_off})

    counter = counter_lint()
    checks.append({"check": "counter_blocked_by_srandom_without_bbox",
                   "ok": counter["ok"], "observed": counter})
    default_seed = default_seed_runs()
    checks.append({"check": "default_seed_deterministic",
                   "ok": default_seed["ok"], "observed": default_seed})

    summary = {
        "repo": str(REPO),
        "sandbox": str(SANDBOX),
        "versions": versions,
        "python": sys.version.split()[0],
        "pywellen": (EVIDENCE / "fst_seed7" / "readback.json").read_text(encoding="utf-8")[:200],
        "runs": runs,
        "checks": checks,
        "ok": all(item["ok"] for item in checks),
    }
    (EVIDENCE / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                            encoding="utf-8")
    for item in checks:
        print(("PASS " if item["ok"] else "FAIL ") + item["check"] +
              ("" if item["ok"] else "  observed=%s" % json.dumps(item.get("observed"), ensure_ascii=False)[:200]))
    print("证据：%s" % EVIDENCE)
    print("结论：%s" % ("PASS" if summary["ok"] else "FAIL"))
    if not args.keep_sandbox:
        shutil.rmtree(SANDBOX, ignore_errors=True)
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())