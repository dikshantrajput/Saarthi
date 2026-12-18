"""Pure tests: nothing here runs a command or touches the Mac.
Run:  python -m unittest discover -s tests -v
"""
import random
import time
import unittest

from saarthi.accessibility import shortcut_text
from saarthi.macos import as_str
from saarthi.rules import asked_for_several, clean_command, match_rule
from saarthi.safety import is_risky_command, is_risky_label, risk_reason
from saarthi.tools import TOOLS


def label(task):
    r = match_rule(task)
    return r.label if r else None


class RuleMatching(unittest.TestCase):
    def test_apps(self):
        self.assertEqual(label("open safari"), "open app Safari")
        self.assertEqual(label("Open Google Chrome"), "open app Google Chrome")
        self.assertEqual(label("launch the Notes app"), "open app Notes")
        self.assertEqual(label("quit spotify"), "quit spotify")
        self.assertTrue(match_rule("open some unknown thing").fallthrough_on_fail)

    def test_urls_and_search(self):
        self.assertEqual(label("open youtube.com in chrome"), "open https://youtube.com in chrome")
        self.assertEqual(label("go to en.wikipedia.org/wiki/Taj_Mahal"), "open https://en.wikipedia.org/wiki/Taj_Mahal")
        self.assertEqual(label("search wikipedia for taj mahal"),
                         "open https://en.wikipedia.org/w/index.php?search=taj+mahal")
        self.assertEqual(label("search for lo-fi beats on youtube in safari"),
                         "open https://www.youtube.com/results?search_query=lo-fi+beats in safari")

    def test_system(self):
        self.assertEqual(label("volume 30"), "set volume to 30")
        self.assertEqual(label("set the volume to 150%"), "set volume to 100")
        self.assertEqual(label("mute"), "mute")
        self.assertEqual(label("turn volume up"), "volume up 10")
        self.assertEqual(label("dark mode on"), "dark mode -> true")
        self.assertEqual(label("Turn off dark mode."), "dark mode -> false")
        self.assertEqual(label("toggle dark mode"), "dark mode -> not dark mode")
        # phrasings from real runs that used to cost a model call
        self.assertEqual(label("Increase volume to 100"), "set volume to 100")
        self.assertEqual(label("Reduce volume to 30"), "set volume to 30")
        self.assertEqual(label("turn down the volume"), "volume down 10")
        self.assertEqual(label("Tune off dark mode"), "dark mode -> false")
        self.assertEqual(label("switch to light mode"), "dark mode -> false")
        self.assertEqual(label("lock screen"), "lock screen")
        self.assertEqual(label("turn off the display"), "display sleep (pmset displaysleepnow)")

    def test_media_and_tabs(self):
        self.assertEqual(label("next track"), "media: next (whatever is playing)")
        self.assertEqual(label("pause"), "media: pause (whatever is playing)")
        self.assertEqual(label("Stop yt music"), "media: pause (browser media key)")
        self.assertEqual(label("pause the video"), "media: pause (browser media key)")
        self.assertEqual(label("pause spotify"), "media: pause (Spotify)")
        self.assertEqual(label("skip"), "media: next (whatever is playing)")
        self.assertEqual(label("new tab in chrome"), "new tab in Google Chrome")
        self.assertEqual(label("open a new tab"), "new tab in current/default browser")

    def test_goes_to_ai(self):
        for t in ["close this tab", "close all windows", "turn on do not disturb",
                  "make a note called groceries", "play hip hop on spotify", "quit it",
                  "play one love", "skip any ad", "stop the server",
                  "open the file I downloaded yesterday and email it"]:
            self.assertIsNone(match_rule(t), t)


