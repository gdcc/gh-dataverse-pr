import subprocess
import unittest
from unittest import mock

from dataverse_pr import doctor

ANSWER = b"Server:\t\t192.168.6.2\nAddress:\t192.168.6.2:53\n\nName:\tregistry-1.docker.io\nAddress: 1.2.3.4\n"


class ContainerDnsTest(unittest.TestCase):
    def check(self, run_result, had_image=True, pull_result=None):
        """run_result: what the probe's `docker run` returns or raises. Without the image, a `docker pull`
        comes first: pull_result (default: success)."""
        calls = []

        def fake_run(cmd):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0 if had_image else 1, b"", b"")

        results = [] if had_image else [pull_result or subprocess.CompletedProcess([], 0, b"", b"")]
        results.append(run_result)
        with mock.patch.object(doctor, "_run", side_effect=fake_run), \
                mock.patch.object(doctor.subprocess, "run", side_effect=results) as sp:
            result = doctor.check_container_dns()
        self.subprocess_calls = [c.args[0] for c in sp.call_args_list]
        return result, calls

    def test_resolves(self):
        result, _ = self.check(subprocess.CompletedProcess([], 0, ANSWER, b""))
        self.assertEqual(result.result, doctor.OK)

    def test_timeout_fails_and_points_at_the_fix(self):
        result, calls = self.check(subprocess.TimeoutExpired("docker", 30))
        self.assertEqual(result.result, doctor.FAIL)
        self.assertIn(doctor.DNS_FIX_URL, result.hint)
        self.assertTrue(any(c[:3] == ["docker", "rm", "-f"] for c in calls))

    def test_server_address_alone_is_not_an_answer(self):
        no_answer = b"Server:\t\t192.168.6.2\nAddress:\t192.168.6.2:53\n\n;; connection timed out\n"
        result, _ = self.check(subprocess.CompletedProcess([], 0, no_answer, b""))
        self.assertEqual(result.result, doctor.FAIL)

    def test_removes_the_probe_image_only_if_it_pulled_it(self):
        _, calls = self.check(subprocess.CompletedProcess([], 0, ANSWER, b""), had_image=False)
        self.assertIn(["docker", "rmi", doctor.DNS_PROBE_IMAGE], calls)
        _, calls = self.check(subprocess.CompletedProcess([], 0, ANSWER, b""), had_image=True)
        self.assertNotIn(["docker", "rmi", doctor.DNS_PROBE_IMAGE], calls)


    def test_pulls_the_probe_image_before_timing_the_lookup(self):
        result, _ = self.check(subprocess.CompletedProcess([], 0, ANSWER, b""), had_image=False)
        self.assertEqual(result.result, doctor.OK)
        self.assertEqual(self.subprocess_calls[0][:2], ["docker", "pull"])
        self.assertEqual(self.subprocess_calls[1][:2], ["docker", "run"])

    def test_a_slow_first_pull_is_not_a_dns_failure(self):
        """The bug: the probe's 30 s timeout used to include pulling busybox on a fresh machine."""
        result, calls = self.check(None, had_image=False, pull_result=subprocess.TimeoutExpired("docker", 180))
        self.assertEqual(result.result, doctor.WARN)
        self.assertIn("couldn't pull", result.detail)
        self.assertEqual(len(self.subprocess_calls), 1)  # never ran the probe
        self.assertIn(["docker", "rmi", doctor.DNS_PROBE_IMAGE], calls)

    def test_a_failed_pull_is_not_a_dns_failure(self):
        result, _ = self.check(None, had_image=False, pull_result=subprocess.CompletedProcess([], 1, b"", b"denied"))
        self.assertEqual(result.result, doctor.WARN)


if __name__ == "__main__":
    unittest.main()
