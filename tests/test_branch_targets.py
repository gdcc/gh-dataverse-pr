import argparse
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dataverse_pr.util import DvprError
from dataverse_pr import cli, compose, github, images, stack, util

BRANCH = github.Branch(repo="IQSS/dataverse", name="develop", title="Merge pull request #1",
                       head_sha="abcdef1234567890", url="https://github.com/IQSS/dataverse/tree/develop")


class TargetTest(unittest.TestCase):
    def test_pull_requests_stay_numbers(self):
        for text in ("13017", "#13017", "https://github.com/IQSS/dataverse/pull/13017/files"):
            self.assertEqual(cli.target(text), 13017)

    def test_branch_names(self):
        self.assertEqual(cli.target("develop"), "develop")
        self.assertEqual(cli.target("updates/dv4"), "updates/dv4")

    def test_rejects_unsafe_names(self):
        for text in ("../develop", "-rf", "a b", "develop/", "/develop"):
            with self.assertRaises(argparse.ArgumentTypeError):
                cli.target(text)


class NamingTest(unittest.TestCase):
    def test_pull_requests_keep_their_names(self):
        self.assertEqual(stack.project_name(13017), "dvpr-13017")
        self.assertEqual(images.tag_prefix(13017), "dvpr-13017/")
        self.assertEqual(stack.state_dir(13017).name, "pr-13017")
        self.assertEqual(util.label(13017), "PR #13017")

    def test_branch_names_are_docker_safe(self):
        self.assertEqual(stack.project_name("develop"), "dvpr-develop")
        self.assertEqual(images.tag_prefix("updates/DV4"), "dvpr-updates-dv4/")
        self.assertEqual(stack.state_dir("updates/dv4").name, "branch-updates-dv4")
        self.assertEqual(util.label("develop"), "develop")


