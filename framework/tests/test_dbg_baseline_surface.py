# 作者：vick 邮箱：ykun@yk9811.com

"""P4a 最终观察面契约：十个命令、无 npi/trace/active/design、JSON 口径、fp 最小键。"""

import unittest

from framework import dbg, waves

FINAL = {"doctor", "ctx", "waves", "signals", "wave", "value",
         "extract", "windows", "diff", "fsm"}
REMOVED = {"npi", "trace", "active", "design"}
JSON_READY = FINAL - {"ctx"}


def _sub():
    return dbg.build_parser()._subparsers._group_actions[0].choices


class FinalSurfaceTests(unittest.TestCase):
    def test_command_surface_is_exactly_the_final_toolbox(self):
        self.assertEqual(set(_sub()), FINAL)

    def test_removed_groups_are_not_in_help_or_dispatch(self):
        text = dbg.build_parser().format_help()
        for name in REMOVED:
            self.assertNotIn(name, text)
        for name in REMOVED:
            with self.assertRaises(SystemExit) as ctx:
                dbg.run_dbg("/tmp", "demo", [name])
            self.assertEqual(ctx.exception.code, 2)

    def test_json_flags_on_all_query_commands_except_ctx(self):
        sub = _sub()
        for name in sorted(JSON_READY):
            options = {opt for action in sub[name]._actions for opt in action.option_strings}
            self.assertIn("--json", options, name)
        for name in ("ctx",):
            options = {opt for action in sub[name]._actions for opt in action.option_strings}
            self.assertNotIn("--json", options)

    def test_wave_has_explicit_summary_flip_choice(self):
        options = [action for action in _sub()["wave"]._actions
                   if "--summary" in action.option_strings]
        self.assertEqual(options[0].choices, ["flip"])
        self.assertIsNone(options[0].default)  # 未给即 None；给了就必须实现，不得静默忽略

    def test_fp_has_minimum_locator_keys(self):
        fp = waves.fp_for(
            {"entry": {"path": "demodb/work/waves/a.fst", "format": "fst",
                       "case": "1", "seed": "7", "module": "dut",
                       "variant": "base", "attempt": "primary"},
             "run": {"id": "R001", "wave_manifest": []}, "path": "a.fst",
             "full": "x", "format": "fst"},
            {"id": "R001"}, object(), ctx_rev=0,
            backend_version_text="pywellen 0.25", sampling="clock_edge",
            tool="dbg diff")
        for key in ("tool", "wave", "run", "format", "size", "mtime_ns", "case",
                    "seed", "backend", "backend_version", "sampling", "inputs_digest",
                    "query_digest", "from_ctx", "ctx_rev"):
            self.assertIn(key, fp)


if __name__ == "__main__":
    unittest.main()
