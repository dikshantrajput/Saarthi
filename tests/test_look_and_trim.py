"""The planner's history trimming, look / click_at, and the look budget, with a fake model."""
import unittest
from types import SimpleNamespace as NS
from unittest import mock

from fakes import ARGS, FakeAX, FakeClient, Log, SilentIO, call

from saarthi import planner
from saarthi.errors import AXPermissionError
from saarthi.look import MAX_LOOKS, NO_LOOK_YET, Looker, Shot
from saarthi.screen import fit, shot_to_points


def latest(request) -> list:
    items = request["input"]
    last_model = max((i for i, it in enumerate(items) if not isinstance(it, dict)), default=-1)
    return items[last_model + 1:]


class BigAX(FakeAX):
    """read_text and get_ui return long, distinct outputs."""
    def __init__(self):
        super().__init__()
        self.n = 0

    def read_text(self, app, max_chars=4000, skip_apps=()):
        self.n += 1
        return (f"READ{self.n} " + "x" * 5000)[:max_chars]

    def snapshot(self, app, query, limit=150):
        self.n += 1
        return f"UI{self.n} App: Mail\n[1] button 'Compose'\n" + "[9] text 'filler'\n" * 100


class FakeLooker(Looker):
    """A Retina laptop: the window is 1512x982 points at (0, 0), captured at 3024x1964 pixels."""
    def __init__(self, region=(0, 0, 1512, 982)):
        super().__init__(1280)
        self.region, self.clicked, self.taken = region, [], 0

    def take(self, ax, app):
        self.taken += 1
        self.last = Shot("aW1n", fit(self.region[2], self.region[3], self.long_edge), self.region, app or "Chrome")
        return self.last

    def click(self, x, y):
        if self.last is None:
            raise ValueError(NO_LOOK_YET)
        p = self.last.to_points(x, y)
        self.clicked.append(p)
        return p


