#!/usr/bin/env python3
"""P0b 探针回读：用 pywellen 读真实 FST/VCD，和 TB 日志的逐拍序列（预期序列）比对。

用法（pywellen 不在仓库依赖里，探针从 work/deps 里取）：
  PYTHONPATH=work/deps python3 framework/fixtures/oss_probe/readback.py \
      --wave work/oss_probe/evidence/fst/wave.fst --log work/oss_probe/evidence/fst/sim.log \
      --expect-csv framework/fixtures/oss_probe/expected/beats_seed7.csv --json

输出：波形元数据（格式/timescale/版本）、逐拍比对结果、同刻样例（t=105000）的沿前/沿后值。
退出码：0 = 逐拍一致且同刻样例符合 §7.3.1；1 = 不一致；2 = 依赖/文件问题。
"""

import argparse
import json
import os
import re
import sys

# (TB 日志字段名, 波形信号名, 进制)；wide 的 TB 字段叫 wide、波形信号叫 wide_q。
NODES = [
    ("clk", "clk", "d"), ("valid_in", "valid_in", "d"), ("data_in", "data_in", "x"),
    ("ready", "ready", "d"), ("valid_out", "valid_out", "d"),
    ("data_out", "data_out", "x"), ("state", "state", "d"), ("cnt", "cnt", "x"),
    ("acc0", "acc0", "x"), ("acc1", "acc1", "x"), ("acc2", "acc2", "x"),
    ("acc3", "acc3", "x"), ("dsp_out", "dsp_out", "x"), ("wide", "wide_q", "x"),
]
COLUMNS = ["time_ps"] + [name for name, _wave, _kind in NODES]
BEAT = re.compile(r"^BEAT t=(\d+) (.+)$")
SAME = re.compile(r"^SAME_EDGE t=(\d+)")


def _wellen():
    try:
        import pywellen
    except ImportError as exc:
        del exc
        sys.exit("找不到 pywellen：给 PYTHONPATH（本仓库探针用 `PYTHONPATH=work/deps`），"
                 "安装方式见 framework/fixtures/oss_probe/README.md")
    return pywellen


def _num(text, kind):
    return int(text, 16) if kind == "x" else int(text)


def _fmt(value, kind):
    return "%x" % value if kind == "x" else "%d" % value


def parse_log(path):
    beats, same_edge = [], None
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.rstrip("\n")
            hit = BEAT.match(line)
            if hit:
                fields = dict(item.split("=", 1) for item in hit.group(2).split())
                row = {"time_ps": int(hit.group(1))}
                for name, _wave, kind in NODES:
                    row[name] = _num(fields[name], kind)
                beats.append(row)
                continue
            hit = SAME.match(line)
            if hit:
                same_edge = int(hit.group(1))
    return beats, same_edge


def _vars(wf):
    top = [v for v in wf.all_vars() if v.full_name.startswith("oss_probe_tb.")]
    if not top:
        sys.exit("波形里没有 oss_probe_tb 作用域（层次名与 fixture 不符）")
    by_name = {}
    for var in top:
        by_name.setdefault(var.full_name.split(".")[-1], var)
    return by_name


def waveform_rows(path, beat_times):
    pywellen = _wellen()
    wf = pywellen.Waveform(path)
    by_name = _vars(wf)
    missing = [wave for _name, wave, _kind in NODES if wave not in by_name]
    if missing:
        sys.exit("波形缺信号：%s" % "、".join(missing))
    rows, problems = [], []
    for time_ps in beat_times:
        row = {"time_ps": time_ps}
        for name, wave, _kind in NODES:
            value = by_name[wave].signal.value_at(time_ps)
            if value is None:
                problems.append("%s @%d 无值" % (name, time_ps))
                row[name] = 0
            else:
                row[name] = value
        rows.append(row)
    return wf, by_name, rows, problems


