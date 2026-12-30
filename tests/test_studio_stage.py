"""The studio stepper follows the episode's real stage."""
from types import SimpleNamespace
import unittest

from app.ui import _effective_gateway_for_ui, _stage_for_selected_episode, _studio_resume_url


def _episode(**fields):
    base = dict(
        current_gateway=1,
        production_status="draft",
        status="DRAFT",
        script=None,
        scene_videos=[],
        generation_jobs=[],
    )
    base.update(fields)
    return SimpleNamespace(**base)


class StudioStageTest(unittest.TestCase):
    def test_generated_script_is_scriptwriter_even_if_gateway_lags(self):
        ep = _episode(script={"scenes": [{"scene_id": 1}]})
        self.assertEqual(_stage_for_selected_episode(ep), 2)
        self.assertEqual(_effective_gateway_for_ui(ep), 2)

    def test_pitch_only_episode_stays_on_approved_pitches(self):
        ep = _episode()
        self.assertEqual(_stage_for_selected_episode(ep), 0)
        self.assertEqual(_effective_gateway_for_ui(ep), 1)

    def test_studio_nav_returns_to_the_last_stage_and_episode(self):
        ep = _episode(id="ep_9", studio_ui_stage=4, studio_ui_scene=None, current_gateway=4)
        self.assertEqual(_studio_resume_url(ep), "/studio?stage=4&episode=ep_9")
        script = _episode(id="ep_8", studio_ui_stage=2, studio_ui_scene=3, current_gateway=2, script={"scenes": [{"scene_id": 1}]})
        self.assertEqual(_studio_resume_url(script), "/studio?stage=2&episode=ep_8&scene=3")
