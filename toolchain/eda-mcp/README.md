# 作者：vick 邮箱：ykun@yk9811.com

# eda-mcp —— 开源波形观察面

FST/VCD 读取（pywellen）与波形算法库，供 `framework/dbg` 的
`waves/signals/wave/value/extract/windows/diff/fsm` 共用：

- `wellen_source.py`：FST/VCD → WaveSource（统一取值/时间刻度）；
- `wave_source.py`：WaveSource 接口、值编码、内存实现（算法回归）；
- `sampling.py`：pre/post、时钟沿、valid 门控的唯一实现；
- `timequery.py`/`diffwave.py`/`fsm.py`：区间、首分歧、状态转移；
- `wavedrom.py`：WaveDrom JSON 生成（`wave_from_source` 与 CLI 共用）；
- `predicate.py`：windows 表达式求值。

**安装**

```bash
python3 -m pip install ./toolchain/eda-mcp[wave]
```

安装后 `python3 script/framework.py dbg doctor` 自检。仅需公开依赖
（pywellen）；不提供 MCP 服务、SSH 远端调用、FFR/fsdbq/Verdi/NPI/FSDB。
二态限制见仓库 `rules/waveform.md`。
