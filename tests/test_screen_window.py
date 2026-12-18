"""The screen route starts a fresh chain every few steps so earlier screenshots aren't billed again."""

import unittest

from saarthi import screen_openai


class FreshStart(unittest.TestCase):
    def test_finds_the_latest_screenshot(self):
        outs = [{"type": "computer_call_output", "output": {"type": "computer_screenshot", "image_url": "data:a"}},
                {"type": "computer_call_output", "output": {"type": "computer_screenshot", "image_url": "data:b"}}]
        self.assertEqual(screen_openai._screenshot_url(outs), "data:b")
        self.assertIsNone(screen_openai._screenshot_url([{"output": {}}]))

    def test_new_chain_has_task_progress_and_screen(self):
        msg = screen_openai.fresh_start("Draft a Product Hunt listing", ["Signed in", "Signed in"], 14, "data:x",
                                        ["click Name field", "type 'Saarthi'"])
        content = msg[0]["content"]
        self.assertIn("Draft a Product Hunt listing", content[0]["text"])
        self.assertIn("14 actions", content[0]["text"])
        self.assertIn("Signed in", content[0]["text"])
        self.assertEqual(content[0]["text"].count("Signed in"), 1)
        self.assertIn("type 'Saarthi'", content[0]["text"])
        self.assertEqual(content[1], {"type": "input_image", "image_url": "data:x"})

    def test_window_default(self):
        self.assertEqual(screen_openai.WINDOW, 10)
