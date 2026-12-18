"""A shell command that walks the whole home folder sets off one macOS permission prompt per
protected folder (Desktop, Documents, Downloads...). The engine refuses those and points the
planner at Spotlight (find_files)."""

import unittest
from unittest import mock

from saarthi import macos, tools
from saarthi.macos import HOME, home_scan


class HomeScan(unittest.TestCase):
    def test_the_command_from_the_prompt_storm_is_refused(self):
        # "can you see javris directory in my personal directory"
        self.assertTrue(home_scan("ls -la ~; find ~ -maxdepth 3 -type d -iname '*javris*'"))
        self.assertTrue(home_scan('find "$HOME" -maxdepth 4 -type d -iname "*javris*" 2>/dev/null'))

    def test_home_wide_walks_are_refused(self):
        for c in ("find ~ -name x", "find . -name x", "find -name x", f"find {HOME} -type d",
                  "find ${HOME}/ -iname '*.pdf'", "du -sh ~/*", "du -sh *", "du -sh ~",
                  "grep -rn foo ~", "grep -ril foo .", "grep -R foo", "rg foo ~", "rg foo",
                  "ls -R ~", "ls -lR", "tree ~", "tree", "find ~/Library -name x",
                  "cd ~ && find . -name x", "cd ~/Desktop/.. && du -sh .", "sudo find / -name x",
                  "ls ~/*", "fd javris ~", "ls -la | grep x; find ~ -name y"):
            with self.subTest(c=c):
                self.assertTrue(home_scan(c))

    def test_ordinary_commands_run(self):
        for c in ("ls -la ~", "ls ~", "ls", "find ~ -maxdepth 1 -iname '*javris*'", "mdfind -name javris",
                  "find ~/javris -name '*.py'", "du -sh ~/Downloads", "grep -rn foo ~/javris",
                  "grep foo notes.txt", "rg foo ~/Projects", "tree -L 1 ~", "ls -R ~/javris/site",
                  "cd ~/javris && find . -name x", "open -a Safari", "mkdir -p ~/Desktop/new",
                  "pmset -g batt", "echo 'find ~ -name x'", "ls ~/Desktop/*.png", "pbpaste | grep -c x"):
            with self.subTest(c=c):
                self.assertFalse(home_scan(c))

    def test_run_shell_refuses_without_running_it(self):
        with mock.patch.object(tools, "sh") as sh:
            ok, out = tools.execute_tool("run_shell", {"command": "find ~ -type d -iname '*javris*'"}, None)
        sh.assert_not_called()
        self.assertFalse(ok)
        self.assertIn("find_files", out)


class FindFiles(unittest.TestCase):
    def test_only_paths_count_and_the_folder_comes_first(self):
        out = (f"2026-12-18 10:47:45.236 mdfind[75114:21765077] [UserQueryParser] Loading keywords\n"
               f"{HOME}/javris/computer-agent/javris.md\n{HOME}/javris\n{HOME}/Library/Caches/javris\n")
        with mock.patch.object(macos, "sh", return_value=(True, out)):
            self.assertEqual(macos.find_files("javris"), f"{HOME}/javris\n{HOME}/javris/computer-agent/javris.md")


if __name__ == "__main__":
    unittest.main()