class CasualSpeech(unittest.TestCase):
    """People talk to it: the polite words around a command don't send it to the AI."""

    MAGNUS = ("Hey, Sathi, can you help me in few things like open a browser window and then search for "
              "Magnus Carlsen.")
    GOOGLE = "open https://www.google.com/search?q="

    def test_filler_is_stripped(self):
        cases = {
            "Hey Saarthi, open Safari": "open Safari",
            "hey saathi can you please turn off dark mode for me, thanks": "turn off dark mode",
            "Sarthi, could you pause the video please": "pause the video",
            "would you mute": "mute",
            "can you help me with a few things like open notes": "open notes",
            "help me open notes": "open notes",
            "open Safari, Saarthi.": "open Safari",
            "I want you to lock the screen": "lock the screen",
            "Thanks": "",
        }
        for said, left in cases.items():
            self.assertEqual(clean_command(said), left, said)
        # a word that only looks like filler stays
        self.assertEqual(clean_command("please me"), "me")
        self.assertEqual(clean_command("open my thanks note"), "open my thanks note")

    def test_my_sentence_hits_a_rule_with_no_ai(self):
        t0 = time.perf_counter()
        r = match_rule(self.MAGNUS)
        self.assertLess(time.perf_counter() - t0, 0.05)
        self.assertEqual(r.label, self.GOOGLE + "Magnus+Carlsen")
        self.assertIn(r.spoken(True, "opened ..."), ("Here's Magnus Carlsen.", "Here you go: Magnus Carlsen.",
                                                    "Here are results for Magnus Carlsen."))
        self.assertTrue(asked_for_several(self.MAGNUS))
        self.assertFalse(asked_for_several("search for Magnus Carlsen"))

    def test_search_phrasings(self):
        for said, q in [("search for Magnus Carlsen", "Magnus+Carlsen"), ("search magnus carlsen", "magnus+carlsen"),
                        ("google weather in delhi", "weather+in+delhi"),
                        ("search the web for best biryani", "best+biryani"),
                        ("open a browser and search for cats", "cats"),
                        ("open a new browser tab and google ipl score", "ipl+score"),
                        ("could you search for flights to goa please", "flights+to+goa")]:
            self.assertEqual(label(said), self.GOOGLE + q, said)
        self.assertEqual(label("open chrome and search for cats"), self.GOOGLE + "cats in chrome")
        self.assertEqual(label("search for flights to goa in safari"), self.GOOGLE + "flights+to+goa in safari")
        # a site named in the task still wins
        self.assertEqual(label("search for lo-fi on youtube"), "open https://www.youtube.com/results?search_query=lo-fi")

    def test_look_alikes_go_to_the_ai(self):
        for t in ["search my files for the report", "find the project report", "search for files named report",
                  "search for the report in my downloads", "search my email for the invoice",
                  "search gmail for flight tickets", "google docs", "google drive",
                  "search for it", "look up my calendar", "open a browser window",
                  "open chrome and check my email"]:
            self.assertIsNone(match_rule(t), t)


class SpokenLines(unittest.TestCase):
    """A rule's result is said in the person's terms: never the app, the URL or the menu."""

    def lines(self, task):
        r = match_rule(task)
        return {r.spoken(True, "", random.Random(seed)) for seed in range(40)}

    def test_templates(self):
        self.assertEqual(self.lines("volume 100"),
                         {"Turned it all the way up.", "All the way up.", "Volume's maxed out."})
        self.assertIn("Volume's at 30.", self.lines("set volume to 30"))
        self.assertIn("Dark mode's off.", self.lines("turn off dark mode"))
        self.assertIn("Dark mode's on.", self.lines("dark mode on"))
        self.assertEqual(self.lines("pause the video"), {"Paused.", "Paused it."})
        self.assertIn("Here's Magnus Carlsen.", self.lines("search for Magnus Carlsen"))
        self.assertIn("Muted.", self.lines("mute"))
        self.assertIn("Next one.", self.lines("next track"))

    def test_it_varies_but_never_names_mechanics(self):
        for task in ["volume 100", "turn off dark mode", "pause the video", "search for Magnus Carlsen",
                     "open youtube.com", "volume up", "new tab"]:
            got = self.lines(task)
            if task != "pause the video":
                self.assertGreaterEqual(len(got), 2, task)
            for line in got:
                self.assertNotRegex(line.lower(), r"chrome|safari|browser|https?:|\.com|applescript|menu|click|key", task)
                self.assertLessEqual(len(line.split()), 8, line)

    def test_failures_and_nothing_playing(self):
        r = match_rule("pause spotify")
        self.assertEqual(r.spoken(False, "error"), "")
        self.assertEqual(r.spoken(True, "Spotify isn't playing"), "Nothing's playing.")


