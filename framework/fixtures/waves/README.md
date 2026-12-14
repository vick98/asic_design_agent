# Wave fixtures（P2a/P2c）

| 文件 | 来源与生成方式 | 用途 |
|---|---|---|
| `probe_2state.fst` / `probe_2state.vcd` | 生成物，请勿手改。由 `framework/fixtures/oss_probe` 的 TB（seed=7、`+DUMP=1`）分别用 `verilator --trace-fst` 与 `--trace` 跑一次后导出；FST/VCD 是同一份 2 态仿真数据 | 两格式取值一致、黄金逐拍序列（P2a/P2c） |
| `fourstate.vcd` | **手写**四态 fixture（不是 Verilator 生成，x/z 不能由 2 态工具伪造） | 1bit/宽总线/前导零/real/x/z、t=10 同刻样例（§7.3.1） |
| `alias_2state.vcd` | **手写**普通 VCD，多个 `$var` 名共享同一 idcode（`!`=3 个时钟别名、`"`=2 个数据别名） | 重复别名：signals 全列、任一别名取值/值变一致、iter_changes 同刻不重复计事件（§10.1） |

重生成 `probe_2state.*`：

```bash
cd framework/fixtures/oss_probe
verilator --binary --timing -Wno-fatal --top-module oss_probe_tb -Mdir /tmp/p2_fst -o probe_fst --trace-fst rtl/oss_probe_dut.sv tb/oss_probe_tb.sv
verilator --binary --timing -Wno-fatal --top-module oss_probe_tb -Mdir /tmp/p2_vcd -o probe_vcd --trace rtl/oss_probe_dut.sv tb/oss_probe_tb.sv
/tmp/p2_fst/probe_fst +SEED=7 +verilator+seed+7 +DUMP=1 +WAVE_FILE=<仓库>/framework/fixtures/waves/probe_2state.fst
/tmp/p2_vcd/probe_vcd +SEED=7 +verilator+seed+7 +DUMP=1 +WAVE_FILE=<仓库>/framework/fixtures/waves/probe_2state.vcd
```

`fourstate.vcd` 由人读改；改动后跑 `toolchain/eda-mcp/tests/test_wave_source.py` 与 `framework/tests/test_sampling.py` 复核。