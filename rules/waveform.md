# 作者：vick 邮箱：ykun@yk9811.com

# 波形渲染与采样口径（最终）

波形读取只用 FST/VCD（pywellen，`eda_mcp.wave_source`）。本文件规定：
渲染输出、采样口径、宽度与二态限制。

## 生成与落点

```text
python3 script/framework.py run sim --scenario pubip --module <m> --wave all --wave-format fst
python3 script/framework.py dbg <sys> waves --run R001
python3 script/framework.py dbg <sys> wave --case N -s <信号>... -t 500ns -c 16
python3 script/framework.py dbg <sys> wave --case N -s <信号>... --start 0 --end 1000
```

- 波形档位只有 `off|all|on-fail`；格式只有 `--wave-format fst|vcd`。旧 `--wave fsdb/vcd`
  兼容分支已删。
- `wave` 输出 WaveDrom JSON 到 `<sys>/work/dbg/`（文件名含 `case<N>_<标签>` 与唯一查询号）；`--summary flip`
  额外写 `..._flips.json`（只列窗口内翻转，首值不算翻转）。每次查询路径唯一，前次证据不被覆盖；结果返回文件路径与该次 `fp`。
- 宽总线：`data` 是**缩短标签**（低 32 bit/十六进制），`data_full` 保存完整编码值；
  标签缩短不改变导出数据。

## 采样口径（与 `eda_mcp.sampling` 同一实现）

- 时钟沿：只认 0→1/1→0；初始化、x/z、同刻净零不算沿；窗口 `[start,end)`。
- 节点采样：`pre` 严格早于沿，`post` 不晚于沿（同刻多事件取最后一个）。
  `extract` 默认 `sample=post`。
- valid 门控：`valid_sample=pre`（默认）或 `post`；valid=0 跳过，x/z/无历史值
  单独计数，绝不补 0。
- `windows`：条件为真的区间；不可决（x/z）单列时长；`--limit` 截断显式声明。
- `diff`：时间先按 timescale 归一到公共最小单位，不能无损失归一则报错；时钟模式
  先核对沿序列；缺失信号/位宽不符/无公共窗口报不可比较。

## 二态限制

Verilator 默认二态；x/z 只来自手写四态 fixture。不要把二态 PASS 当四态或
门级签核结论；需要四态结论时另找四态仿真器，不在本工具集承诺范围。

## 性能边界

pywellen 适配层首次读取时全量扫描并缓存值变（同一句柄只能有效流式消费一次），
所以「按信号子集」只省后续 Python 内存，不省首次加载。大文件性能基线见交接
记录 P4b（不宣称按窗口流式读取）。
