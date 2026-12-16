"""Recipes: saved steps replay through the same safety gate, found again by label."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fakes import FakeAX, Log, SilentIO

from macpilot.recipes import RecipeBook, replay, task_key

PRESS_COMPOSE = {"tool": "press", "args": {"id": 7}, "target": {"app": "Mail", "label": "Compose"}}
PRESS_SEND = {"tool": "press", "args": {"id": 7}, "target": {"app": "Mail", "label": "Send"}}


@mock.patch("macpilot.recipes.time.sleep", lambda s: None)
@mock.patch("macpilot.recipes.fx.status", lambda *a, **k: None)
class Recipes(unittest.TestCase):
    def test_book_round_trip_and_key_normalisation(self):
        with tempfile.TemporaryDirectory() as d:
            book = RecipeBook(Path(d) / "recipes.json")
            book.save("Open  Compose!", [PRESS_COMPOSE])
            self.assertEqual(RecipeBook(Path(d) / "recipes.json").get("open compose"), [PRESS_COMPOSE])
            self.assertTrue(book.forget("OPEN COMPOSE"))
            self.assertIsNone(book.get("open compose"))
        self.assertEqual(task_key("Email sam@x.com, now!"), "email sam@x.com now")

    def test_replay_finds_element_by_label_not_old_id(self):
        ax = FakeAX()
        outcome, _ = replay([PRESS_COMPOSE], SilentIO(), ax, Log())
        self.assertEqual((outcome, ax.pressed), ("finished", [1]))

    def test_replay_risky_step_still_asks(self):
        ax, io = FakeAX(), SilentIO(answers=[(False, None)])
        outcome, _ = replay([PRESS_SEND], io, ax, Log())
        self.assertEqual((outcome, ax.pressed, len(io.asked)), ("rejected", [], 1))

    def test_replay_fails_when_element_is_gone(self):
        step = {**PRESS_COMPOSE, "target": {"app": "Mail", "label": "Archive"}}
        outcome, msg = replay([step], SilentIO(), FakeAX(), Log())
        self.assertEqual(outcome, "failed")
        self.assertIn("Archive", msg)


if __name__ == "__main__":
    unittest.main()
