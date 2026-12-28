"""Agent 1 only flags whole dialogue lines copied from earlier episodes."""
import unittest
from unittest.mock import patch

from app.agents import agent_1_scriptwriter as sw


def _script(*lines, hook=""):
    return {
        "merch_punchline_trigger": hook,
        "scenes": [{"scene_id": 1, "title": "The Vote", "dialogue": [{"character": "chloe", "text": t} for t in lines]}],
    }


class RepetitionCheckTest(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(sw, "_library_lexicon", return_value={"major l", "for the algorithm"})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.previous = [
            _script("Major L, the camera's poll says your hair lost."),
            _script("Live poll says your cross-exam is question-shaped content."),
        ]

    def gap(self, *lines, hook="All Wheel Denial"):
        return sw.repetition_gap_message(
            _script(*lines, hook=hook),
            pitch_text="Chloe turns the debate into a follower poll.",
            previous_scripts=self.previous,
            merch_hook=hook,
        )

    def test_shared_phrase_and_slang_pass(self):
        self.assertEqual(self.gap("Major L, Dad. The poll says we're cooked."), "")
        self.assertEqual(self.gap("For the algorithm."), "")

    def test_copied_line_is_flagged(self):
        line = "Major L, the camera's poll says your hair lost!"
        self.assertIn(line, self.gap(line))

    def test_near_copy_is_flagged(self):
        self.assertTrue(self.gap("Major L, the camera's poll says your hair really lost."))

    def test_merch_hook_alone_is_ignored(self):
        hook = "Four Wheels And Zero Common Sense"
        self.previous = [_script(f"Fine; {hook}.", hook=hook)]
        self.assertEqual(self.gap(f"Fine; {hook}.", hook=hook), "")


if __name__ == "__main__":
    unittest.main()
