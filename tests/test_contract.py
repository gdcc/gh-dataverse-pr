"""The --json contract (docs/contract.md). If one of these fails, either fix the code or bump CONTRACT."""
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dataverse_pr import cli, contract, github, stack, util
from dataverse_pr.util import DvprError

ROOT = Path(__file__).resolve().parent.parent


class JsonModeTest(unittest.TestCase):
    """Drive cli.main with --json, capturing the one JSON object instead of touching real file descriptors."""

    def setUp(self):
        self.buf = io.StringIO()
        buf = self.buf
        patcher = mock.patch.object(contract.JsonOut, "activate", lambda out: setattr(out, "_out", buf))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(setattr, util, "NON_INTERACTIVE", False)
        quiet = mock.patch.object(util, "say")
        quiet.start()
        self.addCleanup(quiet.stop)

    def result(self):
        return json.loads(self.buf.getvalue())

    def up(self, *extra, **patches):
        with mock.patch.object(stack.State, "load", return_value=None), \
                mock.patch.object(stack, "is_up", return_value=False), \
                mock.patch.multiple(stack, **patches):
            return cli.main(["up", "12345", "--json", *extra])

    def test_failure_carries_the_reason_code_and_hint(self):
        err = DvprError("PR #12345 has a stack left over", hint="Remove it with: ...", code="leftover_stack")
        code = self.up(up=mock.Mock(side_effect=err))
        self.assertEqual(code, contract.EXIT_FAILED)
        self.assertEqual(self.result(), {
            "contract": contract.CONTRACT, "ok": False, "target": 12345, "reason": "leftover_stack",
            "message": "PR #12345 has a stack left over", "hint": "Remove it with: ...",
        })

    def test_an_uncoded_error_is_reason_error(self):
        self.up(up=mock.Mock(side_effect=DvprError("something odd")))
        self.assertEqual(self.result()["reason"], "error")

    def test_a_declined_build_says_why_there_were_no_images(self):
        declined = stack.Declined("Nothing was started.", hint="No CI-built images: they expired on 2026-12-01.",
                                  code="images_expired")
        code = self.up(up=mock.Mock(side_effect=declined))
        self.assertEqual(code, contract.EXIT_FAILED)
        self.assertEqual(self.result()["reason"], "images_expired")

    def test_success_describes_the_stack(self):
        state = stack.State(repo="IQSS/dataverse", pr=12345)
        described = {"target": 12345, "url": "http://localhost:8080", "health": "up"}
        code = self.up("--replace", up=mock.Mock(return_value=state), describe=mock.Mock(return_value=described))
        self.assertEqual(code, contract.EXIT_OK)
        self.assertEqual(self.result(), {"contract": contract.CONTRACT, "ok": True, "already_up": False, **described})

    def test_replace_reaches_up(self):
        fake_up = mock.Mock(return_value=stack.State(repo="r", pr=1))
        self.up("--replace", up=fake_up, describe=mock.Mock(return_value={}))
        self.assertTrue(fake_up.call_args.kwargs["replace"])

    def test_json_never_asks(self):
        cli_up = mock.Mock(side_effect=lambda *a, **k: self.assertTrue(util.NON_INTERACTIVE) or stack.State(repo="r", pr=1))
        self.up(up=cli_up, describe=mock.Mock(return_value={}))
        cli_up.assert_called_once()

    def test_down_stops_and_describes(self):
        with mock.patch.object(stack, "down", return_value=stack.State(repo="r", pr="develop")), \
                mock.patch.object(stack, "describe", return_value={"target": "develop", "health": "stopped"}), \
                mock.patch.object(cli, "require_programs"):
            code = cli.main(["down", "develop", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(self.result(), {"contract": contract.CONTRACT, "ok": True, "target": "develop", "health": "stopped"})

    def test_delete_with_json_needs_yes(self):
        with mock.patch.object(stack, "delete") as delete, \
                mock.patch.object(stack, "what_delete_removes", return_value=["its containers and data"]), \
                mock.patch.object(cli, "require_programs"):
            code = cli.main(["delete", "develop", "--json"])
        self.assertEqual(code, 1)
        delete.assert_not_called()
        self.assertEqual(self.result()["reason"], "needs_confirmation")

    def test_delete_with_yes(self):
        with mock.patch.object(stack, "delete") as delete, \
                mock.patch.object(stack, "what_delete_removes", return_value=["its containers and data"]), \
                mock.patch.object(cli, "require_programs"):
            code = cli.main(["delete", "develop", "--json", "--yes"])
        self.assertEqual(code, 0)
        delete.assert_called_once()
        self.assertEqual(self.result(), {"contract": contract.CONTRACT, "ok": True, "target": "develop"})

    def test_delete_of_nothing_doesnt_ask(self):
        with mock.patch.object(stack, "delete") as delete, \
                mock.patch.object(stack, "what_delete_removes", return_value=[]), \
                mock.patch.object(cli, "require_programs"):
            code = cli.main(["delete", "develop", "--json"])
        self.assertEqual(code, 0)
        delete.assert_called_once()

    def test_status(self):
        with mock.patch.object(stack, "status_data", return_value=[]):
            cli.main(["status", "--json"])
        self.assertEqual(self.result(), {"contract": contract.CONTRACT, "ok": True, "stacks": []})


class AskTest(unittest.TestCase):
    def tearDown(self):
        util.NON_INTERACTIVE = False

    def test_non_interactive_says_no_without_reading(self):
        util.NON_INTERACTIVE = True
        with mock.patch("builtins.input", side_effect=AssertionError("asked")), mock.patch.object(util, "say"):
            self.assertFalse(util.ask("Build?"))
            self.assertTrue(util.ask("Build?", auto_approve=True))


class ReasonCodesTest(unittest.TestCase):
    def test_every_code_in_the_source_is_a_contract_reason(self):
        used = set()
        for path in (ROOT / "dataverse_pr").glob("*.py"):
            used |= set(re.findall(r'code(?:\s*=\s*|\s+or\s+)"([a-z_]+)"', path.read_text()))
        self.assertTrue(used)
        self.assertEqual(used - set(contract.REASONS), set())

    def test_every_no_artifact_reason_maps_to_a_contract_reason(self):
        mine = {v for k, v in vars(github).items() if k.startswith("REASON_")}
        self.assertEqual(mine, set(contract.NO_ARTIFACT_REASONS))
        self.assertTrue(set(contract.NO_ARTIFACT_REASONS.values()) <= set(contract.REASONS))

    def test_unknown_reason_becomes_error(self):
        self.assertEqual(contract.failure(1, "made_up", "x")["reason"], "error")

    def test_the_spec_lists_every_reason(self):
        spec = (ROOT / "docs" / "contract.md").read_text()
        missing = [r for r in contract.REASONS if f"`{r}`" not in spec]
        self.assertEqual(missing, [])

    def test_artifact_403_is_artifact_forbidden(self):
        denied = DvprError("Command failed (1): gh run download ...\nerror downloading dataverse-build: "
                           "HTTP 403: You must have the actions scope to download artifacts.")
        build = github.Build(1, "url", "wf", 1, "2026-12-23")
        with mock.patch.object(github, "run", side_effect=denied):
            with self.assertRaises(DvprError) as caught:
                github.download("IQSS/dataverse", build, Path("/nonexistent"))
        self.assertEqual(caught.exception.code, "artifact_forbidden")


class StdoutIsOnlyJsonTest(unittest.TestCase):
    """For real: in --json mode, programs we start can't write to stdout, only stderr."""

    def test_child_output_goes_to_stderr(self):
        script = ("from dataverse_pr import contract; import subprocess\n"
                  "out = contract.JsonOut(); out.activate()\n"
                  "print('a stray print')\n"
                  "subprocess.run(['echo', 'docker compose noise'])\n"
                  "out.emit({'ok': True})\n")
        proc = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(json.loads(proc.stdout), {"contract": contract.CONTRACT, "ok": True})
        self.assertIn("a stray print", proc.stderr)
        self.assertIn("docker compose noise", proc.stderr)

    def test_status_json_with_no_stacks(self):
        with tempfile.TemporaryDirectory() as state_home:
            env = dict(os.environ, XDG_STATE_HOME=state_home)
            proc = subprocess.run([sys.executable, "-m", "dataverse_pr.cli", "status", "--json"],
                                  cwd=ROOT, capture_output=True, text=True, env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), {"contract": contract.CONTRACT, "ok": True, "stacks": []})

    def test_contract_command(self):
        proc = subprocess.run([sys.executable, "-m", "dataverse_pr.cli", "contract"], cwd=ROOT,
                              capture_output=True, text=True)
        data = json.loads(proc.stdout)
        self.assertEqual(data["contract"], contract.CONTRACT)
        self.assertEqual(sorted(data["reasons"]), sorted(contract.REASONS))
        self.assertEqual(data["version"], (ROOT / "version.txt").read_text().strip())


if __name__ == "__main__":
    unittest.main()
