"""get_ui on a fake accessibility tree: the page first, deep elements, the focus line, stale
elements found again, and honest permission errors."""
import unittest
from unittest import mock

from fake_ax import Node, gmail, make_ax, nest

from saarthi import accessibility
from saarthi.accessibility import AX_API_DISABLED, AX_CANNOT_COMPLETE
from saarthi.errors import AXPermissionError, FatalError, friendly


@mock.patch("saarthi.accessibility.time.sleep", lambda s: None)
@mock.patch("saarthi.accessibility.fx", mock.Mock())
class Snapshot(unittest.TestCase):
    def test_deep_reply_box_is_found_by_query(self):
        g = gmail(depth=45)
        ax, _, _ = make_ax(window=g["win"])
        out = ax.snapshot(None, "Message Body")
        self.assertIn("textarea 'Message Body'", out)
        self.assertIn("(1 elements matching 'Message Body')", out)
        self.assertNotIn("partial", out)

    def test_focus_line_comes_first_with_an_id(self):
        g = gmail(depth=45)
        ax, _, _ = make_ax(window=g["win"], focus=g["box"])
        out = ax.snapshot(None, None)
        lines = out.splitlines()
        self.assertEqual(lines[1], "focus: [1] textarea 'Message Body'")
        self.assertIs(ax.cache[1][0], g["box"])
        self.assertEqual(out.count("Message Body"), 1)      # not listed twice

    def test_focus_line_is_shown_even_with_a_query_that_misses_it(self):
        g = gmail()
        ax, _, _ = make_ax(window=g["win"], focus=g["box"])
        out = ax.snapshot(None, "Reply")
        self.assertIn("focus: [1] textarea 'Message Body'", out)
        self.assertIn("[2] button 'Reply'", out)

    def test_no_focus(self):
        ax, _, _ = make_ax(window=gmail()["win"])
        self.assertIn("\nfocus: none\n", ax.snapshot(None, None))

    def test_page_first_and_browser_frame_hidden_when_the_page_matched(self):
        ax, _, _ = make_ax(window=gmail()["win"])
        out = ax.snapshot(None, None)
        self.assertIn("row 'Building AI agents with Angie Jones'", out)
        self.assertNotIn("Reload", out)
        self.assertNotIn("Address and search bar", out)

    def test_browser_frame_listed_when_nothing_in_the_page_matched(self):
        ax, _, _ = make_ax(window=gmail()["win"])
        out = ax.snapshot(None, "address")
        self.assertIn("browser controls (outside the page):", out)
        self.assertIn("textfield 'Address and search bar'", out)

    def test_old_breadth_first_walk_would_have_missed_it(self):
        # the old walk stopped at depth 30 from the window
        g = gmail(depth=45)
        ax, _, _ = make_ax(window=g["win"])
        found = ax._walk([g["win"]], "message body", 10, accessibility._Budget(6000, 4), 30)
        self.assertEqual(found, [])

    def test_native_apps_walk_the_whole_window(self):
        win = Node("AXWindow", [Node("AXButton", AXTitle="New Note"), nest(5, Node("AXTextArea", AXDescription="Body"))])
        ax, _, _ = make_ax(name="Notes", window=win)
        out = ax.snapshot(None, None)
        self.assertIn("button 'New Note'", out)
        self.assertIn("textarea 'Body'", out)
        self.assertNotIn("browser controls", out)

    def test_partial_list_is_said(self):
        g = gmail(depth=45)
        ax, _, _ = make_ax(window=g["win"])
        with mock.patch.object(accessibility, "NODE_BUDGET", 20):
            out = ax.snapshot(None, "Message Body")
        self.assertIn("(partial list", out)

    def test_a_password_value_is_never_read(self):
        pw = Node("AXTextField", AXDescription="Password", AXSubrole="AXSecureTextField", AXValue="hunter2")
        ax, _, _ = make_ax(name="Notes", window=Node("AXWindow", [pw]), focus=pw)
        out = ax.snapshot(None, None)
        self.assertNotIn("hunter2", out)
        self.assertIn("(password field)", out)


