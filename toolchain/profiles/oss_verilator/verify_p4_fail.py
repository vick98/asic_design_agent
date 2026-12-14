# 作者：vick 邮箱：ykun@yk9811.com

"""P4a 硬性收口③：真实 counter 驱动上的自然 FAIL 注入，验证 on-fail 重放链路。

在 ADF_ROOT 沙箱里把 counter 计分板的比较条件改坏（不改仓库文件），用
oss_verilator 驱动跑 --wave on-fail：
- 场景 reproduced：比较恒不相等 → 首跑 FAIL，重放仍 FAIL（同二进制/同 seed）；
- 场景 not_reproduced：只在 dump 关闭时判错 → 首跑 FAIL，重放（dump 开）PASS。
两个场景均检查“原 FAIL 不被改写”“重放波形存在”“replay_cases 状态正确”。

用法：python3 toolchain/profiles/oss_verilator/verify_p4_fail.py
证据：work/p4_fail/evidence/*.json；退出码 0 = 两种链路结论都符合预期。
"""

import json
import os
import shutil
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))
WORK = os.path.join(REPO, "work", "p4_fail")
SANDBOX = os.path.join(WORK, "sandbox")
EVIDENCE = os.path.join(WORK, "evidence")
MODULE = "pubip_counter"
SCB = "pub_code/testbench/pubip_counter/pubip_counter_tb_scoreboard.svh"


def _prepare():
    if os.path.isdir(SANDBOX):
        shutil.rmtree(SANDBOX)
    os.makedirs(EVIDENCE, exist_ok=True)
    skip = {".git", "work_dbg", ".pytest_cache", "__pycache__", "work"}
    shutil.copytree(REPO, SANDBOX, ignore=shutil.ignore_patterns(*skip))
    with open(os.path.join(SANDBOX, "toolchain", "active"), "w", encoding="utf-8") as fh:
        fh.write("oss_verilator\n")


def _patch(transform):
    path = os.path.join(SANDBOX, SCB)
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    fixed = transform(text)
    assert fixed != text, "注入失败：计分板比较条件没有匹配到"
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(fixed)


def _run_sim():
    os.environ["ADF_ROOT"] = SANDBOX
    if REPO not in sys.path:
        sys.path.insert(0, REPO)
    from framework.profile_run import run_sim
    return run_sim({"scenario": "pubip", "module": MODULE, "wave": "on-fail",
                    "wave_format": "fst", "seeds": ["7"], "no_record": True,
                    "timeout_us": "600000"})


def _scenario(name, transform, expected):
    work = os.path.join(WORK, name)
    if os.path.isdir(work):
        shutil.rmtree(work)
    _prepare()
    _patch(transform)
    result = _run_sim()
    checks = result.get("checks") or {}
    replay = checks.get("replay_cases") or []
    wave_dir = os.path.join(SANDBOX, "pub_code", "work", MODULE, "waves")
    waves = []
    if os.path.isdir(wave_dir):
        for base, _dirs, files in os.walk(wave_dir):
            waves.extend(os.path.relpath(os.path.join(base, name), wave_dir)
                         for name in files
                         if name.endswith((".fst", ".vcd")))
        waves = sorted(waves)
    payload = {
        "scenario": name, "expected": expected, "status": result.get("status"),
        "summary": result.get("summary"),
        "primary": checks.get("cases") or [],
        "replay": replay,
        "waves": waves,
        "replay_log": checks.get("replay_log") or [],
    }
    with open(os.path.join(EVIDENCE, name + ".json"), "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    return payload


def main():
    payloads = []
    payloads.append(_scenario(
        "reproduced",
        lambda text: text.replace(
            "dut_it.m_out_cnt !== exp_it.m_exp_cnt",
            "dut_it.m_out_cnt !== (exp_it.m_exp_cnt ^ 1)"), "reproduced"))
    payloads.append(_scenario(
        "not_reproduced",
        lambda text: text.replace(
            "else if (dut_it.m_out_en !== exp_it.m_exp_en ||",
            "else if (!tb_pkg::tb_dump_on() || dut_it.m_out_en !== exp_it.m_exp_en ||"),
        "not_reproduced"))
    ok = True
    for payload in payloads:
        replay = payload["replay"]
        statuses = {item.get("status") for item in replay}
        primary_ok = all(item.get("primary_result") == "FAIL" for item in replay)
        waves_ok = bool(payload["waves"])
        expected_ok = payload["expected"] in statuses
        detail = ("场景 %s：首跑保留 FAIL=%s，重放状态=%s，波形=%s，期望=%s"
                  % (payload["scenario"], primary_ok, sorted(statuses),
                     len(payload["waves"]), payload["expected"]))
        print(detail)
        ok = ok and primary_ok and waves_ok and expected_ok
    print("结论：%s" % ("通过" if ok else "失败"))
    print("证据：%s" % EVIDENCE)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
