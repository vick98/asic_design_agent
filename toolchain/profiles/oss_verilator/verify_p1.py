#!/usr/bin/env python3
"""P1b/P1c/P1d 真实驱动验收：在 ADF_ROOT 沙箱里用 oss_verilator 跑 pubip_counter。

- P1b：off/all 首跑逐例结果一致；单变体只编译一次；变体分组；seed 显式且可复算；
- P1b：TB 播种适配后 counter 恢复 74/74（逐例 PASS 检查数合计）；
- P1c：all 产 7 份逐例 FST，off 零份；路径是相对 local_root 的 work 路径；
- P1d：真实 driver 的 replay_script 不重新编译、复用同一可执行文件，只改 +DUMP 就能出波形。

用法：python3 toolchain/profiles/oss_verilator/verify_p1.py
证据：work/p1_verify/evidence/（Git 忽略）。退出码 0 = 全部预期成立。
"""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))
WORK = os.path.join(REPO, "work", "p1_verify")
SANDBOX = os.path.join(WORK, "sandbox")
EVIDENCE = os.path.join(WORK, "evidence")
MODULE = "pubip_counter"


def _ignore(directory, names):
    base = os.path.basename(directory)
    skip = {".git", "work", "docs", ".venv", "__pycache__", ".pytest_cache",
            ".uvcache", "locks"}
    return [name for name in names if name in skip
            or (base == "install" and name in ("vendor", "site", "upstream"))]


