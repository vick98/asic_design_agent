# 作者：vick 邮箱：ykun@yk9811.com

# 调试（开源观察面）

调试顺序仍是**先日志、再复现、再波形**。本文件只讲最终工具集：`dbg` 的
`doctor/ctx/waves/signals/wave/value/extract/windows/diff/fsm`，全部走本地
FST/VCD（eda_mcp.wellen_source），不调用 FFR/fsdbq/vcd2fsdb，也不提供
`design/npi/trace/active/X 根因`。

## 先看日志

先读运行日志与逐例结论（`run sim` 输出、`<sys>/work/**/sim*.log`）：日志里
`RESULT`/检查项直接指向失败拍时，不要先上波形。日志能定位到用例与检查项时，
先改 TB/激励或回到复现，而不是盲目铺波形。

## 先复现

- 首跑 FAIL 后用同一可执行文件、相同输入与 seed 重放（`run sim --wave on-fail`），
  原 FAIL 不改写；重放结论可能是 `reproduced/not_reproduced/inconclusive`。
- 状态、波形与运行记录通过 R 号关联：`dbg <sys> waves --run R001` 先看本次波形。

## 波形与设计查询

1. **先看有什么**：`dbg <sys> waves` 列运行记录登记的 FST/VCD 与新鲜度；
   `dbg <sys> signals --case N --pattern '*状态*'` 列信号；拿全名用 `--as-args`。
2. **单点/逐拍**：`value --case N -s <信号> --time <时>`；整帧比对用
   `extract --case N --clock <clk> --valid <sig> --node <名>=<路径>`（默认
   `sample=post`、`valid_sample=pre`，同刻口径见 `rules/waveform.md`）。
3. **条件区间**：`windows --expr "<布尔表达式>"` 给可决区间，不可决（含 x/z）单列；
   `--limit` 截断会显式标 `truncated`，不得当完整结果。
4. **首分歧**：多 R 共享一个身份（跨文件/跨运行）用
   `diff --run R001 --run R002 --case basic --seed 7`；同一运行内多 case 用
   `diff --run R001 --case basic --case cnt_end`（只允许一个维度重复，禁笛卡尔积）；
   缺失信号/位宽不符/无公共窗口/时钟沿失配都会报不可比较；跨 seed 比较必须显式
   `--seed ... --allow-cross-seed`；时钟模式可用 `--edge posedge|negedge` 与
   `--sample pre|post`。
5. **状态转移**：`fsm -s <状态寄存器> --clock <clk>`（不给 clock 用原始值变口径）；
   只看波形，不查 NPI、不附驱动值、不推断可达性、不做 enum 映射。
6. **展示**：`wave -s <信号>... -t T -c C` 或 `--start/--end` 写 WaveDrom JSON 到
   `<sys>/work/dbg/`；`--summary flip` 显式写翻转段 sidecar。每次查询分配唯一证据文件名（同目录临时写入后原子发布），结果里的文件路径与本次 `fp` 一起返回，前次证据不被覆盖；导出失败按错误出口，不返回半成品路径。

## 证据与指纹

每次查询输出一行 `fp:`（波形相对路径、R 号、格式/size/mtime、seed/case、
后端版本、sampling、继承项）。不同波形来源的证据不许拼成一条推理链；引用时把
R 号写进事项。`dbg` 只读，不改 `state.json`。

## 二态限制

开源仿真默认二态（Verilator）。x/z 只能来自手写四态 fixture；任何 PASS 都不得
解释为四态覆盖或门级签核结论。`extract` 中 valid=x/z 与无历史值分开计数，
不补 0。

## 小结

先日志（RESULT/检查项）→ 先复现（on-fail 重放，原 FAIL 不改写）→ 再波形
（waves/signals/value/extract/windows/diff/fsm）→ 证据 fp + R 号写回事项。二态
结论不冒充四态。交付前确认 `run sim` 回归、`dbg doctor` 与所选波形证据齐全。

## 调试事项与收尾

`dbg extract` **取代**往 TB 里插探针作为默认做法；只有拿不到波形时才把 TB 探针
当**后备**。调试事项用 `item <sys> open`（可带 `--side tb|rtl|spec`）、
`item <sys> set`（挂证据）、`item <sys> end` 收尾；L0/L1 由智能体按证据自行决定，
L2/L3 是决策。事项与停点总表的关系：在途调试事项挡停点送审，闭项后按停点总表
重新 tick；`blocked_by_items` 挡住相关送审。其余流转见 `rules/methodology.md`。
