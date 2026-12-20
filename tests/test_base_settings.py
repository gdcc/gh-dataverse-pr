"""A commit older than CI's stack setup has no CI settings. up says why the base branch's are a poor
stand-in, and goes on only with a typed yes or --base-settings: --auto-approve and --json don't."""
import unittest
from unittest import mock

from dataverse_pr import stack, util
from dataverse_pr.util import DvprError


class ConfirmTest(unittest.TestCase):
    def setUp(self):
        self.quiet = [mock.patch.object(stack, "warn"), mock.patch.object(util, "say")]
        for p in self.quiet:
            p.start()

    def tearDown(self):
        for p in self.quiet:
            p.stop()
        util.NON_INTERACTIVE = False

    def test_without_a_terminal_it_stops(self):
        with mock.patch("sys.stdin.isatty", return_value=False):
            with self.assertRaises(DvprError) as cm:
                stack._confirm_base_settings("PR #1", "9d4be6e2aa", "develop", False)
        self.assertEqual(cm.exception.code, "no_ci_settings")
        self.assertIn("--base-settings", cm.exception.hint)

    def test_json_never_says_yes_for_you(self):
        util.NON_INTERACTIVE = True
        with self.assertRaises(DvprError) as cm:
            stack._confirm_base_settings("PR #1", "9d4be6e2aa", "develop", False)
        self.assertEqual(cm.exception.code, "no_ci_settings")

    def test_a_typed_no_stops_and_a_typed_yes_goes_on(self):
        with mock.patch("sys.stdin.isatty", return_value=True):
            with mock.patch("builtins.input", return_value=""):
                with self.assertRaises(DvprError):
                    stack._confirm_base_settings("PR #1", "9d4be6e2aa", "develop", False)
            with mock.patch("builtins.input", return_value="yes"):
                stack._confirm_base_settings("PR #1", "9d4be6e2aa", "develop", False)

    def test_the_flag_goes_on(self):
        stack._confirm_base_settings("PR #1", "9d4be6e2aa", "develop", True)

    def test_a_branch_has_no_base_to_fall_back_to(self):
        with self.assertRaises(DvprError) as cm:
            stack._confirm_base_settings("old-branch", "9d4be6e2aa", "", True)
        self.assertEqual(cm.exception.code, "no_ci_settings")

    def test_the_question_says_what_it_costs(self):
        q = stack._settings_question("PR #1", "9d4be6e2aa", "develop")
        for words in ("9d4be6e2", "develop's CI settings", "aren't what CI would have got"):
            self.assertIn(words, q)


if __name__ == "__main__":
    unittest.main()
