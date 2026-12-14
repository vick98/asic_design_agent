#!/usr/bin/env bash
# 作者：vick 邮箱：ykun@yk9811.com
# 开源观察面安装：只装 Python 包与 pywellen；不编译本地库、不需要图形环境。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
PY="${PYTHON:-python3}"

"$PY" -m pip install "${ROOT}/toolchain/eda-mcp[wave]"

if ! command -v verilator >/dev/null 2>&1; then
  echo "警告：PATH 上没有 verilator；仿真与 FST 生成需要它" >&2
fi

echo "安装完成。自检：python3 script/framework.py dbg doctor"