def _driver():
    path = os.path.join(REPO, "toolchain", "profiles", "oss_verilator",
                        "drivers", "sim.py")
    spec = importlib.util.spec_from_file_location("oss_verilator_driver", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _prepare():
    if os.path.isdir(SANDBOX):
        shutil.rmtree(SANDBOX)
    os.makedirs(EVIDENCE, exist_ok=True)
    shutil.copytree(REPO, SANDBOX, ignore=_ignore)
    with open(os.path.join(SANDBOX, "toolchain", "active"), "w", encoding="utf-8") as fh:
        fh.write("oss_verilator\n")


def _run(name, extra, expected_rc):
    proc = subprocess.run(
        [sys.executable, "script/framework.py", "run", "sim",
         "--scenario", "pubip", "--module", MODULE, "--no-record"] + list(extra),
        cwd=SANDBOX, capture_output=True, text=True, errors="replace", timeout=1200)
    dest = os.path.join(EVIDENCE, name)
    if os.path.isdir(dest):
        shutil.rmtree(dest)
    module_dir = os.path.join(SANDBOX, "pub_code", "work", MODULE)
    shutil.copytree(module_dir, dest)
    with open(os.path.join(dest, "cli.out"), "w", encoding="utf-8") as fh:
        fh.write((proc.stdout or "") + (proc.stderr or ""))
    # R2a：整次运行的 CLI 日志带 run_<id> 且不再被同名覆盖；按 mtime 取本次那份。
    candidates = [item for item in os.listdir(dest)
                  if item.startswith("sim") and item.endswith(".log")
                  and "replay" not in item]
    log_text = ""
    if candidates:
        path = max(candidates, key=lambda item: os.path.getmtime(
            os.path.join(dest, item)))
        with open(os.path.join(dest, path), encoding="utf-8", errors="replace") as fh:
            log_text = fh.read()
    return {"rc": proc.returncode, "expected": expected_rc, "dir": dest,
            "log": log_text, "ok": proc.returncode == expected_rc}




def _case_results(parsed):
    """首跑逐例身份与结果；来自驱动按真实 TB 标记核验后的 executed_cases。"""
    return [(entry.get("variant"), entry.get("case"), str(entry.get("seed")),
            entry.get("result")) for entry in (parsed or {}).get("executed_cases") or []]


def _checks(parsed, root):
    """逐例 PASS 数与 P4a 口径一致：读驱动核验过的 executed_cases 对应日志。"""
    total = 0
    for entry in (parsed or {}).get("executed_cases") or ():
        path = os.path.join(root, str(entry.get("log") or ""))
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8", errors="replace") as fh:
            matched = re.search(r"PASS\s+:\s+(\d+)", fh.read())
        if matched:
            total += int(matched.group(1))
    return total


def main():
    _prepare()
    driver = _driver()
    checks = []
    runs = {
        "all": _run("all", ["--wave", "all", "--seed", "7"], 0),
        "off": _run("off", ["--wave", "off", "--seed", "7"], 0),
        "cycle": _run("cycle", ["--wave", "all", "--seed", "7",
                               "--define", "PUBIP_CNT_CYCLE"], 0),
        "seed0": _run("seed0", ["--wave", "all", "--seed", "0"], 1),
    }
    logs = {name: runs[name]["log"] for name in runs}
    parsed = {name: driver.parse("sim", logs[name], "") for name in ("all", "off", "cycle")}

    def add(name, ok, observed):
        checks.append({"check": name, "ok": bool(ok), "observed": observed})

    for name, info in runs.items():
        add("%s::exit" % name, info["ok"], info["rc"])
    add("all::seven_cases", len(parsed["all"]["executed_cases"]) == 7,
        len(parsed["all"]["executed_cases"]))
    add("all::single_compile", len(parsed["all"]["compiled_variants"]) == 1,
        parsed["all"]["compiled_variants"])
    add("off::seven_cases", len(parsed["off"]["executed_cases"]) == 7,
        len(parsed["off"]["executed_cases"]))
    add("off::no_compile_dup", len(parsed["off"]["compiled_variants"]) == 1,
        parsed["off"]["compiled_variants"])
    add("all_off::same_case_results",
        _case_results(parsed["all"]) == _case_results(parsed["off"]),
        {"all": _case_results(parsed["all"]), "off": _case_results(parsed["off"])})
    add("counter::74_checks", _checks(parsed["all"], SANDBOX) == 74,
        _checks(parsed["all"], SANDBOX))
    add("all::seven_waves", len(parsed["all"]["waves"]) == 7,
        parsed["all"]["waves"])
    add("off::zero_waves", not parsed["off"]["waves"],
        parsed["off"]["waves"])
    add("all::waves_relative_work_paths",
        all(entry["path"].startswith("pub_code/work/%s/waves/" % MODULE)
            for entry in parsed["all"]["waves"]),
        [entry["path"] for entry in parsed["all"]["waves"]][:2])
    variants = sorted(item["variant"] for item in parsed["cycle"]["compiled_variants"])
    add("cycle::two_variants_once_each",
        variants == ["PUBIP_CNT_CYCLE", "base"], variants)
    add("cycle::eight_cases", len(parsed["cycle"]["executed_cases"]) == 8,
        len(parsed["cycle"]["executed_cases"]))
    seed0_text = open(os.path.join(runs["seed0"]["dir"], "cli.out"),
                      encoding="utf-8").read()
    add("seed0::rejected_with_reason", "正整数" in seed0_text,
        seed0_text.strip().splitlines()[:2])

    # P1d：真实 replay_script 不重新编译，复用同一可执行文件 + 运行时 DUMP 开关出波形。
    profile = {"local_root": SANDBOX, "id": "oss_verilator"}
    failed = [{"module": MODULE, "variant": "base", "case": "basic", "seed": "7",
               "result": "FAIL", "fail": 1}]
    # R2a：重放必须用本次（all 档）运行的 run_<id>/ 二进制与日志，从波形路径取运行号。
    wave_ids = [m.group(1) for m in (re.search(r"/waves/(run_[0-9a-f]+)/", entry["path"])
                                     for entry in parsed["all"]["waves"]) if m]
    wave_id = sorted(wave_ids)[0] if wave_ids else ""
    script = driver.replay_script(profile, "pubip", "", MODULE, wave="on-fail",
                                  wave_format="fst", failed=failed, wave_id=wave_id)
    replay = subprocess.run(["bash", "-s"], input=script, cwd=SANDBOX,
                            capture_output=True, text=True, errors="replace",
                            timeout=600)
    rtext = (replay.stdout or "") + (replay.stderr or "")
    rparsed = driver.parse("sim", rtext, "")
    rdir = os.path.join(EVIDENCE, "replay")
    os.makedirs(rdir, exist_ok=True)
    with open(os.path.join(rdir, "replay.log"), "w", encoding="utf-8") as fh:
        fh.write(rtext)
    add("replay::no_recompile",
        not any("verilator --binary" in line for line in script.splitlines()),
        [line for line in script.splitlines() if line.strip()][:2])
    add("replay::passes_on_rerun",
        bool(rparsed.get("replay_cases")) and
        rparsed["replay_cases"][0]["result"] == "PASS",
        rparsed.get("replay_cases"))
    add("replay::wave_written_by_runtime_dump",
        len(rparsed.get("waves") or []) == 1, rparsed.get("waves"))

    summary = {"repo": REPO, "sandbox": SANDBOX, "checks": checks,
               "ok": all(item["ok"] for item in checks)}
    with open(os.path.join(EVIDENCE, "summary.json"), "w", encoding="utf-8") as fh:
        fh.write(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    for item in checks:
        print(("PASS " if item["ok"] else "FAIL ") + item["check"])
    print("证据：%s" % EVIDENCE)
    print("结论：%s" % ("PASS" if summary["ok"] else "FAIL"))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
