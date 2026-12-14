# 作者：vick 邮箱：ykun@yk9811.com

"""R2a：首跑/重放/记录的产物必须绑定同一次运行，串运行不得互相覆盖。

两层证据：
- 真实 OSS 驱动的脚本布局：编译目录、tb_local.f、逐例日志、重放可执行文件都落在
  同一次运行的 run_<id>/ 下，重放脚本不重新编译（修前它们共享 <work>/obj_* 与
  <work>/primary_*.log，可被下一次运行覆盖）。
- 框架侧并发反例：A 首跑 FAIL 后在重放前用确定性屏障暂停，启动 B 后再继续 A；
  断言重放用 A 的 run 目录/二进制 token/seed，B 不覆盖 A 的日志与波形，
  记录后旧产物仍可定位。
"""

import hashlib
import importlib.util
import os
import re
import shutil
import tempfile
import threading
import time
import unittest

from framework.engine import record_run
from framework.profile_run import run_sim
from framework.state import init_sys, load_state
from framework.tests.util import RepoTest, checkout_root
from framework import waves

REPO = checkout_root()
DRIVER_PATH = os.path.join(REPO, "toolchain", "profiles", "oss_verilator",
                           "drivers", "sim.py")


def _driver():
    spec = importlib.util.spec_from_file_location("oss_verilator_driver_r2a", DRIVER_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def _digest(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


class DriverRunLayoutTests(unittest.TestCase):
    """真实 OSS 驱动：同一次运行的二进制/清单/逐例日志都在 run_<id>/ 内。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        self.driver = _driver()
        self.profile = {"local_root": self.root, "id": "oss_verilator"}
        _write(os.path.join(self.root, "pub_code", "testbench", "pubip_counter",
                            "pubip_counter_tb.f"), "../tb_common/tb_pkg.sv" + chr(10))

    def _selected(self):
        return [("pubip_counter", "base", "basic", "7")]

    def test_primary_artifacts_live_in_the_run_dir(self):
        script = self.driver.remote_script(
            self.profile, "pubip", "", "pubip_counter", wave="off",
            defines=[], cases=[{"variant": "base", "defines": []}],
            selected=self._selected(), wave_id="run_aaa")
        work = os.path.join(self.root, "pub_code", "work", "pubip_counter")
        run = os.path.join(work, "run_aaa")
        self.assertIn("-Mdir %s/obj_base" % run, script)
        self.assertIn("-F %s/tb_local.f" % run, script)
        self.assertIn("> %s/primary_base_basic_seed7.log" % run, script)
        self.assertNotIn("> %s/primary_base_basic_seed7.log" % work, script)
        self.assertIn(os.path.join(run, "tb_local.f"), script)

    def test_replay_reuses_the_same_run_dir_without_recompiling(self):
        script = self.driver.replay_script(
            self.profile, "pubip", "", "pubip_counter", wave="on-fail",
            failed=[{"variant": "base", "case": "basic", "seed": "7"}],
            wave_id="run_aaa")
        run = os.path.join(self.root, "pub_code", "work", "pubip_counter", "run_aaa")
        self.assertNotIn("verilator --binary", script)
        self.assertIn("%s/obj_base/sim_base" % run, script)
        self.assertIn("> %s/replay_base_basic_seed7.log" % run, script)


DRIVER = '''"""R2a 假逐例调度驱动：产物按 run 目录隔离，重放可阻塞在确定性屏障。"""
import os
import shlex
import time

CASE_SCHEDULER = True
REPLAY = True
REJECT_SEED_ZERO = True


def _q(text):
    return shlex.quote(str(text))


def _work(profile, module):
    return os.path.join(profile["local_root"], "pub_code", "work", module)


def _run_dir(profile, module, wave_id):
    return os.path.join(_work(profile, module), wave_id or "flat")


def _case_fail(defines, case):
    names = {item.split("=", 1)[0] for item in (defines or ())}
    return ("FAIL_" + case.upper()) in names


def _hold(profile, module, wave_id):
    """重放前暂停：写 ready，等到 release（测试按文件出现推进，不用固定 sleep 判结论）。"""
    if os.environ.get("R2A_HOLD_REPLAY") != "1" or not wave_id:
        return
    run = _run_dir(profile, module, wave_id)
    ready = os.path.join(run, "replay_waiting")
    release = os.path.join(run, "replay_release")
    with open(ready, "w", encoding="utf-8") as fh:
        fh.write(wave_id)
    deadline = time.monotonic() + 60
    while not os.path.isfile(release):
        if time.monotonic() > deadline:
            raise RuntimeError("R2A barrier timeout")
        time.sleep(0.01)


def remote_script(profile, scenario, sys_name, module, wave="off", coverage=False,
                  compile_only=False, tc="", seed="", seeds=None, wall=3600,
                  timeout_us="", defines=(), cases=None, selected=None,
                  wave_format="fst", wave_id=""):
    del scenario, sys_name, coverage, tc, seed, seeds, wall, timeout_us, wave_format
    work = _work(profile, module)
    run = _run_dir(profile, module, wave_id)
    wavebase = os.path.join(work, "waves", wave_id or "flat")
    lines = ["echo TOOL_VERSION sim fake-r2a",
             "mkdir -p %s %s" % (_q(run), _q(wavebase))]
    for variant in sorted({row[1] for row in selected or ()}):
        obj = os.path.join(run, "obj_" + variant)
        lines.append("mkdir -p %s" % _q(obj))
        lines.append('echo "%s" > %s' % (wave_id or "flat", _q(os.path.join(obj, "token"))))
        lines.append('echo "FAKE_COMPILE variant=%s rc=0"' % variant)
    if compile_only:
        lines.append("echo COMPILE_ONLY")
        return chr(10).join(lines) + chr(10)
    for module_name, variant, case, one_seed in selected or ():
        log = os.path.join(run, "primary_%s_%s_seed%s.log" % (variant, case, one_seed))
        rel_log = os.path.relpath(log, profile["local_root"]).replace(os.sep, "/")
        result = "FAIL" if _case_fail(defines, case) else "PASS"
        token = wave_id or "flat"
        lines.append('printf "TOKEN=%s CHECKPOINT=%s RESULT=%s\\n" > %s'
                     % (token, case, result, _q(log)))
        lines.append('echo "CASE_RUN module=%s variant=%s case=%s seed=%s attempt=primary rc=0 log=%s result=%s checkpoint=%s"'
                     % (module_name, variant, case, one_seed, rel_log, result, case))
        if wave == "all":
            wf = os.path.join(wavebase, "%s_%s_%s_seed%s.fst" % (module_name, variant, case, one_seed))
            rel_wf = os.path.relpath(wf, profile["local_root"]).replace(os.sep, "/")
            lines.append("printf W > %s" % _q(wf))
            lines.append('echo "WAVE module=%s variant=%s case=%s seed=%s attempt=primary path=%s"'
                         % (module_name, variant, case, one_seed, rel_wf))
    return chr(10).join(lines) + chr(10)


def replay_script(profile, scenario, sys_name, module, wave="on-fail",
                  wave_format="fst", failed=None, wall=3600, timeout_us="",
                  wave_id="", **_kwargs):
    del scenario, sys_name, wave, wave_format, wall, timeout_us
    _hold(profile, module, wave_id)
    run = _run_dir(profile, module, wave_id)
    wavebase = os.path.join(_work(profile, module), "waves", wave_id or "flat")
    lines = ["echo TOOL_VERSION sim fake-r2a",
             "mkdir -p %s %s" % (_q(run), _q(wavebase))]
    for item in failed or ():
        variant = item.get("variant") or "base"
        case = item["case"]
        one_seed = str(item.get("seed") or "")
        with open(os.path.join(run, "obj_%s" % variant, "token"), encoding="utf-8") as fh:
            token = fh.read().strip()
        result = "FAIL" if os.environ.get("R2A_REPLAY_FAIL") == "1" else "PASS"
        log = os.path.join(run, "replay_%s_%s_seed%s.log" % (variant, case, one_seed))
        rel_log = os.path.relpath(log, profile["local_root"]).replace(os.sep, "/")
        lines.append('printf "TOKEN=%s CHECKPOINT=%s RESULT=%s\\n" > %s'
                     % (token, case, result, _q(log)))
        lines.append('echo "CASE_RUN module=%s variant=%s case=%s seed=%s attempt=replay rc=0 log=%s result=%s checkpoint=%s"'
                     % (item.get("module") or "", variant, case, one_seed, rel_log,
                        result, case))
        wf = os.path.join(wavebase, "%s_%s_%s_seed%s.fst" % (
            item.get("module") or "", variant, case, one_seed))
        rel_wf = os.path.relpath(wf, profile["local_root"]).replace(os.sep, "/")
        lines.append("printf W > %s" % _q(wf))
        lines.append('echo "WAVE module=%s variant=%s case=%s seed=%s attempt=replay path=%s"'
                     % (item.get("module") or "", variant, case, one_seed, rel_wf))
    return chr(10).join(lines) + chr(10)


def _kv(text):
    return dict(item.split("=", 1) for item in text.split() if "=" in item)


def parse(capability, log_text, artifact_dir=""):
    del capability, artifact_dir
    checks = {"result_pass": 0, "result_fail": 0, "compile_error": 0,
              "sim_crash": 0, "executed_cases": [], "compiled_variants": [], "waves": []}
    replay = []
    for line in (log_text or "").splitlines():
        if line.startswith("TOOL_VERSION sim "):
            checks["tool_versions"] = {"sim": line[len("TOOL_VERSION sim "):].strip()}
        elif line.startswith("FAKE_COMPILE "):
            checks["compiled_variants"].append(_kv(line[len("FAKE_COMPILE "):]))
        elif line.startswith("CASE_RUN "):
            fields = _kv(line[len("CASE_RUN "):])
            entry = {"module": fields.get("module") or "",
                     "variant": fields.get("variant") or "base",
                     "case": fields.get("case") or "",
                     "seed": fields.get("seed") or "",
                     "attempt": fields.get("attempt") or "primary",
                     "result": fields.get("result") or "ERROR",
                     "log": fields.get("log") or ""}
            if entry["attempt"] == "replay":
                replay.append(entry)
                continue
            checks["executed_cases"].append(entry)
            if entry["result"] == "PASS":
                checks["result_pass"] += 1
            elif entry["result"] == "FAIL":
                checks["result_fail"] += 1
            else:
                checks["sim_crash"] = 1
        elif line.startswith("WAVE "):
            checks["waves"].append(_kv(line[len("WAVE "):]))
    if replay:
        checks["replay_cases"] = replay
    if checks["result_fail"]:
        checks["seeds_failed"] = checks["result_fail"]
    return checks
'''

PROFILE = '''id: r2a_iso
title: R2a 逐例调度隔离剖面
transport: local
local_root: ""
mirror_root: ""
tools:
  sim: {available: true}
'''


class ConcurrentReplayTests(RepoTest):
    def setUp(self):
        super().setUp()
        self.name = "r2asys"
        init_sys(self.root, self.name)
        base = os.path.join(self.root, "toolchain", "profiles", "r2a_iso")
        _write(os.path.join(base, "profile.yaml"), PROFILE)
        _write(os.path.join(base, "drivers", "sim.py"), DRIVER)
        self.active = os.path.join(self.root, "toolchain", "active")
        with open(self.active, encoding="utf-8") as fh:
            self._original_active = fh.read()
        self.addCleanup(_write, self.active, self._original_active)
        _write(self.active, "r2a_iso" + chr(10))
        self.addCleanup(os.environ.pop, "R2A_HOLD_REPLAY", None)
        self.addCleanup(os.environ.pop, "R2A_REPLAY_FAIL", None)

    def _req(self, **overrides):
        req = {"scenario": "pubip", "sys": self.name, "module": "pubip_counter",
               "wave": "off", "wave_format": "fst", "seed": "7", "seeds": [],
               "defines": [], "coverage": False, "compile_only": False,
               "dry_run": False, "wall": 60, "timeout_us": "", "tc": "",
               "no_sync": True, "no_record": True}
        req.update(overrides)
        return req

    def _sim(self, **overrides):
        return run_sim(self._req(**overrides))

    def _rid(self, log_path):
        matched = re.search(r"/work/pubip_counter/(run_[0-9a-f]+)/", log_path)
        found = re.search(r"/(run_[0-9a-f]+)/", log_path)
        return (matched or found).group(1) if (matched or found) else ""

    def _run_dir(self, rid):
        return os.path.join(self.root, "pub_code", "work", "pubip_counter", rid)

    def test_off_runs_get_distinct_run_dirs_and_do_not_overwrite(self):
        first = self._sim(wave="off")
        self.assertEqual(first["status"], "pass", first)
        rid1 = self._rid(first["checks"]["executed_cases"][0]["log"])
        primary1 = os.path.join(self.root,
                                first["checks"]["executed_cases"][0]["log"])
        digest1 = _digest(primary1)
        second = self._sim(wave="off", defines=["B_CFG=1"], seed="8")
        self.assertEqual(second["status"], "pass", second)
        rid2 = self._rid(second["checks"]["executed_cases"][0]["log"])
        self.assertTrue(rid1 and rid2, (rid1, rid2))
        self.assertNotEqual(rid1, rid2)
        self.assertEqual(_digest(primary1), digest1, "首次运行日志被覆盖")
        self.assertTrue(os.path.isfile(os.path.join(
            self.root, second["checks"]["executed_cases"][0]["log"])))

    def test_replay_after_concurrent_run_uses_primary_run_artifacts(self):
        os.environ["R2A_HOLD_REPLAY"] = "1"
        req = self._req(wave="on-fail", defines=["FAIL_BASIC"])
        result = {}
        errors = []

        def _run_a():
            try:
                result["a"] = run_sim(req)
            except Exception as exc:  # 线程内异常带回主线程断言
                errors.append(exc)

        thread = threading.Thread(target=_run_a, name="r2a-A")
        thread.start()
        deadline = time.monotonic() + 60
        waiting = ""
        while time.monotonic() < deadline:
            roots = os.path.join(self.root, "pub_code", "work", "pubip_counter")
            found = [name for name in os.listdir(roots) if name.startswith("run_")
                     and os.path.isfile(os.path.join(roots, name, "replay_waiting"))]
            if found:
                waiting = found[0]
                break
            time.sleep(0.01)
        self.assertTrue(waiting, "A 没有停在重放前屏障")
        self.assertEqual(errors, [])
        run_a = self._run_dir(waiting)
        primary_log = os.path.join(run_a, "primary_base_basic_seed7.log")
        token_file = os.path.join(run_a, "obj_base", "token")
        self.assertTrue(os.path.isfile(primary_log), primary_log)
        before = {path: _digest(path) for path in (primary_log, token_file)}

        b = self._sim(wave="off", defines=["B_CFG=1"], seed="8")
        self.assertEqual(b["status"], "pass", b)
        rid_b = self._rid(b["checks"]["executed_cases"][0]["log"])
        self.assertNotEqual(rid_b, waiting)
        for path, digest in before.items():
            self.assertEqual(_digest(path), digest, "B 覆盖了 A 的产物：%s" % path)

        with open(os.path.join(run_a, "replay_release"), "w", encoding="utf-8") as fh:
            fh.write("go" + chr(10))
        thread.join(60)
        self.assertFalse(thread.is_alive(), "A 重放没有完成")
        self.assertEqual(errors, [])
        a = result["a"]
        self.assertEqual(a["status"], "fail", a)
        replay = a["checks"]["replay_cases"]
        self.assertEqual(len(replay), 1, replay)
        self.assertEqual(replay[0]["case"], "basic")
        self.assertEqual(replay[0]["status"], "not_reproduced", replay[0])
        self.assertTrue(replay[0]["replay_log"].startswith(
            "pub_code/work/pubip_counter/%s/" % waiting), replay[0])
        self.assertIn(waiting, replay[0]["replay_log"])
        replay_log = os.path.join(self.root, replay[0]["replay_log"])
        with open(replay_log, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("TOKEN=%s" % waiting, text)
        self.assertIn("TOKEN=%s" % waiting, open(primary_log, encoding="utf-8").read())

        # 记录 A/B 后，旧记录的波形仍能定位到 A 的 run 目录。
        rid_a = record_run(self.root, self.name, a)
        record_run(self.root, self.name, b)
        state = load_state(self.root, self.name)
        row = [item for item in state["runs"] if item.get("id") == rid_a][0]
        manifest = row.get("wave_manifest") or []
        self.assertTrue(manifest, row)
        for entry in manifest:
            self.assertIn(waiting, entry["path"])
            full = os.path.join(self.root, entry["path"])
            self.assertTrue(os.path.isfile(full), full)
        entries = waves.manifest_entries(waves.load_runs(self.root, self.name))
        old = [entry for entry in entries if entry.get("run") == rid_a]
        self.assertTrue(old)
        self.assertTrue(all(entry.get("path") for entry in old))


if __name__ == "__main__":
    unittest.main()