@mock.patch("saarthi.planner.time.sleep", lambda s: None)
@mock.patch("saarthi.planner.fx.status", lambda *a, **k: None)
@mock.patch("saarthi.errors.screen_recording_allowed", lambda: True)
class Planner(unittest.TestCase):
    def run_planner(self, replies, ax=None, looker=None, log=None):
        client = FakeClient(replies)
        result = planner.run_planner("t", ARGS, log or Log(), io=SilentIO(), client=client, ax=ax or BigAX(),
                                     looker=looker or FakeLooker())
        return result, client

    def test_older_reads_are_trimmed_and_the_newest_stays_whole(self):
        (_, _, stats), client = self.run_planner([
            [call("read_text", 1, app=None, max_chars=None)],
            [call("read_text", 2, app=None, max_chars=None)],
            [call("press", 3, id=1)],
            [call("done", 4, summary="x")],
        ])
        req = client.requests[3]["input"]
        outs = [i["output"] for i in req if isinstance(i, dict) and i.get("type") == "function_call_output"]
        reads = [o for o in outs if o.startswith("READ")]
        self.assertEqual(len(reads), 2)
        self.assertTrue(reads[0].endswith(planner.TRIMMED))
        self.assertLessEqual(len(reads[0]), planner.TRIM_KEEP + len(planner.TRIMMED))
        self.assertEqual(len(reads[1]), 4000)                     # newest: whole (and the 4000 default)
        # the first UI list (task message) is older than the one attached after the press: trimmed
        self.assertTrue(req[1]["content"].endswith(planner.TRIMMED))
        self.assertEqual(req[0]["content"], "t")                  # the task itself is never trimmed

    def test_the_server_is_not_asked_to_remember(self):
        _, client = self.run_planner([[call("read_text", 1, app=None, max_chars=None)], [call("done", 2, summary="x")]])
        self.assertNotIn("previous_response_id", client.requests[1])
        # the model's own call goes back in, followed by its output
        names = [getattr(i, "name", None) for i in client.requests[1]["input"]]
        self.assertIn("read_text", names)

    def test_trim_history_never_changes_the_original(self):
        hist = [{"role": "user", "content": "t"}, {"role": "user", "content": "y" * 2000},
                {"type": "function_call_output", "call_id": "a", "output": "z" * 2000},
                {"type": "function_call_output", "call_id": "b", "output": "w" * 2000}]
        sent = planner.trim_history(hist, {1: "ui", 2: "read", 3: "read"}, turn_start=4)
        self.assertEqual(len(hist[2]["output"]), 2000)
        self.assertEqual(sent[1]["content"], hist[1]["content"])  # newest UI list: whole
        self.assertTrue(sent[2]["output"].endswith(planner.TRIMMED))
        self.assertEqual(sent[3]["output"], hist[3]["output"])

    def test_look_sends_the_image_then_click_at_maps_retina_points(self):
        looker = FakeLooker()
        log = Log()
        log.shots = []
        log.screenshot = log.shots.append
        log.mark = lambda *a: None
        (outcome, _, stats), client = self.run_planner([
            [call("look", 1, question="where is the canvas button?", app=None)],
            [call("click_at", 2, x=640, y=415, intent="Click the brush tool"), call("done", 3, summary="x")],
        ], looker=looker, log=log)
        out = latest(client.requests[1])[0]["output"]
        self.assertEqual([o["type"] for o in out], ["input_text", "input_image"])
        self.assertTrue(out[1]["image_url"].startswith("data:image/jpeg;base64,"))
        self.assertIn("1280x831", out[0]["text"])
        # 1512 points shown as 1280 pixels: (640, 415) -> (756, 490.3) points, not Retina pixels
        (px, py), = looker.clicked
        self.assertAlmostEqual(px, 756.0, places=1)
        self.assertAlmostEqual(py, 415 * 982 / 831, places=1)
        self.assertEqual((outcome, stats["looks"], stats["clicks_at"], log.shots), ("finished", 1, 1, ["aW1n"]))

    def test_click_at_on_a_second_display(self):
        looker = FakeLooker(region=(-1920, 100, 1920, 1080))   # left of the main display
        self.run_planner([[call("look", 1, question="q", app=None)],
                          [call("click_at", 2, x=0, y=0, intent="i"), call("click_at", 3, x=1279, y=719, intent="i"),
                           call("done", 4, summary="x")]], looker=looker)
        (x0, y0), (x1, y1) = looker.clicked
        self.assertEqual((x0, y0), (-1920, 100))
        self.assertAlmostEqual(x1, -1920 + 1279 * 1.5)
        self.assertAlmostEqual(y1, 100 + 719 * 1.5)

    def test_older_screenshots_are_not_resent(self):
        _, client = self.run_planner([[call("look", 1, question="q", app=None)],
                                      [call("read_text", 2, app=None, max_chars=None)],
                                      [call("done", 3, summary="x")]])
        outs = [i["output"] for i in client.requests[2]["input"]
                if isinstance(i, dict) and i.get("type") == "function_call_output"]
        self.assertTrue(outs[0].startswith(planner.IMAGE_GONE))

    def test_look_budget(self):
        looker = FakeLooker()
        replies = [[call("look", i, question="q", app=None)] for i in range(MAX_LOOKS + 1)]
        (_, _, stats), client = self.run_planner(replies + [[call("done", 99, summary="x")]], looker=looker)
        self.assertEqual((looker.taken, stats["looks"]), (MAX_LOOKS, MAX_LOOKS))
        last = latest(client.requests[MAX_LOOKS + 1])[0]["output"]
        self.assertIn("No looks left", last)

    def test_click_at_needs_a_look_first(self):
        (_, _, stats), client = self.run_planner([[call("click_at", 1, x=1, y=1, intent="i")],
                                                  [call("done", 2, summary="x")]])
        self.assertIn(NO_LOOK_YET, latest(client.requests[1])[0]["output"])
        self.assertEqual(stats["clicks_at"], 0)

    def test_risky_click_at_asks_even_in_auto(self):
        io = SilentIO(answers=[(False, None)])
        looker = FakeLooker()
        client = FakeClient([[call("look", 1, question="q", app=None)],
                             [call("click_at", 2, x=5, y=5, intent="Click Send"), call("done", 3, summary="sent")]])
        outcome, _, _ = planner.run_planner("t", ARGS, Log(), io=io, client=client, ax=BigAX(), looker=looker)
        self.assertEqual((outcome, looker.clicked, len(io.asked)), ("rejected", [], 1))

    def test_look_and_click_at_are_offered_and_described(self):
        _, client = self.run_planner([[call("done", 1, summary="x")]])
        tools = {t["name"] for t in client.requests[0]["tools"]}
        self.assertTrue({"look", "click_at", "use_screen"} <= tools)
        prompt = client.requests[0]["instructions"]
        self.assertIn("At most 3 looks", prompt)
        self.assertIn("never press Send", prompt)
        self.assertIn("focus: [1] textarea 'Message Body'", prompt)

    def test_a_lost_permission_stops_the_planner_with_the_message(self):
        ax = BigAX()
        def boom(*a, **k):
            raise AXPermissionError()
        ax.read_text = boom
        with self.assertRaises(AXPermissionError):
            self.run_planner([[call("read_text", 1, app=None, max_chars=None)]], ax=ax)


class Mapping(unittest.TestCase):
    def test_screen_route_mapping_is_the_same_function(self):
        from saarthi.screen import Screen
        s = Screen.__new__(Screen)
        s.logical_w, s.logical_h, s.shot_w, s.shot_h = 1512, 982, 1280, 831
        self.assertEqual(s.to_logical([640, 415]), shot_to_points([640, 415], (1280, 831), (0, 0, 1512, 982)))

    def test_points_are_clamped_to_the_image(self):
        self.assertEqual(shot_to_points([-5, 99999], (100, 50), (10, 20, 200, 100)), (10, 20 + 49 * 2))

    def test_fit(self):
        self.assertEqual(fit(1512, 982, 1280), (1280, 831))
        self.assertEqual(fit(800, 600, 1280), (800, 600))    # never scaled up


class FakeShot(unittest.TestCase):
    def test_shot_maps_a_window_not_the_screen(self):
        shot = Shot("", (640, 400), (100, 50, 1280, 800), "Chrome")
        self.assertEqual(shot.to_points(320, 200), (740, 450))


class RecipeSafety(unittest.TestCase):
    def test_a_run_with_click_at_is_not_saved_as_a_recipe(self):
        from saarthi import pipeline
        self.assertTrue(hasattr(pipeline, "replayable"))
        self.assertFalse(pipeline.replayable(NS(**{"clicks_at": 1}).__dict__))
        self.assertTrue(pipeline.replayable({"clicks_at": 0}))


if __name__ == "__main__":
    unittest.main()
