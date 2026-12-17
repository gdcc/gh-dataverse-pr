import argparse
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dataverse_pr import cli, github, images, stack, util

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

    def test_down_removes_a_branch_stack(self):
        empty = mock.Mock(stdout=b"", returncode=0)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"XDG_STATE_HOME": tmp}), \
                mock.patch.object(stack, "check_docker"), \
                mock.patch.object(stack, "run", return_value=empty) as run, \
                mock.patch.object(images, "pr_tags", return_value=[]):
            stack.State(repo="r", pr="develop", ports=[8080]).save()
            stack.down("r", "develop")
            self.assertIsNone(stack.State.load("develop"))
        filters = [c.args[0][-1] for c in run.call_args_list if "--filter" in c.args[0]]
        self.assertIn("label=com.docker.compose.project=dvpr-develop", filters)


if __name__ == "__main__":
    unittest.main()
