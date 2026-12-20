import tempfile
import unittest
from pathlib import Path

from dataverse_pr import compose, isolation, stack
from dataverse_pr.util import DvprError
from tests.test_lock import StateDirTest

SRC = Path("/w/src")


def config(**extra):
    cfg = {"services": {"dataverse": {"ports": [{"target": 8080, "published": "8080"}], "volumes": []}},
           "networks": {"default": {"name": "dvpr-1_default"}}}
    cfg.update(extra)
    return cfg


class SharedTest(unittest.TestCase):
    def test_todays_kind_of_compose_file_shares_nothing(self):
        cfg = config()
        cfg["services"]["dataverse"]["volumes"] = [
            {"type": "bind", "source": "/w/src/conf/proxy/Caddyfile", "target": "/Caddyfile"},
            {"type": "bind", "source": "/etc/localtime", "target": "/etc/localtime", "read_only": True}]
        self.assertEqual(isolation.shared(cfg, SRC, "dvpr-1"), [])

    def test_a_named_network_or_volume_is_renamed_into_the_project(self):
        cfg = config(networks={"dv": {"name": "dataverse"}}, volumes={"data": {"name": "dv-data"}})
        self.assertEqual(isolation.shared(cfg, SRC, "dvpr-1"), [])
        self.assertEqual(cfg["networks"]["dv"]["name"], "dvpr-1_dv")
        self.assertEqual(cfg["volumes"]["data"]["name"], "dvpr-1_data")

    def test_what_cant_be_kept_apart_is_reported(self):
        cfg = config(networks={"dv": {"name": "shared", "external": True}})
        svc = cfg["services"]["dataverse"]
        svc["network_mode"] = "host"
        svc["volumes"] = [{"type": "bind", "source": "/var/run/docker.sock", "target": "/var/run/docker.sock"},
                          {"type": "bind", "source": "/tmp/dv", "target": "/data"}]
        found = isolation.shared(cfg, SRC, "dvpr-1")
        self.assertEqual(len(found), 4, found)
        self.assertIn("external", found[0])
        self.assertIn("network_mode host", found[1])
        self.assertIn("Docker socket", found[2])
        self.assertIn("/tmp/dv", found[3])

    def test_service_network_mode_is_fine(self):
        cfg = config()
        cfg["services"]["dataverse"]["network_mode"] = "service:proxy"
        self.assertEqual(isolation.shared(cfg, SRC, "dvpr-1"), [])


class StrayUrlTest(unittest.TestCase):
    def test_urls_left_at_usual_ports_are_found_everywhere(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp)
            (src / "conf").mkdir()
            (src / "conf" / "Caddyfile").write_text("reverse_proxy http://localhost:8080\n")
            cfg = config()
            svc = cfg["services"]["dataverse"]
            svc["labels"] = {"url": "http://localhost:8080/"}
            svc["healthcheck"] = {"test": ["CMD", "curl", "http://localhost:8080"]}
            svc["volumes"] = [{"type": "bind", "source": str(src / "conf" / "Caddyfile"), "target": "/Caddyfile"}]
            usual = compose.published_host_ports(cfg)
            cfg = compose.shift_ports(cfg, 10000)
            found = isolation.stray_urls(cfg, src, usual, {":SiteUrl": "http://127.0.0.1:8080"})
        self.assertEqual(found, ["services.dataverse.labels.url: localhost:8080",
                                 "setting :SiteUrl: 127.0.0.1:8080",
                                 "conf/Caddyfile: localhost:8080"])

    def test_moved_urls_arent_strays(self):
        cfg = config()
        cfg["services"]["dataverse"]["environment"] = {"URL": "http://localhost:8080"}
        usual = compose.published_host_ports(cfg)
        cfg = compose.shift_ports(cfg, 10000)
        self.assertEqual(isolation.stray_urls(cfg, SRC, usual), [])
        self.assertEqual(compose.move_urls("http://127.0.0.1:8080/x", usual, 10000), "http://127.0.0.1:18080/x")


class RunsAloneTest(StateDirTest):
    def test_a_sharing_stack_refuses_company_both_ways(self):
        stack.State(repo="r", pr=2, shared=["network dv is external"]).save()
        with self.assertRaises(DvprError) as cm:
            stack._check_isolated(stack.State(repo="r", pr=1))
        self.assertEqual(cm.exception.code, "not_isolated")
        self.assertIn("gh dataverse-pr down 2", cm.exception.hint)

    def test_a_sharing_stack_can_run_alone(self):
        stack._check_isolated(stack.State(repo="r", pr=1, shared=["network dv is external"]))

    def test_a_new_sharing_stack_doesnt_join_others(self):
        stack.State(repo="r", pr=2).save()
        with self.assertRaises(DvprError) as cm:
            stack._check_isolated(stack.State(repo="r", pr=1, shared=["x"]))
        self.assertEqual(cm.exception.code, "not_isolated")


if __name__ == "__main__":
    unittest.main()
