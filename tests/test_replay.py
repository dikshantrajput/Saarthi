"""Run 20261216-225012 replayed through the planner with a scripted fake model (scripts/replay_run.py)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import replay_run  # noqa: E402


class Replay(unittest.TestCase):
    def test_trimming_keeps_the_conversation_small_on_the_old_run(self):
        # The old run's last call handed over without a look; the planner now refuses that, so the
        # replay stops at the same 16 calls to measure the same conversation.
        calls, info = replay_run.replay(replay_run.old_script(), stale_retry=False, max_steps=16)
        convo = sum(calls) - info["fixed"]
        self.assertEqual(info["model_calls"], 16)
        self.assertLess(convo, 50_000)          # old code: about 84k
        per_call_fixed = info["fixed"] / len(calls)   # prompt and tools: the same each call, prompt-cached
        self.assertLess(max(calls) - per_call_fixed, 6_000)   # old code: about 10k of conversation by the last call

    def test_the_new_plan_drafts_in_five_calls(self):
        calls, info = replay_run.replay(replay_run.new_script(), stale_retry=True)
        self.assertEqual((info["outcome"], info["model_calls"]), ("finished", 5))
        self.assertLess(sum(calls), 40_000)


if __name__ == "__main__":
    unittest.main()
