import io
import unittest
from unittest import mock

from dataverse_pr import doctor, windows


class WindowsTest(unittest.TestCase):
    def test_other_platforms_go_ahead_without_asking(self):
        with mock.patch.object(windows.sys, "platform", "linux"), mock.patch("builtins.input") as ask:
            self.assertTrue(windows.confirm())
            ask.assert_not_called()

    def test_windows_refuses_without_a_terminal(self):
        with mock.patch.object(windows.sys, "platform", "win32"), \
                mock.patch.object(windows.sys, "stdin", io.StringIO("y\n")), \
                mock.patch.object(windows.sys, "stderr", io.StringIO()) as err:
            self.assertFalse(windows.confirm())
        self.assertIn("constantly fails and misbehaves", err.getvalue())

    def test_windows_asks_and_respects_the_answer(self):
        tty = mock.Mock(isatty=lambda: True)
        for answer, expected in (("y", True), ("yes", True), ("", False), ("n", False)):
            with mock.patch.object(windows.sys, "platform", "win32"), \
                    mock.patch.object(windows.sys, "stdin", tty), \
                    mock.patch.object(windows.sys, "stderr", io.StringIO()), \
                    mock.patch("builtins.input", return_value=answer):
                self.assertEqual(windows.confirm(), expected, answer)


    def test_windows_auto_approve_still_warns(self):
        with mock.patch.object(windows.sys, "platform", "win32"), \
                mock.patch.object(windows.sys, "stderr", io.StringIO()) as err, \
                mock.patch("dataverse_pr.util.say"):
            self.assertTrue(windows.confirm(auto_approve=True))
        self.assertIn("constantly fails and misbehaves", err.getvalue())


class DoctorReportTest(unittest.TestCase):
    def test_fails_only_on_fail(self):
        with mock.patch("dataverse_pr.util.say"), mock.patch.object(doctor, "say"):
            self.assertTrue(doctor.report([doctor.Check("a", doctor.OK), doctor.Check("b", doctor.WARN, hint="x")]))
            self.assertFalse(doctor.report([doctor.Check("a", doctor.OK), doctor.Check("b", doctor.FAIL)]))

    def test_platform_check_warns_on_windows(self):
        with mock.patch.object(windows.sys, "platform", "win32"):
            self.assertEqual(doctor.check_platform().result, doctor.WARN)

    def test_old_python_fails(self):
        with mock.patch.object(doctor.sys, "version_info", (3, 8, 10)):
            self.assertEqual(doctor.check_python().result, doctor.FAIL)


if __name__ == "__main__":
    unittest.main()