class BranchBuildTest(unittest.TestCase):
    def test_branch_uses_push_runs(self):
        paths = []

        def api(path, raw=False):
            paths.append(path)
            if "/actions/runs?" in path:
                return {"workflow_runs": [{"id": 7, "name": "Maven Tests", "status": "in_progress",
                                           "conclusion": None, "created_at": "2026-12-17T00:33:00Z",
                                           "html_url": "https://github.com/IQSS/dataverse/actions/runs/7"}]}
            return {"artifacts": [{"expired": False, "size_in_bytes": 1, "expires_at": "2026-12-24T00:00:00Z"}]}

        with mock.patch.object(github, "api", api):
            build = github.find_build(BRANCH)
        self.assertEqual(build.run_id, 7)  # the artifact is uploaded before the run finishes
        self.assertIn("event=push", paths[0])
        self.assertIn("head_sha=abcdef1234567890", paths[0])

    def test_push_build_info_has_no_pr_head(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "build-info.txt"
            path.write_text("commit=abc\nevent=push\npr_number=\npr_head_sha=\nrun_id=7\n")
            info = github.read_build_info(path)
        self.assertEqual(info["commit"], "abc")
        self.assertEqual(info["pr_head_sha"], "")


class StateTest(unittest.TestCase):
    def test_status_finds_pr_and_branch_stacks(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"XDG_STATE_HOME": tmp}):
            stack.State(repo="r", pr=1, ports=[8080]).save()
            stack.State(repo="r", pr="develop", ports=[8081]).save()
            self.assertEqual(sorted(str(s.pr) for s in stack.all_states()), ["1", "develop"])
            self.assertEqual(stack.State.load("develop").ports, [8081])
            self.assertEqual(stack.claimed_ports(1), {8081: "develop"})

    def ready_state(self, tmp):
        state = stack.State(repo="r", pr="develop", ports=[18080], port_offset=10000, ready=True,
                            url="http://localhost:18080", project="dvpr-develop")
        state.save()
        state.compose_json.write_text('{"services": {}}')
        return state

    def test_down_stops_and_keeps_everything(self):
        empty = mock.Mock(stdout=b"", returncode=0)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"XDG_STATE_HOME": tmp}), \
                mock.patch.object(stack, "check_docker"), mock.patch.object(stack, "ok"), \
                mock.patch.object(stack, "step"), mock.patch.object(stack, "run", return_value=empty) as run:
            self.ready_state(tmp)
            stack.down("r", "develop")
            kept = stack.State.load("develop")
        self.assertTrue(kept.stopped)
        self.assertEqual((kept.ports, kept.url), ([18080], "http://localhost:18080"))
        commands = [c.args[0] for c in run.call_args_list]
        self.assertEqual(len(commands), 1)
        self.assertIn("stop", commands[0])
        self.assertFalse(any(word in cmd for cmd in commands for word in ("rm", "rmi", "down", "-v")))

    def test_down_of_nothing_or_an_unfinished_stack_does_nothing(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"XDG_STATE_HOME": tmp}), \
                mock.patch.object(stack, "check_docker"), mock.patch.object(stack, "run") as run:
            with self.assertRaises(DvprError) as cm:
                stack.down("r", "develop")
            self.assertEqual(cm.exception.code, "no_stack")
            stack.State(repo="r", pr="develop").save()
            with self.assertRaises(DvprError) as cm:
                stack.down("r", "develop")
            self.assertEqual(cm.exception.code, "not_finished")
        run.assert_not_called()

    @staticmethod
    def stopped_state(offset, base=True):
        """A stopped develop stack whose Dataverse publishes 8080 (+ offset), with one CI setting."""
        def config(off):
            return {"services": {"dev_dataverse": {"image": "x", "ports": [{"target": 8080, "published": str(8080 + off)}],
                                                   "environment": {"SOME_URL": f"http://localhost:{8080 + off}/x"}}}}
        state = stack.State(repo="r", pr="develop", ports=[8080 + offset], port_offset=offset, ready=True,
                            stopped=True, url=f"http://localhost:{8080 + offset}", project="dvpr-develop",
                            app_service="dev_dataverse", admin_settings={":Url": "http://localhost:8080/s"} if base else {})
        state.save()
        compose.write(config(offset), state.compose_json)
        if base:
            compose.write(config(0), state.compose_base_json)
        return state

    def restart(self, offset, base=True, others=()):
        empty = mock.Mock(stdout=b"", returncode=0)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"XDG_STATE_HOME": tmp}), \
                mock.patch.object(stack, "api_version", return_value=None), \
                mock.patch.object(stack, "_wait_ready"), mock.patch.object(stack, "say"), mock.patch.object(stack, "ok"), \
                mock.patch.object(stack, "step"), mock.patch.object(stack, "warn"), \
                mock.patch.object(stack, "port_in_use", return_value=False), \
                mock.patch.object(stack, "run", return_value=empty) as run, \
                mock.patch.object(stack.github, "get_branch") as fetch:
            for other in others:
                other.save()
            self.stopped_state(offset, base)
            try:
                again = stack.up("r", "develop")
                written = json.loads(again.compose_json.read_text())
            except DvprError as e:
                again, written = e, None
            fetch.assert_not_called()  # no download, no build
            return again, written, [c.args[0] for c in run.call_args_list]

    def test_up_starts_a_stopped_stack_again_as_it_was(self):
        again, _, commands = self.restart(0)
        self.assertIn("start", commands[0])
        self.assertEqual(len(commands), 1)
        self.assertFalse(again.stopped)
        self.assertEqual((again.url, again.ports), ("http://localhost:8080", [8080]))

    def test_a_stack_that_ran_beside_another_comes_back_on_the_standard_ports(self):
        for base in (True, False):  # False: started by an older version, which kept only the moved file
            again, written, commands = self.restart(10000, base)
            self.assertEqual((again.url, again.ports, again.port_offset), ("http://localhost:8080", [8080], 0))
            app = written["services"]["dev_dataverse"]
            self.assertEqual(app["ports"][0]["published"], "8080")
            self.assertEqual(app["environment"]["SOME_URL"], "http://localhost:8080/x")
            self.assertNotIn("DATAVERSE_SITEURL", app["environment"])
            self.assertIn("up", commands[0])
            self.assertEqual(any("/api/admin/settings/:Url" in " ".join(c) for c in commands), base)

    def test_a_stopped_stack_isnt_started_while_another_runs(self):
        other = stack.State(repo="r", pr=1, ports=[8080], ready=True, url="http://localhost:8080")
        refused, _, commands = self.restart(0, others=[other])
        self.assertEqual(refused.code, "other_stack_up")
        self.assertIn("gh dataverse-pr down 1", refused.hint)
        self.assertEqual(commands, [])

    def test_a_stopped_stack_frees_its_ports_for_the_next_one(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"XDG_STATE_HOME": tmp}):
            stack.State(repo="r", pr="develop", ports=[8080], ready=True, stopped=True).save()
            self.assertEqual(stack.claimed_ports(1), {})
            self.assertEqual(stack.running_others(1), [])

    def test_delete_removes_a_branch_stack(self):
        empty = mock.Mock(stdout=b"", returncode=0)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"XDG_STATE_HOME": tmp}), \
                mock.patch.object(stack, "check_docker"), \
                mock.patch.object(stack, "run", return_value=empty) as run, \
                mock.patch.object(images, "pr_tags", return_value=[]):
            stack.State(repo="r", pr="develop", ports=[8080]).save()
            stack.delete("r", "develop")
            self.assertIsNone(stack.State.load("develop"))
        filters = [c.args[0][-1] for c in run.call_args_list if "--filter" in c.args[0]]
        self.assertIn("label=com.docker.compose.project=dvpr-develop", filters)


if __name__ == "__main__":
    unittest.main()
