# 作者：vick 邮箱：ykun@yk9811.com

"""P4b 性能基线（方案 §10.5）：FST 生成/加载/extract/windows/diff 的时间与内存。

注明：pywellen 适配层首次读取会全量扫描并缓存值变（同一句柄只能有效流式消费一次），
所以“按信号子集”只省后续 Python 内存，不省首次加载；不宣称按窗口流式读取。
"""

import glob
import json
import os
import sys
import time
import tracemalloc

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))
WORK = os.path.join(REPO, "work", "p4_perf")
sys.path[:0] = [os.path.join(REPO, "work", "deps"),
                os.path.join(REPO, "toolchain", "eda-mcp", "src")]


def _measure(fn):
    tracemalloc.start()
    start = time.perf_counter()
    value = fn()
    elapsed = time.perf_counter() - start
    _current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return value, elapsed, peak


def _counter_waves():
    root = os.path.join(REPO, "work", "p1_verify", "sandbox")
    paths = sorted(glob.glob(os.path.join(root, "pub_code", "work", "pubip_counter",
                                          "waves", "**", "*.fst"), recursive=True))
    return paths


def _generate():
    """真实 FST 生成耗时：在 P1 沙箱跑一次 --wave all（唯一运行目录）。"""
    import subprocess
    root = os.path.join(REPO, "work", "p1_verify", "sandbox")
    if not os.path.isdir(root):
        return {"skipped": "缺 P1 沙箱（先跑 verify_p1.py）"}
    # 用当前仓库代码刷新沙箱的相关实现（沙箱可能早于本次修复生成）。
    import shutil
    for rel in ("framework/profile_run.py",
                "toolchain/profiles/oss_verilator/drivers/sim.py"):
        src = os.path.join(REPO, rel)
        dest = os.path.join(root, rel)
        if os.path.isfile(src):
            shutil.copyfile(src, dest)
    existing = set(glob.glob(os.path.join(
        root, "pub_code", "work", "pubip_counter", "waves", "run_*")))
    env = os.environ.copy()
    env["ADF_ROOT"] = root
    start = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, "script/framework.py", "run", "sim", "--scenario", "pubip",
         "--module", "pubip_counter", "--wave", "all", "--seed", "7", "--no-record"],
        cwd=root, env=env, capture_output=True, text=True, timeout=1200)
    elapsed = time.perf_counter() - start
    fresh_dirs = sorted(set(glob.glob(os.path.join(
        root, "pub_code", "work", "pubip_counter", "waves", "run_*"))) - existing)
    fresh = glob.glob(os.path.join(fresh_dirs[0], "*.fst")) if fresh_dirs else []
    return {"seconds": round(elapsed, 2), "rc": proc.returncode,
            "run_dirs": len(fresh_dirs), "files": len(fresh),
            "bytes": sum(os.path.getsize(path) for path in fresh),
            "note": "含 Verilator 编译；只统计本次新 run_* 目录的逐例 FST"}


