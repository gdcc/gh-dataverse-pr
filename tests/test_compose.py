import unittest
from pathlib import Path

from dataverse_pr import compose
from dataverse_pr.util import DvprError

SRC = Path("/state/pr-1/src")


def config():
    """A trimmed `docker compose config --format json` of docker-compose-dev.yml."""
    return {
        "name": "dvpr-1",
        "services": {
            "dev_dataverse": {
                "container_name": "dev_dataverse",
                "hostname": "dataverse",
                "image": "gdcc/dataverse:unstable",
                "networks": {"dataverse": None},
                "ports": [{"mode": "ingress", "target": 8080, "published": "8080", "protocol": "tcp"}],
                "volumes": [
                    {"type": "bind", "source": f"{SRC}/docker-dev-volumes/app/data", "target": "/dv", "bind": {}},
                    {"type": "bind", "source": f"{SRC}/target/dataverse", "target": "/opt/payara/deployments/dataverse",
                     "read_only": True, "bind": {}},
                ],
            },
            "dev_keycloak": {
                "container_name": "dev_keycloak",
                "hostname": "keycloak",
                "image": "gdcc/keycloak",
                "build": {"context": f"{SRC}/conf/keycloak", "dockerfile": "Dockerfile"},
                "networks": {"dataverse": {"aliases": ["keycloak.mydomain.com"]}},
            },
            "dev_proxy": {
                "image": "caddy:2-alpine",
                "volumes": [{"type": "bind", "source": f"{SRC}/conf/proxy/Caddyfile", "target": "/Caddyfile", "bind": {}}],
            },
            "dev_bootstrap": {"image": "gdcc/configbaker:unstable", "command": ["bootstrap.sh", "dev"]},
        },
    }


IMAGES = {
    "gdcc/dataverse:unstable": "dvpr-1/gdcc/dataverse:unstable",
    "gdcc/keycloak:latest": "dvpr-1/gdcc/keycloak:latest",
    "gdcc/configbaker:unstable": "dvpr-1/gdcc/configbaker:unstable",
}


class NormalizeTest(unittest.TestCase):
    def test_adds_latest(self):
        self.assertEqual(compose.normalize("gdcc/keycloak"), "gdcc/keycloak:latest")

    def test_strips_docker_hub_prefix(self):
        self.assertEqual(compose.normalize("docker.io/library/postgres:17"), "postgres:17")

    def test_registry_port_is_not_a_tag(self):
        self.assertEqual(compose.normalize("localhost:5000/x"), "localhost:5000/x:latest")


class MavenSubstituteTest(unittest.TestCase):
    def test_replaces_only_known_properties(self):
        text = "a=${dataverse.x} b=${OTHER}"
        self.assertEqual(compose.maven_substitute(text, {"dataverse.x": "1"}), "a=1 b=${OTHER}")


class NeededFilesTest(unittest.TestCase):
    def test_conf_files_but_not_data_war_or_artifact_builds(self):
        self.assertEqual(compose.needed_files(config(), SRC, set(IMAGES)), ["conf/proxy/Caddyfile"])

    def test_build_context_when_image_not_in_artifact(self):
        images = set(IMAGES) - {"gdcc/keycloak:latest"}
        self.assertIn("conf/keycloak", compose.needed_files(config(), SRC, images))


class RewriteTest(unittest.TestCase):
    def setUp(self):
        self.cfg = compose.rewrite(config(), src_dir=SRC, image_map=IMAGES)
        self.svcs = self.cfg["services"]

    def test_drops_container_names(self):
        for svc in self.svcs.values():
            self.assertNotIn("container_name", svc)

    def test_uses_per_pr_images_and_never_builds_or_pulls_them(self):
        kc = self.svcs["dev_keycloak"]
        self.assertEqual(kc["image"], "dvpr-1/gdcc/keycloak:latest")
        self.assertEqual(kc["pull_policy"], "never")
        self.assertNotIn("build", kc)
        self.assertEqual(self.svcs["dev_proxy"]["image"], "caddy:2-alpine")
        self.assertNotIn("pull_policy", self.svcs["dev_proxy"])

    def test_hostnames_become_aliases(self):
        self.assertEqual(self.svcs["dev_dataverse"]["networks"], {"dataverse": {"aliases": ["dataverse"]}})
        self.assertEqual(self.svcs["dev_keycloak"]["networks"]["dataverse"]["aliases"],
                         ["keycloak.mydomain.com", "keycloak"])

    def test_data_becomes_named_volumes_without_copying(self):
        data = self.svcs["dev_dataverse"]["volumes"][0]
        self.assertEqual(data, {"type": "volume", "source": "app-data", "target": "/dv", "volume": {"nocopy": True}})
        self.assertEqual(self.cfg["volumes"], {"app-data": {}})

    def test_war_stays_a_read_only_bind(self):
        war = self.svcs["dev_dataverse"]["volumes"][1]
        self.assertEqual(war["type"], "bind")
        self.assertTrue(war["read_only"])

    def test_refuses_to_build_images_ci_did_not(self):
        images = {k: v for k, v in IMAGES.items() if k != "gdcc/keycloak:latest"}
        with self.assertRaisesRegex(DvprError, "builds image gdcc/keycloak:latest"):
            compose.rewrite(config(), src_dir=SRC, image_map=images)


class LookupTest(unittest.TestCase):
    def test_ports_and_services(self):
        cfg = compose.rewrite(config(), src_dir=SRC, image_map=IMAGES)
        self.assertEqual(compose.published_ports(cfg), [("dev_dataverse", 8080, "", 8080)])
        self.assertEqual(compose.service_with_image(cfg, "dvpr-1/gdcc/dataverse:unstable"), "dev_dataverse")
        self.assertEqual(compose.service_running(cfg, "bootstrap.sh"), "dev_bootstrap")


if __name__ == "__main__":
    unittest.main()
