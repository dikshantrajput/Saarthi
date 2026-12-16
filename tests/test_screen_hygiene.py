"""The screen route (still the last resort): sane scrolls, and no typing the same reply twice."""
import sys
import unittest
from types import SimpleNamespace as NS
from unittest import mock

from saarthi import screen
from saarthi.screen import ALREADY_TYPED, already_typed, clamp_scroll

REPLY = "Hi Gergely,\n\nThanks for sharing this conversation with Angie.\n\nBest"


class Clamp(unittest.TestCase):
    def test_the_runs_wild_scroll_is_clamped_to_a_few_screens(self):
        self.assertEqual(clamp_scroll(-29756, 831), -3 * 831)
        self.assertEqual(clamp_scroll(29831, 831), 3 * 831)
        self.assertEqual(clamp_scroll(650, 831), 650)

    def test_openai_driver_scrolls_at_most_a_few_screens(self):
        from saarthi.screen_openai import MacDriver
        pg = mock.Mock()
        scr = NS(shot_w=1280, shot_h=831, to_logical=lambda xy: (0, 0))
        with mock.patch.dict(sys.modules, {"pyautogui": pg}), mock.patch("saarthi.screen_openai.fx", mock.Mock()):
            MacDriver(scr, mock.Mock(), 0).scroll(NS(x=1, y=1, scroll_x=0, scroll_y=-29756, keys=None))
        pg.scroll.assert_called_once_with(round(3 * 831 / 10))

    def test_claude_scroll_amount_is_capped(self):
        from saarthi import screen_claude
        pg = mock.Mock()
        with mock.patch.dict(sys.modules, {"pyautogui": pg}), mock.patch("saarthi.screen_claude.fx", mock.Mock()):
            screen_claude.execute("scroll", {"scroll_direction": "down", "scroll_amount": 500}, NS(), 0)
        pg.scroll.assert_called_once_with(-screen_claude.MAX_SCROLL_CLICKS * 5)


class Retype(unittest.TestCase):
    def test_text_already_in_the_box_is_not_typed_again(self):
        self.assertTrue(already_typed(REPLY, "Hi Gergely, Thanks for sharing this conversation with Angie. Best"))

    def test_a_selection_means_replace_so_it_types(self):
        # the run pressed cmd+a and typed again: skipping would let the next piece wipe the reply
        self.assertFalse(already_typed(REPLY, REPLY, selected=REPLY))

    def test_short_or_new_or_unreadable_text_types(self):
        self.assertFalse(already_typed("ok", "ok"))
        self.assertFalse(already_typed(REPLY, ""))
        self.assertFalse(already_typed(REPLY, None))

    def test_claude_type_skips_and_says_so(self):
        from saarthi import screen_claude
        typed = []
        with mock.patch.object(screen_claude, "skip_retype", lambda t: True), \
                mock.patch.object(screen_claude, "type_text", typed.append), \
                mock.patch.dict(sys.modules, {"pyautogui": mock.Mock()}):
            out = screen_claude.execute("type", {"text": REPLY}, NS(), 0)
        self.assertEqual((out, typed), (ALREADY_TYPED, []))

    def test_openai_type_skips(self):
        from saarthi.screen_openai import MacDriver
        typed, log = [], mock.Mock()
        with mock.patch("saarthi.screen_openai.skip_retype", lambda t: True), \
                mock.patch("saarthi.screen_openai.type_text", typed.append):
            MacDriver(NS(), log, 0).type(NS(text=REPLY))
        self.assertEqual(typed, [])
        log.action.assert_called_once()

    def test_skip_retype_is_false_when_accessibility_fails(self):
        with mock.patch("saarthi.accessibility.AX", side_effect=RuntimeError("no AX")):
            self.assertFalse(screen.skip_retype(REPLY))


if __name__ == "__main__":
    unittest.main()
