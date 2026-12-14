"""P0b 最小 OSS 探针驱动（Verilator 本机执行）。

只给 `framework/fixtures/oss_probe` 这一个最小 fixture 用，不是生产 driver：
- 不读 `.f` 清单，直接编译 fixture 的 rtl/tb；
- 把现有 CLI 的 `--wave fsdb` 解释为 FST、`--wave vcd` 为 VCD（P1b 引入 `--wave-format` 后废弃）；
- 本机通道下 LocalTransport.waves() 恒空（§6.4 由 P1c 解决），波形路径由探针 runner 自己收。

契约（toolchain/CONTRACT.md）：`remote_script(...)` 出脚本、`parse(capability, log, ...)` 出 checks。
"""

import re

WAVE_EXT = {"fst": "fst", "vcd": "vcd", "off": ""}


def _root(profile):
    return str(profile["local_root"]).rstrip("/")


def _fmt(wave):
    if wave == "fsdb":
        return "fst"
    if wave == "vcd":
        return "vcd"
    return "off"


def build_line(root, fmt):
    trace = {"fst": "--trace-fst", "vcd": "--trace", "off": ""}[fmt]
    obj = "framework/fixtures/oss_probe/work/obj_" + fmt
    return (
        "verilator --binary --timing -Wno-fatal --top-module oss_probe_tb "
        "-Mdir %s -o probe_sim %s "
        "\"%s/framework/fixtures/oss_probe/rtl/oss_probe_dut.sv\" "
        "\"%s/framework/fixtures/oss_probe/tb/oss_probe_tb.sv\""
    ) % (obj, trace, root, root)


def run_line(root, fmt, seed, tc, dump, wave_file):
    return (
        "./framework/fixtures/oss_probe/work/obj_%s/probe_sim "
        "+SEED=%s +verilator+seed+%s +DUMP=%d +WAVE_FILE=\"%s\" +TC=\"%s\" 2>&1"
    ) % (fmt, seed, seed, dump, wave_file, tc or "probe_tc_all")


def remote_script(profile, scenario, sys_name, module, wave="off", coverage=False,
                  compile_only=False, tc="", seed="", seeds=None, wall=3600,
                  timeout_us="", defines=()):
    del scenario, sys_name, module, coverage, wall, timeout_us, defines
    root = _root(profile)
    fmt = _fmt(wave)
    ext = WAVE_EXT[fmt]
    lines = [
        "set -u",
        'cd "%s"' % root,
        'echo "TOOL_VERSION sim $(verilator --version 2>&1 | head -n 1)"',
        "mkdir -p framework/fixtures/oss_probe/work/waves",
        "mkdir -p framework/fixtures/oss_probe/work/obj_%s" % fmt,
        build_line(root, fmt) + " || { echo COMPILE_FAIL; exit 2; }",
    ]
    if ext:
        lines.append('echo "WAVE_FORMAT %s"')
        lines.append("echo WAVE_COMPILE_OK")
    else:
        lines.append("echo NO_TRACE_COMPILE")
    if compile_only:
        lines.append("echo COMPILE_ONLY")
        return "\n".join(lines)
    dump = 0 if fmt == "off" else 1
    for item in (seeds or [seed]):
        value = str(item or "7")
        wave_file = "framework/fixtures/oss_probe/work/waves/wave_%s_seed%s.%s" % (fmt, value, ext) if ext else "none"
        lines.append('rm -f "%s"' % wave_file)
        lines.append(run_line(root, fmt, value, tc, dump, wave_file))
        if ext:
            lines.append('if [ -f "%s" ]; then echo WAVE_FILE_EXISTS path=%s; '
                         'else echo WAVE_FILE_MISSING path=%s; fi'
                         % (wave_file, wave_file, wave_file))
    return "\n".join(lines)


def parse(capability, log_text, artifact_dir=""):
    del capability, artifact_dir
    text = log_text or ""
    checks = {
        "result_pass": len(re.findall(r"RESULT\s*:\s*PASS", text)),
        "result_fail": len(re.findall(r"RESULT\s*:\s*FAIL", text)),
        "compile_error": 1 if "COMPILE_FAIL" in text else 0,
        "sim_crash": 1 if ("%Error" in text and "RESULT" not in text) else 0,
    }
    versions = re.search(r"TOOL_VERSION sim (.+)$", text, re.MULTILINE)
    if versions:
        checks["tool_versions"] = {"sim": versions.group(1).strip()}
    cases = len(re.findall(r"CHECK PASS", text))
    if cases:
        checks["cases_run"] = cases
    return checks


def rsync_line(profile):
    del profile
    return "echo LOCAL_TRANSPORT_NO_SYNC"


def pull_line(profile, sys_name, capability, scope=None):
    del profile, sys_name, capability, scope
    return "echo LOCAL_TRANSPORT_NO_PULL"