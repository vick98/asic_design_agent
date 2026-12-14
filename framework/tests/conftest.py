# 作者：vick 邮箱：ykun@yk9811.com

"""测试引导：优先仓库内 eda_mcp 源码（被测实现），work/deps 提供 pywellen。

正式安装见 README（pip install ./toolchain/eda-mcp[wave]）；本文件只属于测试。
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for path in (os.path.join(ROOT, "work", "deps"),
             os.path.join(ROOT, "toolchain", "eda-mcp", "src")):
    if os.path.isdir(path) and path not in sys.path:
        sys.path.insert(0, path)
