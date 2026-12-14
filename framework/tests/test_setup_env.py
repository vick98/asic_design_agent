# 作者：vick 邮箱：ykun@yk9811.com

"""task-21：一键环境配置 setup 命令（framework/setup_env.py + CLI）。

全部用 mock 替掉 subprocess / which / doctor：不真实装包、不联网、不写 state。
覆盖：平台（darwin/linux/win32）、幂等跳过、缺依赖 pip 精确参数、--check 不装且非零、
Verilator 缺失默认自动尝试（brew / apt-get|dnf / sudo -n 探测）与失败指引、--skip-verilator、
doctor 退出码透传、PEP 668 → 仓库内 .venv 兜底并 re-exec、成功打印下一步、不改 state。
另含 CLI 级测试（setup --help / setup --check 输出可读）。
"""

import os
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from framework import setup_env

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ALL_OK = {"PyYAML": "6.0.4", "pywellen": "0.25.7", "eda-mcp": "0.1.0"}


def _ns(rc=0, stdout="", stderr=""):
    return SimpleNamespace(returncode=rc, stdout=stdout, stderr=stderr)


class SetupBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        with open(os.path.join(self.root, "requirements.txt"), "w", encoding="utf-8") as fh:
            fh.write("pyyaml\npywellen\n./toolchain/eda-mcp[wave]\n")

    def run_setup(self, versions=None, which=None, run=None,
                  doctor=(0, "doctor 自检通过"), platform="darwin", **kwargs):
        versions = dict(ALL_OK) if versions is None else versions
        if which is None:
            which = {"verilator": "/usr/local/bin/verilator"}
        which_fn = which if callable(which) else (lambda name: which.get(name))
        if run is None:
            def run(*args, **kw):
                raise AssertionError("unexpected subprocess.run: %r" % (args,))
        buf = []

        def out(text):
            buf.append(str(text))

        with mock.patch("sys.platform", platform), \
                mock.patch.object(setup_env, "_installed_version",
                                  side_effect=lambda dist, module: versions.get(dist, "")), \
                mock.patch.object(setup_env, "which", side_effect=which_fn), \
                mock.patch.object(setup_env.subprocess, "run", side_effect=run) as run_mock, \
                mock.patch("framework.doctor.run_doctor",
                           return_value=doctor) as doctor_mock:
            code = setup_env.run_setup(root=self.root, out=out, **kwargs)
        return code, "\n".join(buf), run_mock, doctor_mock


