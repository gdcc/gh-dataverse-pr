import io
import unittest
from unittest import mock

from dataverse_pr import build, github, stack, util

PR = github.PullRequest(repo="IQSS/dataverse", number=1, title="t", state="open", merged=False,
                        head_sha="abcdef1234567890", url="https://github.com/IQSS/dataverse/pull/1")


def wf_run(run_id, name="Maven Tests", status="completed", conclusion="success", created="2026-12-01T00:00:00Z"):
    return {"id": run_id, "name": name, "status": status, "conclusion": conclusion, "created_at": created,
            "html_url": f"https://github.com/IQSS/dataverse/actions/runs/{run_id}"}


def artifact(expired=False):
    return {"expired": expired, "size_in_bytes": 1_000_000_000, "expires_at": "2026-12-08T00:00:00Z"}


def fake_api(runs, artifacts_by_run):
    def api(path, raw=False):
        if "/actions/runs?" in path:
            return {"workflow_runs": runs}
        run_id = int(path.split("/actions/runs/")[1].split("/")[0])
        return {"artifacts": artifacts_by_run.get(run_id, [])}
    return api


class FindBuildTest(unittest.TestCase):
    def reason(self, runs, artifacts):
        with mock.patch.object(github, "api", fake_api(runs, artifacts)):
            with self.assertRaises(github.NoArtifact) as ctx:
                github.find_build(PR)
        return ctx.exception

    def test_reuses_the_newest_live_artifact(self):
        runs = [wf_run(1, created="2026-12-01T00:00:00Z"), wf_run(2, created="2026-12-02T00:00:00Z")]
        with mock.patch.object(github, "api", fake_api(runs, {1: [artifact()], 2: [artifact()]})):
            self.assertEqual(github.find_build(PR).run_id, 2)

    def test_no_runs(self):
        self.assertEqual(self.reason([], {}).reason, github.REASON_NO_RUNS)

    def test_still_building(self):
        e = self.reason([wf_run(1, status="in_progress", conclusion=None)], {})
        self.assertEqual(e.reason, github.REASON_BUILDING)
        self.assertIn("runs/1", e.hint)

    def test_expired(self):
        self.assertEqual(self.reason([wf_run(1)], {1: [artifact(expired=True)]}).reason, github.REASON_EXPIRED)

    def test_waiting_for_approval(self):
        e = self.reason([wf_run(1, name="CodeQL", conclusion="action_required")], {})
        self.assertEqual(e.reason, github.REASON_APPROVAL)

    def test_successful_runs_without_images(self):
        e = self.reason([wf_run(1, name="Container Integration Tests Workflow")], {})
        self.assertEqual(e.reason, github.REASON_NOT_PRODUCED)
        self.assertEqual(e.message, "No CI-built images: CI didn't save any for this commit.")
        self.assertEqual(e.hint, "")

    def test_failed_runs_point_at_the_failure(self):
        e = self.reason([wf_run(1, conclusion="failure")], {})
        self.assertIn("runs/1", e.hint)


class AskTest(unittest.TestCase):
    def test_no_terminal_means_no(self):
        with mock.patch.object(util.sys, "stdin", io.StringIO("y\n")), mock.patch.object(util, "say"):
            self.assertFalse(util.ask("Build?"))

    def test_answers(self):
        tty = mock.Mock(isatty=lambda: True)
        for answer, expected in (("y", True), ("YES", True), ("", False), ("nope", False)):
            with mock.patch.object(util.sys, "stdin", tty), mock.patch("builtins.input", return_value=answer):
                self.assertEqual(util.ask("Build?"), expected, answer)


class AutoApproveTest(unittest.TestCase):
    def test_says_yes_without_a_terminal_and_shows_it(self):
        with mock.patch.object(util.sys, "stdin", io.StringIO("")), \
                mock.patch.object(util, "say") as say, mock.patch("builtins.input") as ask:
            self.assertTrue(util.ask("Build?", auto_approve=True))
            ask.assert_not_called()
        self.assertIn("--auto-approve", say.call_args[0][0])


class LeftoversTest(unittest.TestCase):
    def test_only_what_the_build_added(self):
        before = build.DockerSnapshot(tags={"postgres:17": "a"}, cache_ids={"mine"},
                                      builder_containers={"buildx_buildkit_x0"}, builder_volumes=set())
        after = build.DockerSnapshot(
            tags={"postgres:17": "a", "moby/buildkit:buildx-stable-1": "b", "gdcc/dataverse:unstable": "c",
                  "dvpr-1/gdcc/base:x": "d"},
            cache_ids={"mine", "new1", "new2"},
            builder_containers={"buildx_buildkit_x0", "buildx_buildkit_maven0"},
            builder_volumes={"buildx_buildkit_maven0_state"})
        with mock.patch.object(build, "snapshot", return_value=after):
            self.assertEqual(build.leftovers(before), build.Leftovers(
                cache=["new1", "new2"], containers=["buildx_buildkit_maven0"],
                volumes=["buildx_buildkit_maven0_state"], images=["moby/buildkit:buildx-stable-1"]))


class BuiltImagesTest(unittest.TestCase):
    def test_only_new_or_changed_gdcc_images(self):
        before = {"gdcc/dataverse:unstable": "old", "gdcc/base:6.13": "same", "postgres:17": "pg"}
        after = {"gdcc/dataverse:unstable": "new", "gdcc/base:6.13": "same", "gdcc/configbaker:unstable": "cb",
                 "postgres:17": "pg", "solr:9.11.0": "pulled", "moby/buildkit:buildx-stable-1": "pulled"}
        self.assertEqual(build.built_images(before, after),
                         ["gdcc/configbaker:unstable", "gdcc/dataverse:unstable"])


class RestoreTagsTest(unittest.TestCase):
    def test_puts_the_persons_images_back_and_drops_new_names(self):
        state = stack.State(repo="r", pr=1, restore_tags={"gdcc/dataverse:unstable": "sha256:theirs"},
                            restore_pending=True)
        now = {"gdcc/dataverse:unstable": "sha256:ours", "gdcc/configbaker:unstable": "sha256:ours2",
               "postgres:17": "sha256:pg"}
        calls = []
        with mock.patch.object(stack.images, "local_tags", return_value=now), \
                mock.patch.object(stack, "run", side_effect=lambda cmd, **kw: calls.append(cmd)), \
                mock.patch.object(stack, "say"):
            stack._restore_tags(state)
        self.assertIn(["docker", "tag", "sha256:theirs", "gdcc/dataverse:unstable"], calls)
        self.assertIn(["docker", "rmi", "gdcc/configbaker:unstable"], calls)
        self.assertEqual(len(calls), 2)  # postgres untouched


if __name__ == "__main__":
    unittest.main()
