# 作者：vick 邮箱：ykun@yk9811.com

"""一键环境配置（setup）：python3 script/framework.py setup。

默认从 fresh clone 一条命令到位：平台检查 → Python 版本 → Python 依赖
（PyYAML、pywellen>=0.25、本仓库 eda-mcp[wave]；缺失则 pip install -r requirements.txt）
→ Verilator（缺失时自动尝试 brew / apt-get / dnf 安装；装不上给一行可复制命令）
→ framework.doctor.run_doctor() 自检（含 FST/VCD 冒烟），通过才成功并打印下一步。

- 平台：macOS 已实测；Linux 已实测（Ubuntu 24.04）；Windows 原生不支持，请用 WSL2。
- 不依赖子系统、不写 state.json/events。
- --check 只检查不安装：缺什么逐项列出并返回非零。
- --skip-verilator 跳过 Verilator 自动安装尝试（--install-verilator 保留为显式开关）。
- PEP 668 externally-managed 环境：pip 被拒时自动创建仓库内 .venv 并装依赖，
  改用 .venv/bin/python 继续 setup（Verilator 检查 + doctor 自检）。
"""

import importlib
import importlib.metadata
import os
import re
import shutil
import subprocess
import sys

MIN_PYTHON = (3, 9)
PYWELLEN_MIN = (0, 25)
MIN_VERILATOR = (5, 48)
REQUIREMENTS = "requirements.txt"

# (发行元数据名, import 名, 展示名, 最低版本或 None)
DEPENDENCIES = (
    ("PyYAML", "yaml", "PyYAML", None),
    ("pywellen", "pywellen", "pywellen", PYWELLEN_MIN),
    ("eda-mcp", "eda_mcp", "eda_mcp（本仓库 eda-mcp[wave]）", None),
)


def _version_tuple(text):
    parts = []
    for item in str(text or "").strip().split("."):
        digits = "".join(ch for ch in item if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts) or (0,)


def platform_info(name=None):
    """平台口径（按 sys.platform）：macOS 与 Linux 已实测；Windows 需 WSL2。"""
    name = sys.platform if name is None else name
    if name == "darwin":
        return {"platform": name, "name": "macOS", "ok": True,
                "detail": "已实测（Python 3.14.5 / pywellen 0.25.7 / Verilator 5.048）"}
    if name.startswith("linux"):
        return {"platform": name, "name": "Linux", "ok": True,
                "detail": "已实测（Ubuntu 24.04；公开依赖齐全；pywellen 有 manylinux wheel）"}
    if name in ("win32", "cygwin", "msys"):
        return {"platform": name, "name": "Windows", "ok": False,
                "detail": "Windows 原生不支持（框架依赖 fcntl 与 bash -s，pywellen 无 Windows "
                          "wheel）；请用 WSL2（Linux 环境），不要在此 pip 安装 pywellen"}
    return {"platform": name, "name": name or "未知平台", "ok": False,
            "detail": "未验证的平台：只支持 macOS / Linux；Windows 需 WSL2"}


def check_python(version_info=None):
    info = sys.version_info if version_info is None else version_info
    try:
        return (int(info[0]), int(info[1])) >= MIN_PYTHON
    except (TypeError, ValueError, IndexError):
        return False


def python_version():
    """当前解释器版本 (major, minor)；单独封装便于单测（uv venv --python 3.12 条件）。"""
    return (int(sys.version_info[0]), int(sys.version_info[1]))


def parse_verilator_version(text):
    """从 'Verilator 5.048 2026-04-26 ...' 解析 (5, 48)；解析不到返回 None。"""
    matched = re.search(r"Verilator\s+(\d+)\.(\d+)", text or "")
    if not matched:
        matched = re.search(r"\b(\d+)\.(\d+)(?:\.\d+)?\b", text or "")
    if not matched:
        return None
    return (int(matched.group(1)), int(matched.group(2)))


def _verilator_label(version):
    if not version:
        return ""
    return "%d.%03d" % (version[0], version[1])


