import subprocess
import unittest
from unittest import mock

from dataverse_pr import doctor


class ContainerReachableTest(unittest.TestCase):
    def check(self, answers=True, had_image=True, starts=True, port=b"127.0.0.1:32768\n"):
        calls = []

        def fake_run(cmd):
            calls.append(cmd)
            if cmd[:3] == ["docker", "image", "inspect"]:
                return subprocess.CompletedProcess(cmd, 0 if had_image else 1, b"", b"")
            if cmd[:2] == ["docker", "run"]:
                return subprocess.CompletedProcess(cmd, 0 if starts else 125, b"", b"")
            if cmd[:2] == ["docker", "port"]:
                return subprocess.CompletedProcess(cmd, 0, port, b"")
            return subprocess.CompletedProcess(cmd, 0, b"", b"")

        with mock.patch.object(doctor, "_run", side_effect=fake_run), \
                mock.patch.object(doctor, "_answers", return_value=answers) as fake_answers:
            result = doctor.check_container_reachable()
        return result, calls, fake_answers

    def test_reachable(self):
        result, _, fake_answers = self.check(answers=True)
        self.assertEqual(result.result, doctor.OK)
        self.assertEqual(fake_answers.call_args[0][0], "http://127.0.0.1:32768/")

    def test_unreachable_fails_and_points_at_the_fix(self):
        result, calls, _ = self.check(answers=False)
        self.assertEqual(result.result, doctor.FAIL)
        self.assertIn(doctor.REACH_FIX_URL, result.hint)
        self.assertTrue(any(c[:3] == ["docker", "rm", "-f"] for c in calls))

    def test_probe_that_doesnt_start_only_warns(self):
        result, calls, fake_answers = self.check(starts=False)
        self.assertEqual(result.result, doctor.WARN)
        fake_answers.assert_not_called()
        self.assertTrue(any(c[:3] == ["docker", "rm", "-f"] for c in calls))

    def test_no_published_port_fails(self):
        result, _, fake_answers = self.check(port=b"")
        self.assertEqual(result.result, doctor.FAIL)
        fake_answers.assert_not_called()

    def test_removes_the_probe_image_only_if_it_pulled_it(self):
        _, calls, _ = self.check(had_image=False)
        self.assertIn(["docker", "rmi", doctor.DNS_PROBE_IMAGE], calls)
        _, calls, _ = self.check(had_image=True)
        self.assertNotIn(["docker", "rmi", doctor.DNS_PROBE_IMAGE], calls)


if __name__ == "__main__":
    unittest.main()
