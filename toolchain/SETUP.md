<!-- 作者：vick 邮箱：ykun@yk9811.com -->

# 开源剖面环境配置（给 AI agent 读）

本仓库默认入口是 **`oss_verilator`**（本地 Verilator + FST/VCD 观察面）。
只安装公开依赖即可完成仿真与调试；不需要 SSH、Verdi、FSDB、MCP 或 Xvfb。

## 第 1 步：安装依赖（一键 setup）

支持平台：**macOS（已实测）**、**Linux（已实测：Ubuntu 24.04，Verilator 用 conda-forge 5.054）**；**Windows 原生不支持**（框架用 fcntl 与 bash -s，pywellen 无 Windows wheel）——请用 WSL2（Ubuntu 环境）或自行适配。

```bash
python3 script/framework.py setup                    # 一键：平台/Python 检查 → 缺依赖 pip install -r requirements.txt → Verilator 缺失自动尝试 brew/apt-get/dnf 并检查版本 >=5.048 → doctor 自检（通过才成功，并打印下一步）
python3 script/framework.py setup --check            # 只检查不安装：逐项列出缺失/版本是否合格并返回非零（含平台项）
python3 script/framework.py setup --skip-verilator   # 跳过 Verilator 自动安装（只打印指引）
```

手动等价（需要自定义环境时）：

```bash
python3 -m pip install -r requirements.txt          # PyYAML + pywellen（>=0.25）+ 本仓库 eda-mcp[wave]
verilator --version                                  # 需在 PATH 上且版本 >=5.048（本仓库以 5.048 验证，5.054 亦可）
```

- **Verilator 版本门槛 >=5.048**：实测 5.020（Ubuntu 24.04 的 apt 自带版本）不能通过 counter 检查（sim 大量 FAIL）。macOS 用 `brew install verilator`（版本较新；无 brew 先装 Homebrew，或用 conda-forge/源码）；Ubuntu 24.04 不要只靠 `sudo apt-get install verilator` → 用 conda-forge（micromamba/conda 装 5.054，需 lz4/zlib 等头文件）或源码编译 5.048+（https://verilator.org/guide/latest/install.html）。`doctor` 的 verilator 项与 `setup`/`--check` 都会解析 `verilator --version` 并判版本。
- **`setup` 成功后会打印下一步**（`dbg doctor` / `run sim ... --dry-run` / `init demo`），且用**当前解释器路径**（在 `.venv` 重入时是 `.venv/bin/python`）；同时提示 `source .venv/bin/activate`。`doctor` 非 0 或仍有未解决项则 setup 退出码非 0。
- **pip 不可用 / PEP 668 / 构建失败时的兜底**：`setup` 自动在仓库内建 `.venv` 装依赖并用 `.venv/bin/python` 继续自检；仍失败或系统 Python 没有 pip 时自动走 **uv**：找 `uv`（PATH、`~/.local/bin/uv`、`~/.cargo/bin/uv`、`~/.local/share/uv/...`），找不到尝试 `curl -LsSf https://astral.sh/uv/install.sh | sh`；然后 `uv venv [--python 3.12] .venv`（当前 Python <3.10 时必须 `--python 3.12`，因 pywellen 无 cp39 macOS wheel；>=3.10 由 uv 选默认/系统 python）→ `uv pip install --python .venv/bin/python -r requirements.txt` → 用 `.venv/bin/python script/framework.py setup` 重入。之后请用 `.venv/bin/python script/framework.py ...`（或先 `source .venv/bin/activate`）。`--check` 不安装、不试 uv。
- Windows 原生：`setup` 明确报不支持并提示「请用 WSL2」，不尝试在 Windows 上 pip 安装 pywellen，也不尝试用 brew/apt 装 Verilator。
- Verilator 自动安装：macOS 用 `brew install verilator`；Linux 用 `apt-get`（缺则 `dnf`）`install -y verilator`，需要 sudo 时先 `sudo -n` 探测，无权限则给出一行可复制的手动命令并非零退出；自动安装完成后会再次检查版本，若仍 <5.048 会明确报“版本太老”并给 conda-forge/源码指引。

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
