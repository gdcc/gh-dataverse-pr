import subprocess
import unittest
from unittest import mock

from dataverse_pr import doctor

ANSWER = b"Server:\t\t192.168.6.2\nAddress:\t192.168.6.2:53\n\nName:\tregistry-1.docker.io\nAddress: 1.2.3.4\n"


class ContainerDnsTest(unittest.TestCase):
    def check(self, run_result, had_image=True):
        calls = []

        def fake_run(cmd):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0 if had_image else 1, b"", b"")

        with mock.patch.object(doctor, "_run", side_effect=fake_run), \
                mock.patch.object(doctor.subprocess, "run", side_effect=[run_result] if not isinstance(run_result, Exception) else run_result):
            result = doctor.check_container_dns()
        return result, calls

    def test_resolves(self):
        result, _ = self.check(subprocess.CompletedProcess([], 0, ANSWER, b""))
        self.assertEqual(result.result, doctor.OK)

    def test_timeout_fails_and_points_at_the_readme(self):
        result, calls = self.check(subprocess.TimeoutExpired("docker", 30))
        self.assertEqual(result.result, doctor.FAIL)
        self.assertIn("Container DNS", result.hint)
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


if __name__ == "__main__":
    unittest.main()