class SetupFlowTests(SetupBase):
    def test_all_satisfied_is_idempotent_and_skips_pip(self):
        code, out, run_mock, doctor_mock = self.run_setup()
        self.assertEqual(code, 0, out)
        run_mock.assert_not_called()
        doctor_mock.assert_called_once_with()
        self.assertIn("Python 依赖已满足（跳过 pip 安装）", out)
        self.assertIn("[通过] 平台 macOS", out)
        self.assertIn("[通过] Verilator", out)
        self.assertIn("setup 完成，可以继续：", out)
        self.assertIn("python3 script/framework.py dbg doctor", out)
        self.assertIn("run sim --scenario pubip --module pubip_counter --dry-run", out)
        self.assertIn("python3 script/framework.py init demo", out)

    def test_missing_dependency_runs_pip_with_exact_args_then_rechecks(self):
        versions = dict(ALL_OK, pywellen="")
        seen = []

        def fake_run(cmd, **kw):
            seen.append((list(cmd), kw))
            self.assertEqual(cmd, [sys.executable, "-m", "pip", "install", "-r",
                                   "requirements.txt"])
            self.assertEqual(kw.get("cwd"), self.root)
            versions["pywellen"] = "0.25.7"
            return _ns(0, "Successfully installed pywellen-0.25.7", "")

        code, out, run_mock, doctor_mock = self.run_setup(versions=versions, run=fake_run)
        self.assertEqual(code, 0, out)
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][0], [sys.executable, "-m", "pip", "install", "-r",
                                      "requirements.txt"])
        self.assertEqual(seen[0][1].get("cwd"), self.root)
        self.assertIn("pip 安装完成，重新检查 Python 依赖", out)
        self.assertIn("[通过] pywellen 0.25.7", out)
        doctor_mock.assert_called_once_with()

    def test_old_pywellen_is_treated_as_missing(self):
        versions = dict(ALL_OK, pywellen="0.24.0")
        code, out, run_mock, _ = self.run_setup(versions=versions, check=True)
        self.assertNotEqual(code, 0, out)
        self.assertIn("版本过旧", out)
        self.assertIn("pywellen", out)
        run_mock.assert_not_called()

    def test_pip_failure_without_pep668_reports_diagnostics(self):
        def fake_run(cmd, **kw):
            return _ns(1, "", "ERROR: Could not find a version that satisfies the requirement")

        code, out, _run_mock, _doctor = self.run_setup(
            versions={"PyYAML": "6.0.4"}, run=fake_run)
        self.assertNotEqual(code, 0, out)
        self.assertIn("pip 安装失败", out)
        self.assertIn("work/deps", out)
        self.assertIn("提示：", out)

    def test_check_mode_never_installs_and_missing_is_nonzero(self):
        code, out, run_mock, doctor_mock = self.run_setup(
            versions={"PyYAML": "6.0.4"}, check=True)
        self.assertNotEqual(code, 0, out)
        run_mock.assert_not_called()
        self.assertIn("[通过] 平台 macOS", out)
        self.assertIn("[缺失] pywellen", out)
        self.assertIn("缺失 pywellen", out)
        self.assertIn("pip install -r requirements.txt", out)
        self.assertIn("[通过] Verilator", out)
        doctor_mock.assert_called_once_with()

    def test_check_mode_all_ok_exits_zero_with_platform_line(self):
        code, out, run_mock, _doctor = self.run_setup(check=True)
        self.assertEqual(code, 0, out)
        run_mock.assert_not_called()
        self.assertIn("[通过] 平台 macOS：已实测", out)

    def test_python_too_old_fails(self):
        with mock.patch.object(setup_env, "check_python", return_value=False):
            code, out, run_mock, _doctor = self.run_setup()
        self.assertNotEqual(code, 0, out)
        self.assertIn("Python 版本过低", out)
        self.assertIn("要求 >=3.9", out)
        run_mock.assert_not_called()

    def test_verilator_missing_default_auto_installs_with_brew(self):
        state = {"verilator": 0}
        calls = []

        def fake_which(name):
            if name == "brew":
                return "/opt/homebrew/bin/brew"
            if name == "verilator":
                state["verilator"] += 1
                return None if state["verilator"] == 1 else "/opt/homebrew/bin/verilator"
            return None

        def fake_run(cmd, **kw):
            calls.append(list(cmd))
            if cmd == ["brew", "install", "verilator"]:
                return _ns(0, "installed verilator", "")
            raise AssertionError(cmd)

        code, out, run_mock, _doctor = self.run_setup(which=fake_which, run=fake_run)
        self.assertEqual(code, 0, out)
        self.assertEqual(calls, [["brew", "install", "verilator"]])
        self.assertIn("尝试自动安装 Verilator", out)
        self.assertIn("自动安装完成", out)
        self.assertIn("[通过] Verilator", out)
        self.assertIn("setup 完成，可以继续：", out)

    def test_verilator_auto_install_failure_prints_copyable_manual_command(self):
        which = {"brew": "/opt/homebrew/bin/brew"}  # verilator 始终不在 PATH

        def fake_run(cmd, **kw):
            if cmd == ["brew", "install", "verilator"]:
                return _ns(1, "", "brew install failed")
            raise AssertionError(cmd)

        code, out, run_mock, _doctor = self.run_setup(which=which, run=fake_run)
        self.assertNotEqual(code, 0, out)
        self.assertIn("自动安装未成功", out)
        self.assertIn("请手动执行这一条命令：brew install verilator", out)
        self.assertIn("brew install verilator", out)
        self.assertIn("Verilator", out)

    def test_skip_verilator_only_prints_guidance(self):
        code, out, run_mock, _doctor = self.run_setup(which={}, skip_verilator=True)
        self.assertNotEqual(code, 0, out)
        run_mock.assert_not_called()
        self.assertIn("已按 --skip-verilator 跳过", out)
        self.assertIn("macOS：brew install verilator", out)
        self.assertIn("Ubuntu/Debian", out)

    def test_linux_uses_apt_after_sudo_n_probe(self):
        state = {"verilator": 0}
        calls = []

        def fake_which(name):
            if name in ("apt-get", "sudo"):
                return "/usr/bin/" + name
            if name == "verilator":
                state["verilator"] += 1
                return None if state["verilator"] == 1 else "/usr/bin/verilator"
            return None

        def fake_run(cmd, **kw):
            calls.append(list(cmd))
            if cmd == ["sudo", "-n", "true"]:
                return _ns(0, "", "")
            if cmd == ["sudo", "-n", "apt-get", "install", "-y", "verilator"]:
                return _ns(0, "installed", "")
            raise AssertionError(cmd)

        code, out, _run_mock, _doctor = self.run_setup(
            platform="linux", which=fake_which, run=fake_run)
        self.assertEqual(code, 0, out)
        self.assertEqual(calls[0], ["sudo", "-n", "true"])
        self.assertIn(["sudo", "-n", "apt-get", "install", "-y", "verilator"], calls)
        self.assertIn("[通过] 平台 Linux", out)
        self.assertIn("本机未实测", out)

    def test_linux_sudo_probe_failure_reports_manual_command(self):
        which = {"apt-get": "/usr/bin/apt-get", "sudo": "/usr/bin/sudo"}
        calls = []

        def fake_run(cmd, **kw):
            calls.append(list(cmd))
            if cmd == ["sudo", "-n", "true"]:
                return _ns(1, "", "sudo: a password is required")
            raise AssertionError(cmd)

        code, out, _run_mock, _doctor = self.run_setup(
            platform="linux", which=which, run=fake_run)
        self.assertNotEqual(code, 0, out)
        self.assertEqual(calls, [["sudo", "-n", "true"]])
        self.assertIn("sudo -n 探测失败", out)
        self.assertIn("请手动执行这一条命令：sudo apt-get install -y verilator", out)

    def test_linux_dnf_used_when_no_apt(self):
        state = {"verilator": 0}
        calls = []

        def fake_which(name):
            if name in ("dnf", "sudo"):
                return "/usr/bin/" + name
            if name == "verilator":
                state["verilator"] += 1
                return None if state["verilator"] == 1 else "/usr/bin/verilator"
            return None

        def fake_run(cmd, **kw):
            calls.append(list(cmd))
            if cmd == ["sudo", "-n", "true"]:
                return _ns(0, "", "")
            if cmd == ["sudo", "-n", "dnf", "install", "-y", "verilator"]:
                return _ns(0, "", "")
            raise AssertionError(cmd)

        code, out, _run_mock, _doctor = self.run_setup(
            platform="linux", which=fake_which, run=fake_run)
        self.assertEqual(code, 0, out)
        self.assertIn(["sudo", "-n", "dnf", "install", "-y", "verilator"], calls)

    def test_doctor_nonzero_exit_code_is_passed_through(self):
        code, out, _run_mock, doctor_mock = self.run_setup(
            doctor=(2, "自检失败：缺 pywellen"))
        self.assertEqual(code, 2, out)
        doctor_mock.assert_called_once_with()
        self.assertIn("自检未通过", out)
        self.assertIn("自检失败：缺 pywellen", out)
        self.assertIn("toolchain/SETUP.md", out)

    def test_doctor_nonzero_wins_even_when_other_steps_look_ok(self):
        code, out, _run_mock, _doctor = self.run_setup(doctor=(1, "doctor fail"))
        self.assertEqual(code, 1, out)

    def test_setup_does_not_touch_state_or_events(self):
        with open(os.path.join(self.root, "state.json"), "w", encoding="utf-8") as fh:
            fh.write('{"sentinel": true}\n')
        with open(os.path.join(self.root, "events.jsonl"), "w", encoding="utf-8") as fh:
            fh.write('{"event": 1}\n')
        before = {name: open(os.path.join(self.root, name), "rb").read()
                  for name in os.listdir(self.root)}
        code, out, run_mock, _doctor = self.run_setup()
        self.assertEqual(code, 0, out)
        run_mock.assert_not_called()
        after = {name: open(os.path.join(self.root, name), "rb").read()
                 for name in os.listdir(self.root)}
        self.assertEqual(sorted(before), sorted(after))
        self.assertEqual(before["state.json"], after["state.json"])
        self.assertEqual(before["events.jsonl"], after["events.jsonl"])

    def test_win32_is_unsupported_no_pip_no_verilator_no_doctor(self):
        code, out, run_mock, doctor_mock = self.run_setup(
            platform="win32", versions={"PyYAML": "6.0.4"}, which={},
            install_verilator=True)
        self.assertNotEqual(code, 0, out)
        run_mock.assert_not_called()
        doctor_mock.assert_not_called()
        self.assertIn("[失败] 平台 Windows", out)
        self.assertIn("Windows 原生不支持", out)
        self.assertIn("请用 WSL2", out)
        self.assertIn("跳过 pip 安装", out)

    def test_win32_check_also_shows_platform_failure(self):
        code, out, run_mock, doctor_mock = self.run_setup(
            platform="win32", check=True)
        self.assertNotEqual(code, 0, out)
        run_mock.assert_not_called()
        doctor_mock.assert_not_called()
        self.assertIn("[失败] 平台 Windows", out)
        self.assertIn("WSL2", out)

    def test_pep668_falls_back_to_repo_venv_and_reexecs_with_venv_python(self):
        venv_python = os.path.join(self.root, ".venv", "bin", "python")
        calls = []

        def fake_run(cmd, **kw):
            calls.append((list(cmd), kw))
            if cmd[0] == sys.executable and cmd[1:3] == ["-m", "pip"]:
                return _ns(1, "", "error: externally-managed-environment\n"
                                   "This environment is externally managed (PEP 668)")
            if cmd[0] == sys.executable and cmd[1:3] == ["-m", "venv"]:
                os.makedirs(os.path.dirname(venv_python), exist_ok=True)
                with open(venv_python, "w", encoding="utf-8") as fh:
                    fh.write("#!/bin/sh\n")
                return _ns(0, "", "")
            if cmd[0] == venv_python and cmd[1:3] == ["-m", "pip"]:
                return _ns(0, "Successfully installed pywellen", "")
            if cmd[0] == venv_python and cmd[1] == os.path.join(
                    self.root, "script", "framework.py"):
                return _ns(0, "VENV SETUP OK", "")
            raise AssertionError(cmd)

        code, out, run_mock, doctor_mock = self.run_setup(
            versions={"PyYAML": "6.0.4"}, run=fake_run)
        self.assertEqual(code, 0, out)
        doctor_mock.assert_not_called()  # 交给 .venv 的 python 继续 setup
        self.assertIn("PEP 668", out)
        self.assertIn(".venv", out)
        self.assertIn("VENV SETUP OK", out)
        self.assertIn("后续请用", out)
        self.assertIn(".venv", out)
        self.assertIn("script/framework.py", out)
        first = calls[0]
        self.assertEqual(first[0], [sys.executable, "-m", "pip", "install", "-r",
                                    "requirements.txt"])
        self.assertIn([sys.executable, "-m", "venv", os.path.join(self.root, ".venv")],
                      [item[0] for item in calls])
        self.assertIn([venv_python, "-m", "pip", "install", "-r", "requirements.txt"],
                      [item[0] for item in calls])
        reexec = [item[0] for item in calls
                  if item[0][0] == venv_python
                  and item[0][1] == os.path.join(self.root, "script", "framework.py")]
        self.assertEqual(reexec, [[venv_python, os.path.join(
            self.root, "script", "framework.py"), "setup"]])

    def test_pep668_venv_install_failure_reports_manual_steps(self):
        venv_python = os.path.join(self.root, ".venv", "bin", "python")

        def fake_run(cmd, **kw):
            if cmd[0] == sys.executable and cmd[1:3] == ["-m", "pip"]:
                return _ns(1, "", "externally-managed-environment (PEP 668)")
            if cmd[0] == sys.executable and cmd[1:3] == ["-m", "venv"]:
                os.makedirs(os.path.dirname(venv_python), exist_ok=True)
                with open(venv_python, "w", encoding="utf-8") as fh:
                    fh.write("#!/bin/sh\n")
                return _ns(0, "", "")
            if cmd[0] == venv_python and cmd[1:3] == ["-m", "pip"]:
                return _ns(1, "", "no network")
            raise AssertionError(cmd)

        code, out, run_mock, _doctor = self.run_setup(
            versions={"PyYAML": "6.0.4"}, run=fake_run)
        self.assertNotEqual(code, 0, out)
        self.assertIn(".venv 内 pip 安装仍失败", out)
        self.assertIn("python3 -m venv .venv", out)
        self.assertIn("work/deps", out)