def verilator_probe(path=None):
    """Verilator 路径 + 版本门槛（>=5.048；实测 5.020 通不过 counter 检查）。

    返回 {ok, path, version, text, detail}；无版本/无法解析按不合格处理。
    """
    path = path if path is not None else which("verilator")
    if not path:
        return {"ok": False, "path": "", "version": None, "text": "",
                "detail": "不在 PATH 上"}
    try:
        proc = subprocess.run([path, "--version"], capture_output=True, text=True)
        text = ((proc.stdout or "") + (proc.stderr or "")).strip()
    except OSError as exc:
        return {"ok": False, "path": path, "version": None, "text": "",
                "detail": "%s：无法执行 verilator --version：%s" % (path, exc)}
    first = text.splitlines()[0] if text else ""
    version = parse_verilator_version(text)
    if version is None:
        return {"ok": False, "path": path, "version": None, "text": first,
                "detail": "%s：无法解析 Verilator 版本（需要 >=5.048，实测 5.020 不能通过 "
                          "counter 检查，请装 5.048+）" % path}
    if version < MIN_VERILATOR:
        return {"ok": False, "path": path, "version": version, "text": first,
                "detail": "%s：Verilator %s 版本过老——实测 5.020 不能通过 counter 检查，"
                          "请装 5.048+（本仓库以 5.048 验证，conda-forge 5.054 亦可）"
                          % (path, _verilator_label(version))}
    return {"ok": True, "path": path, "version": version, "text": first,
            "detail": "%s（%s，>=5.048）" % (path, _verilator_label(version))}


def _installed_version(dist, module):
    """先看发行元数据（importlib.metadata），没有再看 import；缺则返回空串。"""
    try:
        return str(importlib.metadata.version(dist))
    except Exception:
        pass
    try:
        mod = importlib.import_module(module)
    except Exception:
        return ""
    return str(getattr(mod, "__version__", "") or "")


def probe_dependency(dist, module, minimum=None):
    version = _installed_version(dist, module)
    detail = ""
    ok = bool(version)
    if version and minimum is not None and _version_tuple(version) < tuple(minimum):
        ok = False
        detail = "版本过旧：需要 >=%s，当前 %s" % (
            ".".join(map(str, minimum)), version)
    return {"dist": dist, "module": module, "version": version, "ok": ok,
            "minimum": minimum, "detail": detail}


def check_dependencies():
    rows = []
    for dist, module, display, minimum in DEPENDENCIES:
        row = probe_dependency(dist, module, minimum)
        row["name"] = display
        rows.append(row)
    return rows


def which(command):
    return shutil.which(command)


def install_python_deps(root):
    """缺依赖时执行 pip install -r requirements.txt；返回 (ok, 输出合并串)。"""
    command = [sys.executable, "-m", "pip", "install", "-r", REQUIREMENTS]
    try:
        proc = subprocess.run(command, cwd=root, capture_output=True, text=True)
    except OSError as exc:
        return False, "无法执行 pip：%s" % exc
    output = (proc.stdout or "") + (proc.stderr or "")
    return proc.returncode == 0, output


def _is_pep668(output):
    text = (output or "").lower()
    return ("externally-managed-environment" in text
            or "externally managed" in text
            or "pep 668" in text or "pep668" in text)


def _pip_missing(output):
    """系统 Python 没有 pip 模块（no pip / no ensurepip）——直接走 uv 兜底。"""
    text = (output or "").lower()
    return ("no module named pip" in text
            or "no module named 'pip'" in text
            or "ensurepip is not available" in text
            or "ensurepip is not" in text
            or "no module named ensurepip" in text)


def pip_failure_hints(output):
    text = (output or "").lower()
    hints = []
    if _is_pep668(text):
        hints.append("系统 Python 受 PEP 668 保护（externally-managed-environment）："
                     "setup 会自动改用仓库内 .venv；也可手动 python3 -m venv .venv && "
                     ". .venv/bin/activate && python -m pip install -r requirements.txt"
                     "（或 uv venv / uv pip install；确需系统级安装可加 --break-system-packages）。")
    hints.append("离线或受限环境：python3 -m pip install --target work/deps -r requirements.txt，"
                 "之后按 toolchain/SETUP.md 设置 PYTHONPATH=work/deps。")
    hints.append("也可用 uv：uv venv && uv pip install -r requirements.txt。")
    return "\n".join("提示：" + item for item in hints)


