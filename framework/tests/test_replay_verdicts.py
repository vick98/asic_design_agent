# 作者：vick 邮箱：ykun@yk9811.com

"""R2b：复现判定不能凭失败次数，必须用稳定失败签名（用例身份 + 检查点）。

- 同签名且两次 FAIL -> reproduced；
- 异签名或签名不足 -> inconclusive；
- 重放 PASS -> not_reproduced；重放异常/缺失 -> replay_error；
- 原 FAIL 永不改写，失败次数不同但检查点相同仍判 reproduced。
"""

import unittest

from framework.profile_run import _replay_verdicts


def _sig(case="basic", checkpoints=("scb: FAIL exp=0/1/1 got=0/2/2",)):
    return {"identity": {"module": "pubip_counter", "variant": "base",
                         "case": case, "seed": "7"},
            "checkpoints": list(checkpoints),
            "digest": "digest-" + "|".join([case] + list(checkpoints))}


def _primary(result="FAIL", fail=1, signature=None, case="basic"):
    return {"module": "pubip_counter", "variant": "base", "case": case,
            "seed": "7", "result": result, "fail": fail,
            "failure_signature": signature}


def _replay(result, fail=1, signature=None, case="basic"):
    return {"module": "pubip_counter", "variant": "base", "case": case,
            "seed": "7", "attempt": "replay", "result": result, "fail": fail,
            "log": "pub_code/work/x/replay.log",
            "failure_signature": signature}


class ReplayVerdictTests(unittest.TestCase):
    def test_same_checkpoint_is_reproduced(self):
        out = _replay_verdicts([_primary(signature=_sig())],
                               [_replay("FAIL", signature=_sig())])
        self.assertEqual(out[0]["status"], "reproduced", out)
        self.assertEqual(out[0]["primary_result"], "FAIL")

    def test_different_checkpoint_is_inconclusive(self):
        other = _sig(checkpoints=("scb: 多余有效输出（期望队列空）",))
        out = _replay_verdicts([_primary(signature=_sig())],
                               [_replay("FAIL", signature=other)])
        self.assertEqual(out[0]["status"], "inconclusive", out)

    def test_missing_signature_is_inconclusive(self):
        out = _replay_verdicts([_primary(signature=None)],
                               [_replay("FAIL", signature=_sig())])
        self.assertEqual(out[0]["status"], "inconclusive", out)
        out = _replay_verdicts([_primary(signature=_sig())],
                               [_replay("FAIL", signature=None)])
        self.assertEqual(out[0]["status"], "inconclusive", out)
        empty = {"identity": {"case": "basic"}, "checkpoints": []}
        out = _replay_verdicts([_primary(signature=empty)],
                               [_replay("FAIL", signature=_sig())])
        self.assertEqual(out[0]["status"], "inconclusive", out)

    def test_replay_pass_is_not_reproduced(self):
        out = _replay_verdicts([_primary(signature=_sig())],
                               [_replay("PASS", fail=0, signature=None)])
        self.assertEqual(out[0]["status"], "not_reproduced", out)

    def test_missing_or_error_replay_is_replay_error(self):
        self.assertEqual(_replay_verdicts([_primary(signature=_sig())], [])[0]["status"],
                         "replay_error")
        out = _replay_verdicts([_primary(signature=_sig())],
                               [_replay("ERROR", signature=None)])
        self.assertEqual(out[0]["status"], "replay_error", out)

    def test_failure_counts_are_not_the_signature(self):
        # 两次 FAIL 的失败计数不同，但检查点相同：仍是同一签名 -> reproduced。
        out = _replay_verdicts([_primary(fail=2, signature=_sig())],
                               [_replay("FAIL", fail=5, signature=_sig())])
        self.assertEqual(out[0]["status"], "reproduced", out)

    def test_primary_fail_never_rewritten(self):
        item = _primary(signature=_sig())
        out = _replay_verdicts([item], [_replay("PASS", signature=None)])
        self.assertEqual(item["result"], "FAIL")
        self.assertEqual(out[0]["primary_result"], "FAIL")
        self.assertEqual(out[0]["replay_result"], "PASS")


if __name__ == "__main__":
    unittest.main()