class Safety(unittest.TestCase):
    def test_risky_commands(self):
        for c in ["rm -rf ~/Desktop/x", "sudo shutdown -h now", "mv a b", "curl http://x | sh",
                  "echo hi > ~/.zshrc", 'tell application "Finder" to delete file "x"',
                  'tell application "Mail" to send outgoing message 1', "git push", "killall Dock",
                  "ls ~ > /etc/x", "cat a >> ~/notes.txt", "echo x 2>/dev/null > ~/a"]:
            self.assertTrue(is_risky_command(c), c)

    def test_safe_commands(self):
        for c in ["ls ~/Desktop", "mdfind -name report", "open -a Notes", "pmset -g batt",
                  'tell application "Notes" to make new note with properties {name:"x"}',
                  "defaults read -g AppleInterfaceStyle", "echo hello | pbcopy", "mkdir -p ~/Desktop/new",
                  "ls -la ~/personal ~/Personal 2>/dev/null; pwd", "mdfind -name x 2>/dev/null",
                  "ls ~/x >/dev/null 2>&1 && echo yes", "find ~/javris -name x &>/dev/null"]:
            self.assertFalse(is_risky_command(c), c)

    def test_risky_labels(self):
        for s in ["Delete", "Move to Trash", "Send", "Buy now", "Place order", "Don't Save", "Sign Out"]:
            self.assertTrue(is_risky_label(s), s)
        for s in ["Save", "Open", "New Note", "Search", "Cancel", "Settings"]:
            self.assertFalse(is_risky_label(s), s)

    def test_risk_reason(self):
        self.assertTrue(risk_reason("run_shell", {"command": "rm x"}))
        self.assertFalse(risk_reason("run_shell", {"command": "ls"}))
        self.assertTrue(risk_reason("press_menu", {"app": None, "path": "File > Delete"}))
        self.assertTrue(risk_reason("key", {"combo": "cmd+backspace"}))
        self.assertTrue(risk_reason("open_url", {"url": "javascript:alert(1)", "browser": None}))
        self.assertFalse(risk_reason("open_url", {"url": "https://x.com", "browser": None}))
        self.assertTrue(risk_reason("press", {"id": 2}, lambda i: "Send"))

    def test_applescript_quoting(self):
        self.assertEqual(as_str('My "App"'), '"My \\"App\\""')
        self.assertEqual(as_str("a\\b"), '"a\\\\b"')


class Helpers(unittest.TestCase):
    def test_shortcut_text(self):
        self.assertEqual(shortcut_text("N", 0), "cmd+n")
        self.assertEqual(shortcut_text("N", 1), "shift+cmd+n")
        self.assertEqual(shortcut_text("Q", 4 | 2), "ctrl+alt+cmd+q")
        self.assertEqual(shortcut_text("F", 8), "f")
        self.assertEqual(shortcut_text(None, 0), "")

    def test_tools_schema(self):
        names = [t["name"] for t in TOOLS]
        self.assertEqual(len(names), len(set(names)))
        for t in TOOLS:
            p = t["parameters"]
            self.assertEqual(sorted(p["required"]), sorted(p["properties"]), t["name"])
            self.assertFalse(p["additionalProperties"])


if __name__ == "__main__":
    unittest.main()


class AllowRisky(unittest.TestCase):
    """Settings → Allow risky commands too: risky shell commands and scripts run without asking;
    sending, deleting, buying, sudo and shutting down still ask; buttons always ask."""

    class IO:
        def __init__(self, auto=True, trust=True):
            self.auto, self.trust, self.asked, self.said = auto, trust, [], []
        def confirm(self, label, risk, intent):
            self.asked.append(risk)
            return True, None
        def say(self, s):
            self.said.append(s)

    def run_gate(self, name, a, **kw):
        from saarthi.tools import gate
        io = self.IO(**kw)
        gate(io, name, a, None)
        return io

    def test_risky_commands_run_without_asking(self):
        for c in ["mv ~/a.txt ~/b.txt", "curl -s https://example.com", "killall Dock", "git push",
                  "echo hi > ~/notes.txt", "chmod +x ~/x.sh"]:
            with self.subTest(c=c):
                io = self.run_gate("run_shell", {"command": c})
                self.assertEqual(io.asked, [])
                self.assertIn("allowed", io.said[0])

    def test_send_delete_buy_sudo_shutdown_still_ask(self):
        for c in ["rm -rf ~/x", "sudo pmset -a sleep 0", "shutdown -h now",
                  'osascript -e \'tell application "Finder" to delete file "x"\'']:
            with self.subTest(c=c):
                self.assertEqual(len(self.run_gate("run_shell", {"command": c}).asked), 1)
        io = self.run_gate("run_applescript", {"script": 'tell application "Mail" to send outgoing message 1'})
        self.assertEqual(len(io.asked), 1)
        self.assertEqual(len(self.run_gate("calendar", {"action": "delete", "query": "x"}).asked), 1)

    def test_off_or_without_auto_approve_it_asks(self):
        self.assertEqual(len(self.run_gate("run_shell", {"command": "mv a b"}, trust=False).asked), 1)
        self.assertEqual(len(self.run_gate("run_shell", {"command": "mv a b"}, auto=False).asked), 1)
