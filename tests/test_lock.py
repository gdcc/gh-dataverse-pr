import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from dataverse_pr import lock, stack
from dataverse_pr.util import DvprError

REPO_ROOT = str(Path(__file__).resolve().parent.parent)


class StateDirTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"XDG_STATE_HOME": self.tmp.name})
        self.env.start()
        self.root = stack.state_root()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()


class LockTest(StateDirTest):
    def test_waits_for_another_holder_then_gives_up(self):
        holder = subprocess.Popen(
            [sys.executable, "-c", textwrap.dedent(f"""
                import sys, time; sys.path.insert(0, {REPO_ROOT!r})
                from pathlib import Path
                from dataverse_pr import lock
                with lock.held(Path({str(self.root)!r})):
                    print("held", flush=True)
                    time.sleep(5)
            """)], stdout=subprocess.PIPE)
        try:
            self.assertEqual(holder.stdout.readline().strip(), b"held")
            with mock.patch("dataverse_pr.lock.detail"):
                with self.assertRaisesRegex(DvprError, "busy"):
                    with lock.held(self.root, timeout=0.5):
                        pass
        finally:
            holder.kill()
            holder.wait()
            holder.stdout.close()

    def test_lock_file_is_removed_with_the_last_pr(self):
        with lock.held(self.root):
            lock.remove_root_if_empty(self.root)
        self.assertFalse(self.root.exists())

    def test_lock_file_stays_while_a_pr_is_left(self):
        (self.root / "pr-1").mkdir(parents=True)
        with lock.held(self.root):
            lock.remove_root_if_empty(self.root)
        self.assertTrue((self.root / lock.LOCK_NAME).exists())


class ClaimTest(StateDirTest):
    PORTS = [("dev_dataverse", 61080, "", 8080), ("dev_solr", 61983, "", 8983)]

    def test_claims_are_saved(self):
        state = stack.State(repo="r", pr=1)
        stack._claim_ports(state, self.PORTS)
        self.assertEqual(stack.State.load(1).ports, [61080, 61983])

    def test_another_prs_claim_wins_even_when_nothing_listens(self):
        stack.State(repo="r", pr=2, ports=[61080]).save()
        with self.assertRaisesRegex(DvprError, r"61080 \(claimed by PR #2\)"):
            stack._claim_ports(stack.State(repo="r", pr=1), self.PORTS)

    def test_two_ups_racing_for_the_same_ports_one_wins(self):
        script = textwrap.dedent(f"""
            import sys; sys.path.insert(0, {REPO_ROOT!r})
            from dataverse_pr import lock, stack
            from dataverse_pr.util import DvprError
            sys.stdin.readline()  # start together
            try:
                with lock.held(stack.state_root()):
                    stack._check_no_other_stack(int(sys.argv[1]))
                    stack._claim_ports(stack.State(repo="r", pr=int(sys.argv[1])), {self.PORTS!r})
                print("won")
            except DvprError as e:
                print("lost")
        """)
        procs = [subprocess.Popen([sys.executable, "-c", script, str(n)], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, env=dict(os.environ)) for n in (101, 102)]
        for p in procs:
            p.stdin.write(b"go\n")
        for p in procs:
            p.stdin.close()
        results = []
        for p in procs:
            results.append(p.stdout.read().decode().strip())
            p.stdout.close()
            p.wait()
        results.sort()
        self.assertEqual(results, ["lost", "won"])
        self.assertEqual(len(stack.all_states()), 1)


if __name__ == "__main__":
    unittest.main()