def verilator_guidance(system=None):
    system = sys.platform if system is None else system
    if system == "darwin":
        head = ("  - macOS（已实测）：brew install verilator（Homebrew 版本较新；本仓库以 5.048 验证，5.054 亦可）\n"
                "    未找到 brew：先装 Homebrew（https://brew.sh），或用 conda-forge / 源码编译 5.048+")
    elif system.startswith("linux"):
        head = ("  - Ubuntu 24.04 注意：apt 自带 verilator 是 5.020，实测不能通过 counter 检查（sim 大量 FAIL），"
                "不要只靠 sudo apt-get install verilator 就当完事\n"
                "    可行路径：conda-forge（micromamba/conda 安装 verilator 5.054；需 lz4/zlib 等头文件）"
                "或源码编译 5.048+（https://verilator.org/guide/latest/install.html）\n"
                "  - Ubuntu/Debian 的 apt 仅在版本 >=5.048 时可用；Fedora/RHEL 用 dnf 前先 verilator --version 确认")
    elif system in ("win32", "cygwin", "msys"):
        head = "  - Windows 原生不支持：请用 WSL2（Ubuntu 内按 Linux 路径装 Verilator >=5.048）"
    else:
        head = "  - 其他平台：见 https://verilator.org/guide/latest/install.html"
    return ("未找到可用的 Verilator（要求 >=5.048；实测 5.020 不能通过 counter 检查，5.048/5.054 验证过；"
            "需在 PATH 上）。安装指引：\n"
            + head + "\n"
            "  - macOS：brew install verilator\n"
            "  - Ubuntu/Debian：sudo apt-get install verilator（Ubuntu 24.04 为 5.020 太老，需 5.048+）\n"
            "  - Fedora/RHEL：sudo dnf install verilator（先确认版本 >=5.048）\n"
            "  - Windows：请用 WSL2（原生不支持）\n"
            "安装后重跑：python3 script/framework.py setup（或 setup --check）")


def _run_install(command, manual):
    try:
        proc = subprocess.run(command, capture_output=True, text=True)
    except OSError as exc:
        return {"ok": False, "detail": "无法执行 %s：%s" % (command[0], exc),
                "manual": manual}
    output = ((proc.stdout or "") + (proc.stderr or "")).strip()
    if proc.returncode != 0:
        tail = " | ".join(output.splitlines()[-3:]) if output else ""
        return {"ok": False,
                "detail": "%s 失败（rc=%s）%s" % (" ".join(command), proc.returncode,
                                                 ("：" + tail) if tail else ""),
                "manual": manual}
    return {"ok": True, "detail": "已执行 " + " ".join(command), "manual": manual}


def _install_verilator():
    """默认尝试自动装 Verilator：macOS brew；Linux apt-get/dnf（需要 sudo 时先 sudo -n 探测）。

    Windows 不尝试。失败不抛异常，返回 {ok, detail, manual}；manual 是给用户的一行可复制命令。
    """
    system = sys.platform
    if system == "darwin":
        manual = "brew install verilator"
        if not which("brew"):
            return {"ok": False, "detail": "未找到 brew，无法自动安装", "manual": manual}
        return _run_install(["brew", "install", "verilator"], manual)
    if system.startswith("linux"):
        package_manager = "apt-get" if which("apt-get") else (
            "dnf" if which("dnf") else "")
        if not package_manager:
            return {"ok": False, "detail": "未找到 apt-get / dnf，无法自动安装",
                    "manual": "sudo apt-get install -y verilator  # 或 sudo dnf install -y verilator"}
        base = [package_manager, "install", "-y", "verilator"]
        manual = "sudo " + " ".join(base)
        if hasattr(os, "geteuid") and os.geteuid() != 0:
            if not which("sudo"):
                return {"ok": False, "detail": "需要 sudo 但未找到 sudo", "manual": manual}
            try:
                probe = subprocess.run(["sudo", "-n", "true"], capture_output=True, text=True)
            except OSError as exc:
                return {"ok": False, "detail": "sudo -n 探测失败：%s" % exc,
                        "manual": manual}
            if probe.returncode != 0:
                return {"ok": False,
                        "detail": "需要 sudo 且无法无交互获得权限（sudo -n 探测失败）；"
                                  "请手动执行下面这条命令",
                        "manual": manual}
            return _run_install(["sudo", "-n"] + base, manual)
        return _run_install(base, manual)
    if system in ("win32", "cygwin", "msys"):
        return {"ok": False, "detail": "Windows 原生不支持 Verilator 自动安装；请用 WSL2",
                "manual": "（WSL2 内）sudo apt-get install -y verilator"}
    return {"ok": False, "detail": "自动安装只支持 macOS(brew) / Linux(apt-get|dnf)",
            "manual": "见 https://verilator.org/guide/latest/install.html"}