def _cold_peak(mode, path):
    """冷启动进程峰值内存（ru_maxrss，KB）：选中 1 信号 vs 全部 33 信号。"""
    import subprocess
    code = (
        "import json,sys\n"
        "sys.path[:0]=[%r,%r]\n"
        "from eda_mcp.wellen_source import open_source\n"
        "src=open_source(%r)\n"
        "names=[s.hier for s in src.signals()]\n"
        "picked=names[:1] if %r=='selected' else names\n"
        "for name in picked: src.wave([name],0,None)\n"
        "src.close()\n"
        "import resource\n"
        "print(json.dumps({'peak_kb': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,"
        "'signals': len(picked)}))\n"
    ) % (os.path.join(REPO, "work", "deps"),
         os.path.join(REPO, "toolchain", "eda-mcp", "src"), path, mode)
    env = os.environ.copy()
    proc = subprocess.run([sys.executable, "-c", code], env=env,
                          capture_output=True, text=True, timeout=300)
    try:
        return json.loads((proc.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"error": (proc.stderr or "")[-300:]}


def main():
    os.makedirs(WORK, exist_ok=True)
    from eda_mcp.wellen_source import open_source
    from eda_mcp import sampling, timequery, diffwave
    waves = _counter_waves()
    if not waves:
        print("缺 P1 证据波形（先跑 verify_p1.py）", file=sys.stderr)
        return 1
    total = sum(os.path.getsize(path) for path in waves)
    data = {"fst": {"count": len(waves), "bytes": total,
                    "per_file": [{"name": os.path.basename(path),
                                  "bytes": os.path.getsize(path)} for path in waves]}}
    data["fst_generation"] = _generate()
    fst = waves[0]
    # hierarchy 单独计量（info 只解析层次/元信息）。
    def _hierarchy():
        src = open_source(fst)
        try:
            return src.info()
        finally:
            src.close()
    info_only, elapsed, peak = _measure(_hierarchy)
    data["hierarchy"] = {"seconds": round(elapsed, 4), "peak_bytes": peak,
                         "signals": None}
    def _signals_only():
        src = open_source(fst)
        try:
            return src.signals()
        finally:
            src.close()
    sigs, elapsed, peak = _measure(_signals_only)
    data["signals_only"] = {"seconds": round(elapsed, 4), "peak_bytes": peak,
                            "count": len(sigs)}
    data["cold_process"] = {"selected": _cold_peak("selected", fst),
                            "all": _cold_peak("all", fst),
                            "note": "ru_maxrss（macOS 单位为 bytes）含解释器/导入基线；只对照增量"}

    def _load():
        src = open_source(fst)
        try:
            info = src.info()
            signals = src.signals()
            return src, len(signals), info
        except Exception:
            src.close()
            raise
    (src, count, info), elapsed, peak = _measure(_load)
    data["load"] = {"seconds": round(elapsed, 4), "peak_bytes": peak,
                    "signals": count, "format": info.get("format"),
                    "note": "info() 触发 pywellen 全量扫描/缓存"}
    try:
        def _single():
            return src.wave([src.signals()[0].hier], 0, None)[0].changes
        changes, elapsed, peak = _measure(_single)
        data["single_signal"] = {"seconds": round(elapsed, 4),
                                 "peak_bytes": peak, "changes": len(changes)}
        clock = next((sig.hier for sig in src.signals() if sig.hier.endswith(".clk")),
                     src.signals()[0].hier)
        node = src.signals()[1].hier

        def _extract():
            return sampling.extract(src, clock, [("data", node)],
                                    t0=0, t1=None)
        result, elapsed, peak = _measure(_extract)
        data["extract"] = {"seconds": round(elapsed, 4), "peak_bytes": peak,
                           "samples": result.get("samples"),
                           "beats": result.get("beats")}

        def _windows():
            return timequery.find_time_windows(src, "%s == 0" % node, 0,
                                               int(info.get("end_time") or 1) + 1)
        result, elapsed, peak = _measure(_windows)
        data["windows"] = {"seconds": round(elapsed, 4), "peak_bytes": peak,
                           "total_hits": result.get("total_hits")}
        src.close()

        second = open_source(waves[-1])
        try:
            def _diff():
                return diffwave.compare_sources([open_source(fst), second])
            result, elapsed, peak = _measure(_diff)
            data["diff"] = {"seconds": round(elapsed, 4), "peak_bytes": peak,
                            "compared": result.get("compared"),
                            "first": result.get("first_divergence")}
        finally:
            second.close()
    finally:
        try:
            src.close()
        except Exception:
            pass
    data["boundary"] = ("pywellen 首次读取全量缓存：单信号/子集不减少首次扫描时间与峰值；"
                        "streaming 仍需后端支持，见交接 P2a/P4b")
    with open(os.path.join(WORK, "perf.json"), "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    print(json.dumps({key: data[key] for key in ("fst_generation", "hierarchy",
                                                "signals_only", "load", "single_signal",
                                                "extract", "windows", "diff",
                                                "cold_process")},
                     ensure_ascii=False, indent=2))
    print("证据：%s" % os.path.join(WORK, "perf.json"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
