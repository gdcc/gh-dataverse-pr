import io
import json
import tarfile
import unittest

from dataverse_pr import compose, images, ports, stack


def in_use_none(port, ip):
    return False


class OffsetTest(unittest.TestCase):
    PORTS = [("dataverse", 8080, "", 8080), ("postgres", 5432, "", 5432), ("smtp", 25, "", 25)]

    def test_first_stack_keeps_the_compose_files_ports(self):
        self.assertEqual(ports.find_offset(self.PORTS, set(), in_use_none), 0)

    def test_claimed_ports_move_every_port_by_the_same_step(self):
        self.assertEqual(ports.find_offset(self.PORTS, {8080}, in_use_none), 10000)
        self.assertEqual(ports.find_offset(self.PORTS, {8080, 18080}, in_use_none), 20000)

    def test_a_port_held_by_another_program_counts(self):
        self.assertEqual(ports.find_offset(self.PORTS, set(), lambda p, ip: p == 5432), 10000)

    def test_preferred_offset_first(self):
        self.assertEqual(ports.find_offset(self.PORTS, set(), in_use_none, prefer=20000), 20000)

    def test_never_past_65535(self):
        self.assertEqual(ports.offsets([("x", 50000, "", 1)]), [0, 10000])
        self.assertIsNone(ports.find_offset([("x", 50000, "", 1)], {50000, 60000}, in_use_none))


class ShiftPortsTest(unittest.TestCase):
    def config(self):
        return {"services": {
            "dataverse": {"ports": [{"target": 8080, "published": "8080"}],
                          "command": ["-Ddataverse.files.s3.custom-endpoint-url=http://s3.localhost:4566"],
                          "environment": {"DATAVERSE_MAIL_SYSTEM_EMAIL": "dataverse@localhost"}},
            "keycloak": {"ports": [{"target": 8090, "published": "8090"}],
                         "environment": ["KC_HOSTNAME=http://localhost:8000"]},
            "proxy": {"ports": [{"target": 80, "published": "8000"}]},
            "localstack": {"ports": [{"target": 4566, "published": "4566"}]},
            "previewers": {"ports": [{"target": 9080, "published": "9080"}],
                           "environment": {"PREVIEWERS_PROVIDER_URL": "http://localhost:9080",
                                           "OTHER": "http://localhost:1234"}},
        }}

    def test_offset_zero_changes_nothing(self):
        self.assertEqual(compose.shift_ports(self.config(), 0), self.config())

    def test_published_ports_and_browser_urls_move(self):
        cfg = compose.shift_ports(self.config(), 10000)
        svc = cfg["services"]
        self.assertEqual(sorted(p[1] for p in compose.published_ports(cfg)), [14566, 18000, 18080, 18090, 19080])
        self.assertEqual(svc["keycloak"]["environment"], ["KC_HOSTNAME=http://localhost:18000"])
        self.assertEqual(svc["previewers"]["environment"]["PREVIEWERS_PROVIDER_URL"], "http://localhost:19080")

    def test_container_side_names_and_unpublished_ports_stay(self):
        svc = compose.shift_ports(self.config(), 10000)["services"]
        self.assertEqual(svc["dataverse"]["command"], ["-Ddataverse.files.s3.custom-endpoint-url=http://s3.localhost:4566"])
        self.assertEqual(svc["dataverse"]["environment"]["DATAVERSE_MAIL_SYSTEM_EMAIL"], "dataverse@localhost")
        self.assertEqual(svc["previewers"]["environment"]["OTHER"], "http://localhost:1234")
        self.assertEqual(svc["dataverse"]["ports"][0]["target"], 8080)


class RetagTest(unittest.TestCase):
    def archive(self, files):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as t:
            for name, data in files.items():
                info = tarfile.TarInfo(name)
                info.size = len(data)
                t.addfile(info, io.BytesIO(data))
        buf.seek(0)
        return buf

    def test_names_in_both_archive_formats_get_the_prefix(self):
        src = self.archive({
            "index.json": json.dumps({"manifests": [{"annotations": {
                "io.containerd.image.name": "docker.io/gdcc/dataverse:unstable",
                "org.opencontainers.image.ref.name": "unstable"}}]}).encode(),
            "manifest.json": json.dumps([{"RepoTags": ["gdcc/dataverse:unstable"], "Layers": ["blobs/x"]}]).encode(),
            "repositories": json.dumps({"gdcc/dataverse": {"unstable": "abc"}}).encode(),
            "blobs/sha256/x": b"layer bytes",
        })
        out = io.BytesIO()
        images.retag_stream(src, out, "dvpr-1/")
        out.seek(0)
        with tarfile.open(fileobj=out) as t:
            read = {m.name: t.extractfile(m).read() for m in t if m.isfile()}
        index = json.loads(read["index.json"])["manifests"][0]["annotations"]
        self.assertEqual(index["io.containerd.image.name"], "docker.io/dvpr-1/gdcc/dataverse:unstable")
        self.assertEqual(index["org.opencontainers.image.ref.name"], "unstable")
        self.assertEqual(json.loads(read["manifest.json"])[0]["RepoTags"], ["dvpr-1/gdcc/dataverse:unstable"])
        self.assertEqual(json.loads(read["repositories"]), {"dvpr-1/gdcc/dataverse": {"unstable": "abc"}})
        self.assertEqual(read["blobs/sha256/x"], b"layer bytes")

    def test_official_images_lose_library(self):
        self.assertEqual(images._rename("docker.io/library/postgres:17", "dvpr-1/"), "docker.io/dvpr-1/postgres:17")


if __name__ == "__main__":
    unittest.main()


class SiteUrlTest(unittest.TestCase):
    def test_a_moved_stack_is_told_its_address(self):
        app = {"environment": {"DATAVERSE_DB_HOST": "postgres"}}
        stack._give_site_url(app, "http://localhost:18080", {})
        self.assertEqual(app["environment"]["DATAVERSE_SITEURL"], "http://localhost:18080")

    def test_list_environments_work_too(self):
        app = {"environment": ["DATAVERSE_DB_HOST=postgres"]}
        stack._give_site_url(app, "http://localhost:18080", {})
        self.assertIn("DATAVERSE_SITEURL=http://localhost:18080", app["environment"])

    def test_an_address_the_compose_file_or_ci_sets_is_kept(self):
        app = {"environment": {"dataverse_siteurl": "http://localhost:18080"}}
        stack._give_site_url(app, "http://localhost:18080", {})
        self.assertEqual(list(app["environment"]), ["dataverse_siteurl"])
        app = {"environment": {}}
        stack._give_site_url(app, "http://localhost:18080", {":SiteUrl": "http://localhost:18080"})
        self.assertEqual(app["environment"], {})