@mock.patch("saarthi.accessibility.time.sleep", lambda s: None)
@mock.patch("saarthi.accessibility.fx", mock.Mock())
class StaleElements(unittest.TestCase):
    def test_press_finds_a_re_rendered_row_again_by_name(self):
        g = gmail()
        ax, fas, _ = make_ax(window=g["win"])
        ax.snapshot(None, "Building AI agents")
        i = next(i for i, (_, lab) in ax.cache.items() if "Building" in lab)
        # Gmail re-renders the inbox: the old row is gone, an identical new one takes its place
        g["row"].alive = False
        new_row = Node("AXRow", AXDescription="Building AI agents with Angie Jones")
        g["page"].attrs["AXChildren"][0] = new_row
        out = ax.press(i)
        self.assertIn("found it again by its name", out)
        self.assertEqual(fas.pressed, [new_row])

    def test_two_matches_is_still_an_error(self):
        g = gmail()
        ax, fas, _ = make_ax(window=g["win"])
        ax.snapshot(None, "Building AI agents")
        g["row"].alive = False
        twin = lambda: Node("AXRow", AXDescription="Building AI agents with Angie Jones")  # noqa: E731
        g["page"].attrs["AXChildren"][0:1] = [twin(), twin()]
        with self.assertRaisesRegex(ValueError, "is gone"):
            ax.press(1)
        self.assertEqual(fas.pressed, [])

    def test_gone_for_good_is_an_error(self):
        g = gmail()
        ax, _, _ = make_ax(window=g["win"])
        ax.snapshot(None, "Building AI agents")
        g["row"].alive = False
        g["page"].attrs["AXChildren"].pop(0)
        with self.assertRaisesRegex(ValueError, "is gone"):
            ax.press(1)


@mock.patch("saarthi.accessibility.time.sleep", lambda s: None)
class Permission(unittest.TestCase):
    def test_api_disabled_is_a_permission_error_not_no_window(self):
        ax, fas, _ = make_ax(window=gmail()["win"])
        fas.errors[(1, "AXFocusedWindow")] = AX_API_DISABLED
        fas.errors[(1, "AXWindows")] = AX_API_DISABLED
        with self.assertRaises(AXPermissionError) as cm:
            ax.snapshot(None, None)
        msg = friendly(cm.exception)
        self.assertIn("Accessibility permission", msg)
        self.assertIn("re-add", msg.lower())
        self.assertNotIn("no open window", msg)
        self.assertIsInstance(cm.exception, FatalError)

    def test_in_app_message_names_saarthi(self):
        with mock.patch.dict("os.environ", {"SAARTHI_APP": "1"}):
            msg = str(AXPermissionError())
        self.assertTrue(msg.startswith("Saarthi lost Accessibility permission"))

    def test_cannot_complete_everywhere_is_a_stale_permission(self):
        ax, fas, _ = make_ax(window=gmail()["win"], finder_err=AX_CANNOT_COMPLETE)
        fas.errors[(1, "AXFocusedWindow")] = AX_CANNOT_COMPLETE
        fas.errors[(1, "AXWindows")] = AX_CANNOT_COMPLETE
        with self.assertRaises(AXPermissionError):
            ax.snapshot(None, None)

    def test_one_busy_app_is_not_a_permission_problem(self):
        ax, fas, _ = make_ax(window=gmail()["win"])
        fas.errors[(1, "AXFocusedWindow")] = AX_CANNOT_COMPLETE
        fas.errors[(1, "AXWindows")] = AX_CANNOT_COMPLETE
        with self.assertRaisesRegex(ValueError, "isn't answering"):
            ax.snapshot(None, None)

    def test_only_zero_windows_is_no_open_window(self):
        ax, _, _ = make_ax(window=None)
        self.assertEqual(ax.snapshot(None, None), "Google Chrome has no open window.")
        self.assertEqual(ax.read_text(None).strip(), "Google Chrome has no open window.")

    def test_startup_probe(self):
        ax, fas, _ = make_ax(window=gmail()["win"])
        self.assertTrue(ax.probe_front())
        fas.errors[(1, "AXWindows")] = AX_API_DISABLED
        self.assertFalse(ax.probe_front())

    def test_require_accessibility_exits_with_the_stale_message(self):
        from saarthi import keyboard
        with mock.patch.object(keyboard, "accessibility_trusted", lambda: True), \
                mock.patch.object(keyboard, "accessibility_works", lambda: False), \
                mock.patch.dict("os.environ", {"SAARTHI_APP": "1"}):
            with self.assertRaises(SystemExit) as cm:
                keyboard.require_accessibility()
        self.assertIn("Saarthi lost Accessibility permission", str(cm.exception))
        from saarthi.errors import explain
        problem, fix = explain("error", str(cm.exception))   # what the Mac app and the phone show
        self.assertTrue(problem.startswith("Saarthi lost Accessibility permission"))
        self.assertIn("System Settings", fix)


if __name__ == "__main__":
    unittest.main()
