# 作者：vick 邮箱：ykun@yk9811.com

"""P1a：tc.py 只读用例枚举、变体分组与预期清单（多重集核对）。"""

import os
import unittest

from framework.gates import tc

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class CaseManifestTests(unittest.TestCase):
    """pubip_counter 是仓库里同时具备“无条件聚合 + ifdef 变体”的现成样本。"""

    @classmethod
    def setUpClass(cls):
        cls.root = os.path.join(REPO, "pub_code")
        cls.manifest = tc.case_manifest(cls.root, "pubip_counter")

    def _cases(self):
        return {row["case"]: row for row in self.manifest["cases"]}

    def test_manifest_enumerates_tc_all_cases_and_ifdef_variants(self):
        cases = self._cases()
        self.assertEqual(self.manifest["module"], "pubip_counter")
        self.assertEqual(sorted(cases), sorted([
            "basic", "max_end", "pow2_maxnum", "shift_width", "rst_clear",
            "cnt_rst", "cnt_end", "cycle",
        ]))
        for row in self.manifest["cases"]:
            self.assertEqual(row["module"], "pubip_counter")
        cycle = cases["cycle"]
        self.assertEqual(cycle["variant"], "PUBIP_CNT_CYCLE")
        self.assertEqual(cycle["defines"], ["PUBIP_CNT_CYCLE"])
        # cycle 只注册在 factory 的 ifdef 里、不进 tc_all：聚合关系必须显式记下来。
        self.assertFalse(cycle["aggregated"])
        for name in ("basic", "max_end", "pow2_maxnum", "shift_width",
                     "rst_clear", "cnt_rst", "cnt_end"):
            self.assertEqual(cases[name]["variant"], "base")
            self.assertTrue(cases[name]["aggregated"])

    def test_expected_is_frozen_from_requested_variants(self):
        base = tc.expected_cases(self.manifest, seeds=["7"])
        self.assertEqual(len(base), 7, "无编译宏时只预期 base 变体的 7 例")
        self.assertEqual({row[1] for row in base}, {"base"})
        with_variant = tc.expected_cases(self.manifest, defines=["PUBIP_CNT_CYCLE"], seeds=["7"])
        self.assertEqual(len(with_variant), 8)
        self.assertIn(("pubip_counter", "PUBIP_CNT_CYCLE", "cycle", "7"), with_variant)
        # R1a：变体匹配看宏名，带配置值的请求必须仍调度该变体。
        assigned = tc.expected_cases(self.manifest, defines=["PUBIP_CNT_CYCLE=1"],
                                     seeds=["7"])
        self.assertEqual(len(assigned), 8, assigned)
        self.assertEqual(sum(1 for row in assigned if row[2] == "cycle"), 1)
        self.assertIn(("pubip_counter", "PUBIP_CNT_CYCLE", "cycle", "7"), assigned)
        # 多 seed 时按 seed 展开，每 (variant, case, seed) 各一次。
        two_seeds = tc.expected_cases(self.manifest, seeds=["7", "8"])
        self.assertEqual(len(two_seeds), 7 * 2)

    def test_case_count_still_matches_legacy_gate(self):
        self.assertEqual(tc.case_count(self.root, "pubip_counter"), 7)


class CaseCoverageTests(unittest.TestCase):
    """通过条件：故意漏一例、重复另一例，总数相同仍必须失败。"""

    def setUp(self):
        self.expected = [
            ("u", "base", "basic", "7"), ("u", "base", "max_end", "7"),
            ("u", "base", "pow2_maxnum", "7"),
        ]

    def test_exact_multiset_passes(self):
        result = tc.check_case_coverage(self.expected, list(self.expected))
        self.assertTrue(result["ok"])
        self.assertEqual(result["expected"], 3)
        self.assertEqual(result["observed"], 3)

    def test_missing_one_duplicated_one_same_total_still_fails(self):
        observed = [self.expected[0], self.expected[2], self.expected[2]]  # 漏 max_end，重复 pow2
        result = tc.check_case_coverage(self.expected, observed)
        self.assertFalse(result["ok"])
        self.assertEqual(result["observed"], result["expected"])
        self.assertEqual(result["missing"], ["u/base/max_end/seed=7"])
        self.assertEqual(result["unexpected"], ["u/base/pow2_maxnum/seed=7"])
        self.assertEqual(result["duplicate"], ["u/base/pow2_maxnum/seed=7"])

    def test_extra_execution_fails_even_when_all_expected_ran(self):
        observed = list(self.expected) + [("u", "base", "extra", "7")]
        result = tc.check_case_coverage(self.expected, observed)
        self.assertFalse(result["ok"])
        self.assertEqual(len(result["unexpected"]), 1)
        self.assertEqual(result["missing"], [])

    def test_missing_execution_fails(self):
        result = tc.check_case_coverage(self.expected, self.expected[:-1])
        self.assertFalse(result["ok"])
        self.assertEqual(len(result["missing"]), 1)

    def test_dict_entries_are_accepted(self):
        expected = [{"module": "u", "variant": "base", "case": "basic", "seed": "7"}]
        observed = [{"module": "u", "variant": "base", "case": "basic", "seed": 7}]
        self.assertTrue(tc.check_case_coverage(expected, observed)["ok"])


if __name__ == "__main__":
    unittest.main()
