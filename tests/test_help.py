"""--help is what people and scripts read to learn how this tool behaves, so it must cover every
command and the facts they rely on."""
import unittest

from dataverse_pr import cli


class HelpTest(unittest.TestCase):
    def setUp(self):
        self.text = cli.build_parser().format_help()

    def test_every_command_is_listed(self):
        for command in ("up", "down", "delete", "status", "doctor", "contract"):
            self.assertIn(f"    {command} ", self.text)

    def test_the_behaviour_programs_rely_on_is_described(self):
        for fact in ("one stack", "--beside", "18080", "frees all its ports", "keeps its data", "removes the stack", "--yes",
                     "--auto-approve", "fresh database", "gh dataverse-pr contract"):
            self.assertIn(fact, self.text)


if __name__ == "__main__":
    unittest.main()
