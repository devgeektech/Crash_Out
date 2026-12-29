"""Punchline suggestion tests with simulated OpenAI."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.merch import suggestions


def _episode():
    lines = ["The printer is on strike again.", "I need coffee immediately.", "Meetings ruin everything."]
    return SimpleNamespace(
        id="ep_s", title="Printer Strike", user_id=None, merch_punchline="Printer Strike",
        selected_concept={"episode_name": "Printer Strike"},
        script={"merch_punchline_trigger": "Printer Strike",
                "dialogue_lines": [{"text": t} for t in lines], "scenes": []},
    )


def _reply(items):
    resp = MagicMock(status_code=200)
    resp.json.return_value = {"choices": [{"message": {"content": json.dumps({"suggestions": items})}}]}
    return resp


class PunchlineSuggestionsTest(unittest.TestCase):
    def setUp(self):
        suggestions._failed.clear()
        self.ep = _episode()
        self.state = SimpleNamespace(save_episode=MagicMock())
        p = patch("app.state.state_manager", self.state)
        p.start()
        self.addCleanup(p.stop)

    def test_three_valid_suggestions_are_saved_once(self):
        self.assertTrue(suggestions.view(self.ep)["pending"])
        reply = _reply(["Printer Strike", "Totally Unrelated Words", "Coffee Immediately",
                        "one two three four five six seven eight nine", "Meetings Ruin Everything"])
        with patch("app.studio.artwork.api_key_for", return_value="k"), \
                patch.object(suggestions.requests, "post", return_value=reply) as post:
            found = suggestions.ensure(self.ep)
            self.assertEqual(suggestions.ensure(self.ep), found)
        self.assertEqual(found, ["Printer Strike", "Coffee Immediately", "Meetings Ruin Everything"])
        self.assertEqual(post.call_count, 1)
        self.state.save_episode.assert_called_once_with("ep_s")
        view = suggestions.view(self.ep, "My Own Line")
        self.assertFalse(view["pending"])
        self.assertTrue(view["custom"])

    def test_fallback_without_openai(self):
        with patch("app.studio.artwork.api_key_for", return_value=""):
            found = suggestions.ensure(self.ep)
        self.assertEqual(len(set(found)), 3)
        self.assertEqual(found[0], "Printer Strike")

    def test_failed_request_is_not_saved(self):
        with patch("app.studio.artwork.api_key_for", return_value="k"), \
                patch.object(suggestions.requests, "post", side_effect=RuntimeError("down")) as post:
            self.assertEqual(len(suggestions.ensure(self.ep)), 3)
            self.assertEqual(len(suggestions.ensure(self.ep)), 3)
        self.assertEqual(post.call_count, 1)
        self.assertNotIn(suggestions.KEY, self.ep.script)

    def test_edited_episode_keeps_the_original(self):
        self.ep.merch_punchline = "Coffee Immediately"
        self.ep.script["merch_punchline_edited"] = True
        with patch("app.studio.artwork.api_key_for", return_value=""):
            self.assertEqual(suggestions.ensure(self.ep)[0], "Printer Strike")


if __name__ == "__main__":
    unittest.main()