def find_uv():
    """找 uv：PATH 优先，其次常见安装位置（~/.local/bin、~/.cargo/bin、~/.local/share/uv）。"""
    found = which("uv")
    if found:
        return found
    home = os.path.expanduser("~")
    for candidate in (
            os.path.join(home, ".local", "bin", "uv"),
            os.path.join(home, ".cargo", "bin", "uv"),
            os.path.join(home, ".local", "share", "uv", "bin", "uv"),
            os.path.join(home, ".local", "share", "uv", "uv"),
    ):
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return ""


def install_uv():
    """找不到 uv 时尝试官方安装脚本：curl -LsSf https://astral.sh/uv/install.sh | sh。"""
    command = ["sh", "-c", "curl -LsSf https://astral.sh/uv/install.sh | sh"]
    try:
        proc = subprocess.run(command, capture_output=True, text=True)
    except OSError as exc:
        return False, "无法执行 uv 安装脚本：%s" % exc
    output = ((proc.stdout or "") + (proc.stderr or "")).strip()
    if proc.returncode != 0:
        tail = " | ".join(output.splitlines()[-3:]) if output else ""
        return False, "uv 官方安装脚本失败（rc=%s）%s" % (proc.returncode,
                                                      ("：" + tail) if tail else "")
    return True, "已执行 uv 官方安装脚本"


def _uv_fallback(root, write, skip_verilator=False):
    """pip 失败 / pip 模块缺失时的 uv 兜底。

    找到 uv（或用官方脚本装）→ uv venv [--python 3.12] .venv →
    uv pip install --python .venv/bin/python -r requirements.txt → 用 .venv python 重入 setup。
    返回退出码；兜底失败返回 None（调用方打印诊断与手动兜底）。
    """
    uv = find_uv()
    if not uv:
        write("未找到 uv；尝试官方安装脚本：curl -LsSf https://astral.sh/uv/install.sh | sh")
        ok, detail = install_uv()
        write(detail)
        if not ok:
            write("请手动安装 uv（curl -LsSf https://astral.sh/uv/install.sh | sh），"
                  "或按提示用 python3 -m venv / --target work/deps 兜底。")
            return None
        uv = find_uv()
        if not uv:
            write("uv 安装脚本已执行，但仍找不到 uv（可能在 ~/.local/bin，需重开终端或确认 PATH）；请重试。")
            return None
        write("已找到 uv：%s" % uv)
    venv_dir, venv_python = _venv_paths(root)
    if os.path.isfile(venv_python):
        write("复用已有仓库内 .venv：%s" % venv_python)
    else:
        cmd = [uv, "venv"]
        if python_version() < (3, 10):
            # pywellen 0.25.7 无 cp39 macOS wheel；Python<3.10 时让 uv 装 3.12。
            cmd += ["--python", "3.12"]
        cmd += [venv_dir]
        write("用 uv 创建仓库内 .venv：%s" % " ".join(cmd))
        try:
            proc = subprocess.run(cmd, cwd=root, capture_output=True, text=True)
        except OSError as exc:
            write("无法执行 uv：%s" % exc)
            return None
        _pip_tail(write, (proc.stdout or "") + (proc.stderr or ""))
        if proc.returncode != 0:
            write("uv venv 失败（rc=%s）。" % proc.returncode)
            return None
        if not os.path.isfile(venv_python):
            write("uv venv 完成但找不到 %s；请检查 uv 输出。" % venv_python)
            return None
    cmd = [uv, "pip", "install", "--python", venv_python, "-r", REQUIREMENTS]
    write("用 uv 安装 Python 依赖：%s" % " ".join(cmd))
    try:
        proc = subprocess.run(cmd, cwd=root, capture_output=True, text=True)
    except OSError as exc:
        write("无法执行 uv pip install：%s" % exc)
        return None
    _pip_tail(write, (proc.stdout or "") + (proc.stderr or ""))
    if proc.returncode != 0:
        write("uv pip install 失败（rc=%s）。" % proc.returncode)
        return None
    write("uv 已把 Python 依赖安装到仓库内 .venv；后续请用：%s script/framework.py <命令>"
          % venv_python)
    write("改用 .venv 的 python 继续 setup（Verilator 检查与 doctor 自检）……")
    code, text = reexec_in_venv(root, skip_verilator=skip_verilator)
    if text:
        write(text.rstrip())
    return code


