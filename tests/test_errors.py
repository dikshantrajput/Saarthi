"""Plain-language error messages, built from the SDK's real exception classes."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

import httpx2 as httpx  # the HTTP library this OpenAI SDK version uses
import openai

from saarthi import errors, pipeline
from saarthi.errors import friendly


def status_error(cls, code, message="boom"):
    req = httpx.Request("POST", "https://api.openai.com/v1/responses")
    return cls(message, response=httpx.Response(code, request=req), body=None)


class FriendlyMessages(unittest.TestCase):
    def test_api_errors(self):
        req = httpx.Request("POST", "https://api.openai.com/v1/responses")
        cases = [
            (status_error(openai.AuthenticationError, 401), "rejected the API key"),
            (status_error(openai.NotFoundError, 404), "doesn't know the model 'gpt-x'"),
            (status_error(openai.RateLimitError, 429, "You exceeded your current quota"), "out of credits"),
            (status_error(openai.RateLimitError, 429, "Rate limit reached"), "rate limit"),
            (status_error(openai.RateLimitError, 429, "Rate limit reached for m in organization org-x on tokens "
                          "per day (TPD): Limit 2000000. Please try again in 14m2.5s."),
             "on tokens per day. It resets in about 14m2.5s"),
            (status_error(openai.RateLimitError, 429, "You have hit your usage cap for org-Ab12 this month."),
             "OpenAI says: You have hit your usage cap for <id> this month."),
            (status_error(openai.InternalServerError, 500), "server problem"),
            (openai.APIConnectionError(request=req), "Can't reach OpenAI"),
            (openai.APITimeoutError(request=req), "didn't answer within"),
            (openai.OpenAIError("The api_key client option must be set"), "No OpenAI API key found"),
        ]
        for exc, expected in cases:
            self.assertIn(expected, friendly(exc, "gpt-x"), type(exc).__name__)
        self.assertTrue(errors.is_api_error(cases[0][0]))
        self.assertEqual(friendly(ValueError("x")), "ValueError: x")


class PipelineStopsOnApiErrors(unittest.TestCase):
    def test_planner_api_error_does_not_fall_through_to_screen(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        args = NS(runs_dir=Path(tmp.name), screen_only=False, no_rules=True, no_recipes=True, no_screen=False,
                  dry_run=False, model="gpt-x", effort="low", screen="openai", claude_model="c",
                  screen_effort=None, width=1280)
        said = []
        io = NS(say=said.append, ask_verdict=lambda: "", auto=True)
        with mock.patch("saarthi.pipeline.screen_locked", return_value=False), \
             mock.patch("saarthi.keyboard.require_accessibility"), \
             mock.patch("saarthi.accessibility.AX"), \
             mock.patch("saarthi.recipes.RecipeBook"), \
             mock.patch("saarthi.pipeline.RunLog") as runlog, \
             mock.patch("saarthi.planner.run_planner",
                        side_effect=status_error(openai.AuthenticationError, 401)), \
             mock.patch("saarthi.screen_openai.run_screen_openai") as screen:
            runlog.return_value.dir = "runs/x"
            summary = pipeline.run_task("do something", args, io)
        screen.assert_not_called()
        self.assertEqual(summary["outcome"], "error")
        self.assertIn("rejected the API key", summary["final_text"])



class NoVerdictByDefault(unittest.TestCase):
    def run_once(self, review, verdict="y"):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        args = NS(runs_dir=Path(tmp.name), screen_only=False, no_rules=True, no_recipes=False, no_screen=True,
                  dry_run=False, model="gpt-x", effort="low", screen="openai", claude_model="c",
                  screen_effort=None, width=1280, review=review)
        asked = []
        io = NS(say=lambda t: None, ask_verdict=lambda: asked.append(1) or verdict, auto=True)
        steps = [dict(tool="run_applescript", args={"script": "set volume output volume 50"})]
        with mock.patch("saarthi.pipeline.screen_locked", return_value=False), \
             mock.patch("saarthi.keyboard.require_accessibility"), \
             mock.patch("saarthi.accessibility.AX"), \
             mock.patch("saarthi.pipeline.RunLog") as runlog, \
             mock.patch("saarthi.planner.run_planner", return_value=("finished", "ok", dict(steps=steps))):
            runlog.return_value.dir = "runs/x"
            pipeline.run_task("volume half", args, io)
        from saarthi.recipes import RecipeBook
        return asked, RecipeBook(Path(tmp.name) / "recipes.json").get("volume half")

    def test_finished_run_saves_recipe_without_asking(self):
        asked, recipe = self.run_once(review=False)
        self.assertEqual(asked, [])
        self.assertTrue(recipe)

    def test_review_asks_and_respects_no(self):
        asked, recipe = self.run_once(review=True, verdict="n")
        self.assertEqual(asked, [1])
        self.assertFalse(recipe)


if __name__ == "__main__":
    unittest.main()