class PlatformInfoTests(unittest.TestCase):
    def test_platform_matrix(self):
        self.assertTrue(setup_env.platform_info("darwin")["ok"])
        self.assertIn("已实测", setup_env.platform_info("darwin")["detail"])
        linux = setup_env.platform_info("linux")
        self.assertTrue(linux["ok"])
        self.assertIn("manylinux", linux["detail"])
        self.assertIn("未实测", linux["detail"])
        windows = setup_env.platform_info("win32")
        self.assertFalse(windows["ok"])
        self.assertIn("WSL2", windows["detail"])
        self.assertFalse(setup_env.platform_info("someos")["ok"])

    def test_python_minimum(self):
        self.assertFalse(setup_env.check_python((3, 8)))
        self.assertTrue(setup_env.check_python((3, 9)))
        self.assertTrue(setup_env.check_python((3, 14)))


class SetupCliTests(unittest.TestCase):
    def _cli(self, *argv):
        env = os.environ.copy()
        env["ADF_ROOT"] = REPO
        return subprocess.run([sys.executable, os.path.join(REPO, "script", "framework.py")]
                              + list(argv), cwd=REPO, env=env, capture_output=True,
                              text=True, errors="replace", stdin=subprocess.DEVNULL,
                              timeout=180)

    def test_top_help_lists_setup(self):
        proc = self._cli("--help")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("setup", proc.stdout)

    def test_setup_help_lists_options(self):
        proc = self._cli("setup", "--help")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = proc.stdout + proc.stderr
        self.assertIn("setup", out)
        for flag in ("--check", "--install-verilator", "--skip-verilator"):
            self.assertIn(flag, out)

    def test_setup_check_output_is_readable(self):
        proc = self._cli("setup", "--check")
        out = proc.stdout + proc.stderr
        self.assertNotIn("Traceback", out)
        for word in ("一键环境配置", "平台", "Python", "Verilator"):
            self.assertIn(word, out)
        if "缺失" in out:
            self.assertNotEqual(proc.returncode, 0, out)
            self.assertIn("pip install -r requirements.txt", out)
        else:
            self.assertEqual(proc.returncode, 0, out)


if __name__ == "__main__":
    unittest.main()