def _venv_paths(root):
    directory = os.path.join(root, ".venv")
    return directory, os.path.join(directory, "bin", "python")


def ensure_venv(root):
    """创建（或复用）仓库内 .venv；返回 (ok, detail)。"""
    directory, python = _venv_paths(root)
    if os.path.isfile(python):
        return True, "复用已有 .venv"
    try:
        proc = subprocess.run([sys.executable, "-m", "venv", directory],
                              cwd=root, capture_output=True, text=True)
    except OSError as exc:
        return False, "无法创建 .venv：%s" % exc
    if proc.returncode != 0:
        out = ((proc.stdout or "") + (proc.stderr or "")).strip()
        return False, "python -m venv .venv 失败（rc=%s）：%s" % (
            proc.returncode, out[-400:])
    return os.path.isfile(python), "已创建仓库内 .venv"


def install_into_venv(root):
    _, python = _venv_paths(root)
    try:
        proc = subprocess.run([python, "-m", "pip", "install", "-r", REQUIREMENTS],
                              cwd=root, capture_output=True, text=True)
    except OSError as exc:
        return False, "无法执行 .venv 里的 pip：%s" % exc
    return proc.returncode == 0, ((proc.stdout or "") + (proc.stderr or ""))


def reexec_in_venv(root, skip_verilator=False):
    """用 .venv 的 python 重新执行 setup（依赖已装进 venv；Verilator/doctor 也用它）。"""
    _, python = _venv_paths(root)
    argv = [python, os.path.join(root, "script", "framework.py"), "setup"]
    if skip_verilator:
        argv.append("--skip-verilator")
    env = os.environ.copy()
    env["ADF_ROOT"] = root
    try:
        proc = subprocess.run(argv, cwd=root, capture_output=True, text=True, env=env)
    except OSError as exc:
        return 1, "无法用 .venv 的 python 继续 setup：%s" % exc
    return proc.returncode, ((proc.stdout or "") + (proc.stderr or ""))


def _pip_tail(write, output):
    tail = [line for line in (output or "").splitlines() if line.strip()][-8:]
    if tail:
        write(chr(10).join("  " + line for line in tail))