def same_timestamp_changes(wf, by_name, time_ps, names):
    """同一时间步内选中节点的值变个数（证明同刻多事件成组可见）。"""
    selected = [by_name[name] for name in names if name in by_name]
    changes = []
    wf.stream_changes(lambda *args: changes.append(args), selected)
    by_time = {}
    for time_ps_, _sig, _value in changes:
        by_time.setdefault(time_ps_, 0)
        by_time[time_ps_] += 1
    return by_time.get(time_ps, 0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wave", required=True)
    ap.add_argument("--log", required=True)
    ap.add_argument("--expect-csv", default=None)
    ap.add_argument("--csv", default=None)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    beats, same_edge = parse_log(args.log)
    if not beats:
        sys.exit("日志里没有 BEAT 行：%s" % args.log)
    wf, by_name, rows, problems = waveform_rows(args.wave, [b["time_ps"] for b in beats])

    mismatches = []
    for index, (want, got) in enumerate(zip(beats, rows)):
        for name, _wave, kind in NODES:
            if want[name] != got[name]:
                mismatches.append("beat#%d t=%d %s: log=%s wave=%s"
                                  % (index, want["time_ps"], name,
                                     _fmt(want[name], kind), _fmt(got[name], kind)))

    result = {
        "wave": os.path.abspath(args.wave),
        "format": str(wf.file_format),
        "timescale": str(wf.timescale),
        "generator": str(wf.version),
        "beats_log": len(beats),
        "beats_wave": len(rows),
        "mismatches": mismatches[:10],
        "mismatch_count": len(mismatches),
        "problems": problems[:10],
    }

    same = {}
    if same_edge is not None:
        pre, post = {}, {}
        for name in ("clk", "valid_in", "data_in"):
            pre[name] = by_name[name].signal.value_at(same_edge - 1)
            post[name] = by_name[name].signal.value_at(same_edge)
        data8_visible = False
        for tick in range(same_edge - 1, same_edge + 4):
            if by_name["data_in"].signal.value_at(tick) == 8:
                data8_visible = True
        same = {
            "time_ps": same_edge,
            "clk": {"pre": pre["clk"], "post": post["clk"]},
            "valid_in": {"pre": pre["valid_in"], "post": post["valid_in"]},
            "data_in": {"pre": pre["data_in"], "post": post["data_in"]},
            "data_8_visible": data8_visible,
            "same_timestamp_changes": same_timestamp_changes(
                wf, by_name, same_edge, ("clk", "valid_in", "data_in")),
        }
        result["same_edge"] = same
        if not (same["clk"]["pre"] == 0 and same["clk"]["post"] == 1
                and same["valid_in"]["pre"] == 1 and same["valid_in"]["post"] == 0
                and same["data_in"]["pre"] == 7 and same["data_in"]["post"] == 9
                and not data8_visible):
            mismatches.append("同刻样例不符 §7.3.1：%s" % json.dumps(same))
            result["mismatch_count"] = len(mismatches)
            result["mismatches"] = mismatches[:10]

    if args.csv:
        os.makedirs(os.path.dirname(args.csv), exist_ok=True)
        with open(args.csv, "w", encoding="utf-8") as fh:
            fh.write(",".join(COLUMNS) + "\n")
            for row in rows:
                fh.write(",".join([str(row["time_ps"])] +
                                  [_fmt(row[name], kind)
                                   for name, _wave, kind in NODES]) + "\n")
        result["csv"] = os.path.abspath(args.csv)

    if args.expect_csv:
        import csv as csv_mod
        with open(args.expect_csv, encoding="utf-8") as fh:
            expect = list(csv_mod.DictReader(fh))
        kinds = {"time_ps": "d"}
        kinds.update({name: kind for name, _wave, kind in NODES})
        got = [{col: (str(row[col]) if kinds[col] == "d" else _fmt(row[col], kinds[col]))
               for col in COLUMNS} for row in rows]
        if len(expect) != len(got):
            mismatches.append("逐拍行数不同：expected=%d wave=%d" % (len(expect), len(got)))
        for index, (want, got_row) in enumerate(zip(expect, got)):
            for col in COLUMNS:
                if want.get(col) != got_row[col]:
                    mismatches.append("expected#%d %s: file=%s wave=%s"
                                      % (index, col, want.get(col), got_row[col]))
        result["mismatch_count"] = len(mismatches)
        result["mismatches"] = mismatches[:10]

    ok = not mismatches and not problems
    result["ok"] = ok
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("波形 %s（%s，timescale %s，%s）" % (os.path.basename(args.wave),
              result["format"], result["timescale"], result["generator"]))
        print("逐拍 %d 行：日志 %d / 波形 %d；不一致 %d 条"
              % (result["beats_wave"], result["beats_log"], result["beats_wave"],
                 result["mismatch_count"]))
        if same:
            print("同刻样例 t=%d：clk %s->%s，valid_in %s->%s，data_in %s->%s，data=8 可见=%s，同刻值变 %d 个"
                  % (same["time_ps"], same["clk"]["pre"], same["clk"]["post"],
                     same["valid_in"]["pre"], same["valid_in"]["post"],
                     same["data_in"]["pre"], same["data_in"]["post"],
                     same["data_8_visible"], same["same_timestamp_changes"]))
        for item in (mismatches + problems)[:10]:
            print("  " + item)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()