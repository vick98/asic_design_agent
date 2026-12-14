# P0b 最小 OSS 探针 fixture

用途：在纯本机、纯开源依赖上验证「仿真产出波形 → pywellen 读回 → 逐拍序列比对」，
为 P1b（真实 driver/TB 宏）、P2a（WaveSource 适配）、P2c（共享采样器）去风险。
依据：`work/2026-12-13_oss_debug_simplification_plan.md` §11 P0b 行、§5–§7、§11.1。

## 输入与文件

| 文件 | 说明 |
|---|---|
| `rtl/oss_probe_dut.sv` | 覆盖 FIFO 握手、三态 FSM、两拍 DSP 流水、generate/数组累加器、64bit 宽总线 |
| `tb/oss_probe_tb.sv` | 标准系统任务 TB：运行时 dump 开关、逐拍 `$strobe` 后值快照、同刻样例、随机段与激励摘要 |
| `expected/beats_seed7.csv` | 预期序列（seed=7）：TB 日志逐拍 `BEAT` 行，十六进制字段按 16 进制存；生成方式见下 |
| `readback.py` | 探针回读：pywellen 读 FST/VCD，与日志/golden 逐拍比对，并核对同刻样例 |
| `probe.py` | 探针 runner：ADF_ROOT 沙箱里用 `framework.py run` 跑最小剖面，取证到 `work/oss_probe/evidence/` |

探针剖面在 `toolchain/profiles/oss_probe/`（transport=local，Verilator 本机执行）；
**仓库的 `toolchain/active` 不动**，探针只改沙箱副本里的 active。

## 生成与重生成

```bash
# 依赖：Verilator 5.048（PATH 上）+ pywellen（探针从 work/deps 取，不进仓库依赖）
python3 -m pip install --target work/deps --no-cache-dir pywellen

# 一条命令跑全部探针并取证（退出码 0 = 全部符合预期）
python3 framework/fixtures/oss_probe/probe.py
```

`expected/beats_seed7.csv` 是**生成物，请勿手改**：它由探针 TB 的 `BEAT` 行导出；重生成步骤：

```bash
# 1) 在沙箱里跑一次 seed=7 的 FST 探针（或直接跑已编译二进制），保留 sim.log
# 2) 从 sim.log 的 BEAT 行按 time_ps,clk,... 顺序导出；十进制字段照抄，
#    data_in/data_out/cnt/acc0..3/dsp_out/wide 用 16 进制无 0x 前缀
# 3) readback.py --expect-csv 复查 0 条不一致后再提交
```

## 实测结果（2026-12-13，本机）

- Python 3.14.5 / pytest 9.0.3 / Verilator 5.048 2026-04-26 / pywellen 0.25.7（来自 PyPI）。
- FST 与 VCD 各 26 拍，pywellen 读回与 TB 日志、golden 全部一致（0 条不一致）。
- 同刻样例 t=105000ps：clk pre/post = 0/1、valid_in 1/0、data_in 7/9；同刻值变 3 个，
  `data=8` 在任何 tick 都不可见——与方案 §7.3.1「默认 post 导出 9、`--sample pre` 导出 7」一致。
- dump 开关：`--wave off`（不带 `--trace` 编译）不产文件；trace 编译 + 运行时 `+DUMP=0` 也不产文件。
- seed：同 seed 两次 `STIM_DIGEST` 与 26 行 BEAT 全同；seed=8 digest 不同；
  seed=0 被 Verilator 拒绝（`must be an unsigned integer, greater than 0`）；
  不给 `+verilator+seed` 时默认种子固定（两次 digest 相同，见证据）——P1b 仍须在首跑前显式定 seed 并保存。
- 原 pubip_counter TB 在本版本 Verilator 上因 `$srandom` 编译失败（未用 `--bbox-sys`），
  最小失败样例在 `work/oss_probe/evidence/counter_lint.txt`，交 P1b 的 TB 播种适配宏解决。

## 证据

`work/oss_probe/evidence/`（Git 忽略）：每个 run 一组 `framework_stdout/stderr.txt` + `sim.log` + 波形，
`readback.json`、`beats.csv`、`counter_lint.txt`、`summary.json`。