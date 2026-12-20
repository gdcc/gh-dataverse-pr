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
    PORTS = [("dev_dataverse", 41080, "", 8080), ("dev_solr", 41983, "", 8983)]

    def test_claims_are_saved(self):
        state = stack.State(repo="r", pr=1)
        stack._claim_ports(state, self.PORTS)
        self.assertEqual(stack.State.load(1).ports, [41080, 41983])

    def test_another_prs_claim_moves_the_ports_even_when_nothing_listens(self):
        stack.State(repo="r", pr=2, ports=[41080]).save()
        with mock.patch("dataverse_pr.stack.port_in_use", return_value=False):
            state = stack.State(repo="r", pr=1, beside=True)
            stack._claim_ports(state, self.PORTS)
        self.assertEqual((state.port_offset, state.ports), (10000, [51080, 51983]))
        self.assertEqual(stack.State.load(1).ports, [51080, 51983])

    def test_a_stack_keeps_its_ports_when_it_claims_again(self):
        stack.State(repo="r", pr=2, ports=[8080, 8983]).save()
        ports = [("dataverse", 8080, "", 8080), ("solr", 8983, "", 8983)]
        with mock.patch("dataverse_pr.stack.port_in_use", return_value=False):
            state = stack.State(repo="r", pr=1, beside=True)
            stack._claim_ports(state, ports)
            self.assertEqual((state.port_offset, state.ports), (10000, [18080, 18983]))
            stack.State.load(2).workdir.joinpath("state.json").unlink()  # PR #2 goes down
            stack._claim_ports(state, ports)  # the merge commit's ports, before starting
        self.assertEqual((state.port_offset, state.ports), (10000, [18080, 18983]))

    def test_a_program_outside_the_tool_moves_the_ports_too(self):
        ports = [("dataverse", 8080, "", 8080)]
        with mock.patch("dataverse_pr.stack.port_in_use", side_effect=lambda port, ip: port == 8080):
            state = stack.State(repo="r", pr=1, beside=True)
            stack._claim_ports(state, ports)
        self.assertEqual(state.ports, [18080])

    def test_without_beside_another_running_stack_is_refused(self):
        stack.State(repo="r", pr=2, ports=[41080], ready=True).save()
        with mock.patch("dataverse_pr.stack.port_in_use", return_value=False):
            with self.assertRaises(DvprError) as cm:
                stack._claim_ports(stack.State(repo="r", pr=1), self.PORTS)
        self.assertEqual(cm.exception.code, "other_stack_up")
        self.assertIn("8090", str(cm.exception))
        self.assertIn("gh dataverse-pr down 2", cm.exception.hint)
        self.assertIsNone(stack.State.load(1))

    def test_without_beside_a_program_on_the_standard_ports_is_refused_not_dodged(self):
        with mock.patch("dataverse_pr.stack.port_in_use", side_effect=lambda port, ip: port == 41080), \
                mock.patch("dataverse_pr.doctor.holder", return_value="another program"):
            with self.assertRaises(DvprError) as cm:
                stack._claim_ports(stack.State(repo="r", pr=1), self.PORTS)
        self.assertEqual(cm.exception.code, "ports_busy")

    def test_a_start_whose_up_died_doesnt_count_but_a_live_one_does(self):
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        stack.State(repo="r", pr=2, ports=[41080, 41983], up_pid=dead.pid).save()
        self.assertEqual(stack.running_others(1), [])
        with mock.patch("dataverse_pr.stack.port_in_use", return_value=False):
            state = stack.State(repo="r", pr=1)
            stack._claim_ports(state, self.PORTS)
        self.assertEqual(state.ports, [41080, 41983])
        stack.State(repo="r", pr=3, ports=[51080], up_pid=os.getpid()).save()  # still starting
        stack.State(repo="r", pr=4, ports=[61080], ready=True).save()  # running
        self.assertEqual(sorted(s.pr for s in stack.running_others(1)), [3, 4])

    def test_a_dead_starts_containers_on_a_standard_port_name_the_way_out(self):
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        stack.State(repo="r", pr=2, ports=[41080], up_pid=dead.pid).save()
        with mock.patch("dataverse_pr.stack.port_in_use", side_effect=lambda port, ip: port == 41080), \
                mock.patch("dataverse_pr.doctor.holder", return_value="docker"):
            with self.assertRaises(DvprError) as cm:
                stack._claim_ports(stack.State(repo="r", pr=1), self.PORTS)
        self.assertEqual(cm.exception.code, "ports_busy")
        self.assertIn("gh dataverse-pr delete 2", cm.exception.hint)

    def test_a_stopped_stack_doesnt_count(self):
        stack.State(repo="r", pr=2, ports=[41080, 41983], stopped=True).save()
        with mock.patch("dataverse_pr.stack.port_in_use", return_value=False):
            state = stack.State(repo="r", pr=1)
            stack._claim_ports(state, self.PORTS)
        self.assertEqual((state.port_offset, state.ports), (0, [41080, 41983]))

    def test_no_free_set_of_ports_is_ports_busy(self):
        with mock.patch("dataverse_pr.stack.port_in_use", return_value=True), \
                mock.patch("dataverse_pr.doctor.holder", return_value="another program"):
            with self.assertRaises(DvprError) as cm:
                stack._claim_ports(stack.State(repo="r", pr=1, beside=True), self.PORTS)
        self.assertEqual(cm.exception.code, "ports_busy")

    def test_two_ups_racing_get_different_ports(self):
        script = textwrap.dedent(f"""
            import sys; sys.path.insert(0, {REPO_ROOT!r})
            from dataverse_pr import lock, stack
            sys.stdin.readline()  # start together
            with lock.held(stack.state_root()):
                stack._check_no_leftover(int(sys.argv[1]))
                state = stack.State(repo="r", pr=int(sys.argv[1]), beside=True)
                stack._claim_ports(state, {self.PORTS!r})
            print(state.ports)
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
        self.assertEqual(len(stack.all_states()), 2)
        self.assertEqual(len(set(results)), 2, results)
        claimed = [port for s in stack.all_states() for port in s.ports]
        self.assertEqual(len(claimed), len(set(claimed)))

    def test_two_ups_racing_without_beside_start_one(self):
        script = textwrap.dedent(f"""
            import sys; sys.path.insert(0, {REPO_ROOT!r})
            from dataverse_pr import lock, stack
            from dataverse_pr.util import DvprError
            sys.stdin.readline()  # start together
            import os, time
            try:
                with lock.held(stack.state_root()):
                    state = stack.State(repo="r", pr=int(sys.argv[1]), up_pid=os.getpid())
                    stack._claim_ports(state, {self.PORTS!r})
                print(state.ports, flush=True)
                time.sleep(2)  # an up stays alive while it downloads
            except DvprError as e:
                print(e.code)
        """)
        procs = [subprocess.Popen([sys.executable, "-c", script, str(n)], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, env=dict(os.environ)) for n in (101, 102)]
        for p in procs:
            p.stdin.write(b"go\n")
            p.stdin.close()
        results = sorted(p.stdout.read().decode().strip() for p in procs)
        for p in procs:
            p.stdout.close()
            p.wait()
        self.assertEqual(results, ["[41080, 41983]", "other_stack_up"])


class OtherStacksTest(StateDirTest):
    def test_one_local_build_at_a_time(self):
        stack.State(repo="r", pr=2, source="local", build_pid=os.getpid()).save()
        with self.assertRaises(DvprError) as cm:
            stack._check_no_other_build(1, local=True)
        self.assertEqual(cm.exception.code, "other_build_running")
        stack._check_no_other_build(1, local=False)  # CI images: no build to clash with

    def test_a_build_whose_process_is_gone_doesnt_block(self):
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        stack.State(repo="r", pr=2, source="local", build_pid=dead.pid).save()
        stack._check_no_other_build(1, local=True)

    def test_build_locally_refuses_a_target_that_has_a_stack(self):
        stack.State(repo="r", pr=1, ready=True, url="http://localhost:8080", stopped=True).save()
        with self.assertRaises(DvprError) as cm:
            stack.up("r", 1, build_locally=True)
        self.assertEqual(cm.exception.code, "stack_exists")
        self.assertIn("delete 1", cm.exception.hint)

    def test_a_stopped_stack_is_not_up_when_another_answers_on_its_url(self):
        # develop was stopped with down; the next stack runs on the same ports and answers there
        stack.State(repo="r", pr="develop", ready=True, url="http://localhost:8080", stopped=True).save()
        stack.State(repo="r", pr=2, ready=True, url="http://localhost:8080").save()
        with mock.patch.object(stack, "api_version", return_value="6.13"), \
                mock.patch.object(stack, "run", return_value=mock.Mock(stdout=b"")):
            health = {d["target"]: d["health"] for d in stack.status_data()}
            self.assertFalse(stack.is_up(stack.State.load("develop")))
            self.assertTrue(stack.is_up(stack.State.load(2)))
        self.assertEqual(health, {"develop": "stopped", 2: "up"})

    def test_a_finished_build_doesnt_block(self):
        stack.State(repo="r", pr=2, source="local", commit="abc").save()
        stack._check_no_other_build(1, local=True)

    def test_down_leaves_a_shared_public_image_to_the_stack_still_using_it(self):
        first = stack.State(repo="r", pr=1, pulled_images=["postgres:17", "solr:9"])
        first.save()
        second = stack.State(repo="r", pr="develop")
        second.save()
        second.compose_json.write_text('{"services": {"postgres": {"image": "postgres:17"}}}')
        with mock.patch("dataverse_pr.stack.detail"):
            stack._pass_on_pulled_images(first)
        self.assertEqual(first.pulled_images, ["solr:9"])
        self.assertEqual(stack.State.load("develop").pulled_images, ["postgres:17"])


if __name__ == "__main__":
    unittest.main()
