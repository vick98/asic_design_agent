# 作者：vick 邮箱：ykun@yk9811.com

"""环境自检（P4：只检查公开开源依赖与本地剖面，无 SSH/MCP/商业工具）。"""

import importlib.util
import os
import sys

from framework.paths import project_root
from framework.profile_run import active_name


def run_doctor(ssh=False):
    del ssh  # 兼容旧 CLI 参数；P4 起不再检查远端
    root = project_root()
    lines = []
    ok = True
    py_ok = sys.version_info >= (3, 9)
    lines.append("%s Python %s" % ("通过" if py_ok else "失败", sys.version.split()[0]))
    ok = ok and py_ok
    try:
        import yaml
        lines.append("通过 PyYAML %s" % getattr(yaml, "__version__", ""))
    except ImportError as exc:
        del exc
        lines.append("失败 未安装 PyYAML")
        ok = False
    name = ""
    try:
        name = active_name()
    except OSError as exc:
        lines.append("失败 读不到 toolchain/active：%s" % exc)
        ok = False
    profile = os.path.join(root, "toolchain", "profiles", name) if name else ""
    yaml_path = os.path.join(profile, "profile.yaml") if profile else ""
    drivers = os.path.join(profile, "drivers") if profile else ""
    struct_ok = bool(name) and os.path.isfile(yaml_path) and os.path.isdir(drivers)
    lines.append("%s 剖面 %s" % ("通过" if struct_ok else "失败", name or "（无）"))
    ok = ok and struct_ok
    for filename in ("sim.py", "eda.py"):
        path = os.path.join(drivers, filename) if drivers else ""
        if not path or not os.path.isfile(path):
            if filename == "eda.py" and struct_ok and False:
                continue
            lines.append("跳过 %s（本剖面无该文件）" % filename)
            continue
        spec = importlib.util.spec_from_file_location("doctor_" + filename[:-3], path)
        mod = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(mod)
        except Exception as exc:
            del exc
            lines.append("失败 导入 %s" % filename)
            ok = False
            continue
        lines.append("通过 导入 %s" % filename)
    try:
        from framework import waves
        items = waves.doctor_items(root)
    except Exception as exc:
        del exc
        items = [{"item": "开源波形依赖", "level": "fail",
                  "detail": "导入 eda_mcp/pywellen 失败（按 README 安装）"}]
    for item in items:
        level = item.get("status", "warn")
        lines.append("%s %s：%s" % ({"ok": "通过", "warn": "警告", "fail": "失败"}.get(level, "信息"),
                                   item.get("name", "?"), item.get("detail", "")))
        if level == "fail":
            ok = False
    lines.append("结论：%s" % ("通过" if ok else "失败"))
    return 0 if ok else 1, "\n".join(lines)