def run_setup(root=None, check=False, install_verilator=None, skip_verilator=False,
              out=None):
    """执行 setup 流程并返回退出码。

    默认：缺依赖就 pip install；PEP 668 被拒时自动用仓库内 .venv 兜底；Verilator 缺失默认
    尝试自动安装（--skip-verilator 跳过）；最后 doctor 自检通过（且无未解决项）才返回 0。
    --check：只检查不安装，缺失项逐项列出并返回非零。
    """
    write = out if out is not None else print
    if root is None:
        from framework.paths import project_root
        root = project_root()
    write("一键环境配置（setup）")
    problems = []

    plat = platform_info()
    write("[%s] 平台 %s：%s" % ("通过" if plat["ok"] else "失败",
                                plat["name"], plat["detail"]))
    if not plat["ok"]:
        problems.append("平台不支持：%s（%s）" % (plat["name"], plat["detail"]))

    py_ok = check_python()
    write("[%s] Python %s（要求 >=%s）" % (
        "通过" if py_ok else "失败", sys.version.split()[0],
        ".".join(map(str, MIN_PYTHON))))
    if not py_ok:
        write("  Python 版本过低：需要 >=%s，当前 %s；请升级 Python 后重跑 setup。"
              % (".".join(map(str, MIN_PYTHON)), sys.version.split()[0]))
        problems.append("Python 版本过低（需要 >=%s）" % ".".join(map(str, MIN_PYTHON)))

    deps = check_dependencies()
    for row in deps:
        if row["ok"]:
            write("[通过] %s %s" % (row["name"], row["version"]))
        else:
            write("[缺失] %s：%s" % (row["name"], row["detail"] or "未安装"))
    missing = [row for row in deps if not row["ok"]]
    if missing:
        if not plat["ok"]:
            # Windows 原生不尝试 pip（pywellen 无 Windows wheel，框架依赖 fcntl/bash）。
            write("跳过 pip 安装：%s 不受支持；请改用 WSL2 后重跑 setup。" % plat["name"])
            for row in missing:
                write("  缺失 %s —— 在 WSL2 中安装：python3 -m pip install -r %s"
                      % (row["name"], REQUIREMENTS))
            problems.append("Python 依赖缺失（%s 不安装）：%s"
                            % (plat["name"], "、".join(row["dist"] for row in missing)))
        elif check:
            for row in missing:
                write("  缺失 %s —— 安装：cd %s && python3 -m pip install -r %s"
                      % (row["name"], root, REQUIREMENTS))
            problems.append("Python 依赖缺失：%s"
                            % "、".join(row["dist"] for row in missing))
        elif not py_ok:
            problems.append("Python 版本过低，跳过 pip 安装")
        else:
            if sys.platform == "darwin" and python_version() < (3, 10):
                write("macOS + Python <3.10 没有 pywellen 的 macOS 轮子（pip 会转 sdist 并拉 Rust，"
                      "很慢）；直接走 uv 兜底……")
                fallback = _uv_fallback(root, write, skip_verilator=skip_verilator)
                if fallback is not None:
                    return fallback
                write("uv 兜底未成功；继续尝试 pip install -r %s ……" % REQUIREMENTS)
            write("检测到缺失 Python 依赖，执行：%s -m pip install -r %s（cwd=%s）"
                  % (sys.executable, REQUIREMENTS, root))
            ok, output = install_python_deps(root)
            _pip_tail(write, output)
            if not ok and _is_pep668(output):
                write("pip 被 PEP 668（externally-managed-environment）拒绝："
                      "自动改用仓库内 .venv 兜底……")
                made, detail = ensure_venv(root)
                write(detail)
                if made:
                    okv, outv = install_into_venv(root)
                    _pip_tail(write, outv)
                    if okv:
                        _, python = _venv_paths(root)
                        write("已把 Python 依赖安装到仓库内 .venv；后续请用："
                              "%s script/framework.py <命令>（例如 %s script/framework.py dbg doctor）"
                              % (python, python))
                        write("改用 .venv 的 python 继续 setup（Verilator 检查与 doctor 自检）……")
                        code, text = reexec_in_venv(root, skip_verilator=skip_verilator)
                        if text:
                            write(text.rstrip())
                        return code
                    write("在 .venv 内 pip 安装仍失败；尝试 uv 兜底……")
                fallback = _uv_fallback(root, write, skip_verilator=skip_verilator)
                if fallback is not None:
                    return fallback
                write("uv 兜底也未成功。")
                write(pip_failure_hints(output))
                write("手动兜底：python3 -m venv .venv && . .venv/bin/activate && "
                      "python -m pip install -r requirements.txt")
                problems.append("pip install 被 PEP 668 拒绝，且 .venv / uv 兜底均失败")
            elif not ok:
                if _pip_missing(output):
                    write("当前 Python 没有可用的 pip 模块（No module named pip）；尝试 uv 兜底……")
                else:
                    write("pip 安装失败（例如 sdist 构建失败）；尝试 uv 兜底……")
                fallback = _uv_fallback(root, write, skip_verilator=skip_verilator)
                if fallback is not None:
                    return fallback
                write("uv 兜底也未成功。")
                write(pip_failure_hints(output))
                write("手动兜底：python3 -m venv .venv && . .venv/bin/activate && "
                      "python -m pip install -r requirements.txt")
                problems.append("pip install 失败，且 uv 兜底失败")
            else:
                write("pip 安装完成，重新检查 Python 依赖：")
                deps = check_dependencies()
                for row in deps:
                    write("[%s] %s %s" % ("通过" if row["ok"] else "缺失",
                                          row["name"], row["version"]))
                still = [row for row in deps if not row["ok"]]
                if still:
                    write("安装后仍缺：%s" % "、".join(row["dist"] for row in still))
                    write(pip_failure_hints(output))
                    problems.append("pip 安装后仍有缺失依赖")
    else:
        write("Python 依赖已满足（跳过 pip 安装）")

    probe = verilator_probe()
    if probe["ok"]:
        write("[通过] Verilator：%s" % probe["detail"])
    else:
        if probe["path"]:
            write("[失败] Verilator：%s" % probe["detail"])
        else:
            write("[缺失] Verilator：不在 PATH")
        write(verilator_guidance())
        attempt = ((not check) and (not skip_verilator) and plat["ok"]
                   and install_verilator is not False)
        if attempt and not probe["path"]:
            write("尝试自动安装 Verilator（macOS brew / Linux apt-get|dnf）……")
            res = _install_verilator()
            if res.get("ok"):
                write("自动安装完成：%s" % res.get("detail", ""))
                probe = verilator_probe()
                if probe["ok"]:
                    write("[通过] Verilator：%s" % probe["detail"])
                elif probe["path"]:
                    write("[失败] 自动安装的 Verilator 版本太老：%s" % probe["detail"])
                    write(verilator_guidance())
                else:
                    write("安装命令已完成，但 PATH 中仍找不到 verilator；"
                          "请重开终端或确认 PATH 后重跑 setup。")
            else:
                write("自动安装未成功：%s" % res.get("detail", ""))
                manual = res.get("manual") or ""
                if manual:
                    write("请手动执行这一条命令：%s" % manual)
                write(verilator_guidance())
                probe = verilator_probe()
        elif probe["path"]:
            write("Verilator 版本太老（需要 >=5.048）：请升级后重跑 setup；"
                  "Ubuntu 24.04 的 apt 5.020 不可用，见上方可行路径。")
        else:
            if check:
                write("（--check 只检查，不自动安装 Verilator）")
            if skip_verilator and not check:
                write("已按 --skip-verilator 跳过 Verilator 自动安装。")
        if not probe["ok"]:
            problems.append("Verilator 不在 PATH 或版本 <5.048")

    if not plat["ok"]:
        write("---- 跳过 doctor 自检：%s 原生不支持；请用 WSL2（Linux 环境） ----"
              % plat["name"])
        return 1

    write("---- 自检（framework.doctor.run_doctor）----")
    from framework.doctor import run_doctor
    code, text = run_doctor()
    write(text)
    if code == 0 and not problems:
        # 必须用当前解释器的路径：在 .venv 重入时 sys.executable 就是 .venv/bin/python，
        # 不能再写 python3（系统 python 可能没有 pywellen/eda_mcp）。
        py = sys.executable
        write("")
        write("setup 完成，可以继续：")
        write("  1) %s script/framework.py dbg doctor" % py)
        write("  2) %s script/framework.py run sim --scenario pubip --module pubip_counter --dry-run" % py)
        write("  3) %s script/framework.py init demo" % py)
        write("  （若使用仓库内 .venv：可先 source .venv/bin/activate，"
              "再用 python script/framework.py ...）")
        return 0
    if code != 0:
        write("自检未通过（doctor 退出码 %s）：按上面失败项修复后重跑 "
              "python3 script/framework.py setup；依赖与平台说明见 toolchain/SETUP.md。"
              % code)
        return code
    write("setup 未完成：仍有未解决项（见上）；修复后重跑 python3 script/framework.py setup。")
    return 1
