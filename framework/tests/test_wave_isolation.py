# 作者：vick 邮箱：ykun@yk9811.com

"""P1-2 回归：每次运行独立波形子目录；后续运行不 rm/覆盖先前运行的文件。"""

import importlib.util
import os
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DRIVER = os.path.join(REPO, "toolchain", "profiles", "oss_verilator",
                      "drivers", "sim.py")


def _driver():
    spec = importlib.util.spec_from_file_location("oss_isolation_driver", DRIVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class WaveIsolationTests(unittest.TestCase):
    def test_each_run_uses_its_own_wave_subdir_and_never_removes_others(self):
        drv = _driver()
        profile = {"local_root": "/tmp/adf_isolation", "id": "oss_verilator"}
        args = ("pubip", "", "counter", "base", "basic", "7", "primary", 1,
                "fst", 3600, "")
        first = "\n".join(drv._run_lines(profile, *args, wave_id="run_aaa"))
        second = "\n".join(drv._run_lines(profile, *args, wave_id="run_bbb"))
        self.assertIn("/waves/run_aaa/", first)
        self.assertIn("/waves/run_bbb/", second)
        self.assertNotIn("/waves/run_bbb/", first)
        self.assertNotIn("/waves/run_aaa/", second)
        for script, mine, other in ((first, "run_aaa", "run_bbb"),
                                    (second, "run_bbb", "run_aaa")):
            self.assertNotIn("waves/" + other, script)
            self.assertIn("rm -f", script)
            self.assertIn("/waves/" + mine + "/", script)

    def test_primary_and_replay_share_the_same_run_subdir(self):
        drv = _driver()
        profile = {"local_root": "/tmp/adf_isolation", "id": "oss_verilator"}
        failed = [{"variant": "base", "case": "basic", "seed": "7"}]
        replay = drv.replay_script(profile, "pubip", "", "counter",
                                   failed=failed, wave_id="run_same")
        self.assertIn("/waves/run_same/", replay)


if __name__ == "__main__":
    unittest.main()
