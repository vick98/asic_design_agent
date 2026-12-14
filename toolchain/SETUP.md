<!-- 作者：vick 邮箱：ykun@yk9811.com -->

# 开源剖面环境配置（给 AI agent 读）

本仓库默认入口是 **`oss_verilator`**（本地 Verilator + FST/VCD 观察面）。
只安装公开依赖即可完成仿真与调试；不需要 SSH、Verdi、FSDB、MCP 或 Xvfb。

## 第 1 步：安装依赖

```bash
python3 -m pip install ./toolchain/eda-mcp[wave]   # eda_mcp + pywellen
verilator --version                                 # 需在 PATH 上
```

离线环境可用 `--target work/deps` 安装并把 `work/deps` 加到 `PYTHONPATH`；
这只是开发/离线手段，正式环境仍按上一行安装。

## 第 2 步：确认默认剖面

```bash
cat toolchain/active                 # 应为 oss_verilator
python3 script/framework.py dbg doctor
python3 script/framework.py run sim --scenario pubip --module pubip_counter --dry-run
```

`dbg doctor` 逐项检查 Python/PyYAML/剖面驱动/pywellen/Verilator/WaveDrom 与 FST/VCD
冒烟；GUI 缺失只 warn。商业工具（VCS/DC/PT/nLint/Verdi）不再是默认能力，
本仓库不提供对应示例剖面。

## 第 3 步：需要另一套本地工具时新建剖面

复制 `toolchain/profiles/oss_verilator/` 为新 id（只用机器别名，不写真实主机/IP），
改 `profile.yaml` 与 `drivers/sim.py`，再写 `toolchain/active`。新剖面必须是
`transport: local` 才能被 `dbg` 使用；远端 SSH 调试面已删除。

## 第 4 步：自检与端到端

```bash
python3 script/framework.py dbg doctor
python3 toolchain/profiles/oss_verilator/verify_p1.py
python3 toolchain/profiles/oss_verilator/verify_p4_accept.py
```

## 敏感信息纪律

剖面里的路径属于环境值，只写 `toolchain/profiles/<id>/`，不写进 `rules/`、
规格、RTL 注释或事件记录；是否把剖面目录入库由人决定。

## 常见问题

| 现象 | 处理 |
|---|---|
| `dbg doctor` 报 pywellen 失败 | 按第 1 步安装；离线用 work/deps + PYTHONPATH |
| 波形查不到 | 确认该次运行 `--wave all` 且运行记录有 wave_manifest；`dbg <sys> waves` 看 fresh |
| 默认剖面不存在 | `toolchain/active` 必须指向 `toolchain/profiles/` 下存在的 id |
