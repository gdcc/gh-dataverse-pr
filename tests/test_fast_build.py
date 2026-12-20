"""The shortcuts that make a local build minutes, and the checks that keep it what CI builds."""
import io
import os
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dataverse_pr import build, github, tarsafe
from dataverse_pr.util import DvprError

LOG = """2026-12-18T15:51:00.3945736Z HEAD is now at 14df151 Merge 280f117f into fa112e1a
2026-12-18T15:51:00.3959344Z ##[endgroup]
2026-12-18T15:51:00.4020472Z [command]/usr/bin/git log -1 --format=%H
2026-12-18T15:51:00.4051900Z 14df1518cc1caac98fed05814bea79ce030ac2ae
"""


class CheckoutCommitTest(unittest.TestCase):
    def test_reads_the_full_sha_checkout_prints(self):
        self.assertEqual(github.checkout_commit(LOG), "14df1518cc1caac98fed05814bea79ce030ac2ae")

    def test_no_sha_no_guess(self):
        self.assertIsNone(github.checkout_commit("HEAD is now at 14df151 Merge ..."))


class BaseReuseTest(unittest.TestCase):
    WANTED = "gdcc/base:6.14-noble-p7.2026.9-j21"
    MINE = {"modules/container-base/pom.xml": "a1", "modules/container-base/src/Dockerfile": "b2"}

    FRESH = ["sha256:os", "sha256:jre"]

    def reuse(self, candidates, theirs, layers=("sha256:os", "sha256:jre", "sha256:payara"), fresh=FRESH):
        with mock.patch.object(build, "local_tree", return_value=self.MINE), \
                mock.patch.object(build, "image_layers", return_value=list(layers)), \
                mock.patch.object(build, "detail"), \
                mock.patch.object(github, "tree", return_value={p: {"sha": s} for p, s in theirs.items()}):
            return build.reusable_base("r", Path("/src"), self.WANTED, candidates, fresh)

    def test_a_base_on_an_older_upstream_image_is_stale(self):
        c = build.BaseCandidate("dvpr-develop/" + self.WANTED, "abc")
        self.assertIsNone(self.reuse([c], self.MINE, layers=("sha256:os", "sha256:OLDjre", "sha256:payara")))

    def test_unknown_freshness_is_stale(self):
        c = build.BaseCandidate("dvpr-develop/" + self.WANTED, "abc")
        self.assertIsNone(self.reuse([c], self.MINE, fresh=None))

    def test_same_tag_and_files_is_reused(self):
        c = build.BaseCandidate("dvpr-develop/" + self.WANTED, "abc")
        self.assertEqual(self.reuse([c], {**self.MINE, "src/main/Other.java": "zz"}), c)

    def test_a_changed_file_is_built(self):
        c = build.BaseCandidate("dvpr-develop/" + self.WANTED, "abc")
        changed = dict(self.MINE, **{"modules/container-base/src/Dockerfile": "XX"})
        self.assertIsNone(self.reuse([c], changed))

    def test_another_tag_is_built(self):
        c = build.BaseCandidate("dvpr-develop/gdcc/base:6.13-noble-p7.2026.9-j21", "abc")
        self.assertIsNone(self.reuse([c], self.MINE))

    def test_a_candidate_without_a_commit_is_skipped(self):
        self.assertIsNone(self.reuse([build.BaseCandidate("dvpr-develop/" + self.WANTED, "")], self.MINE))


def make_tar(path, members):
    with tarfile.open(path, "w") as t:
        for name, kind in members:
            info = tarfile.TarInfo(name)
            if kind == "dir":
                info.type = tarfile.DIRTYPE
                t.addfile(info)
            elif kind == "link":
                info.type = tarfile.SYMTYPE
                info.linkname = "/etc/passwd"
                t.addfile(info)
            else:
                info.size = len(kind)
                t.addfile(info, io.BytesIO(kind))


class TarSafeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_restores_ci_output_into_the_checkout_and_maven_repo(self):
        arch = self.dir / "a"
        arch.mkdir()
        make_tar(arch / "java-builddir.tar", [("target/", "dir"), ("target/classes/A.class", b"x"),
                                             ("elsewhere.txt", b"no")])
        make_tar(arch / "java-m2-selection.tar", [
            ("home/runner/.m2/repository/io/gdcc/dataverse-spi/2.1.0-M1/dataverse-spi-2.1.0-M1.jar", b"j")])
        src, m2 = self.dir / "src", self.dir / "m2"
        build.restore_java(arch, src, m2)
        self.assertEqual((src / "target/classes/A.class").read_bytes(), b"x")
        self.assertFalse((src / "elsewhere.txt").exists())
        self.assertTrue((m2 / "io/gdcc/dataverse-spi/2.1.0-M1/dataverse-spi-2.1.0-M1.jar").exists())

    def test_refuses_paths_that_climb_out(self):
        make_tar(self.dir / "bad.tar", [("target/../../evil", b"x")])
        with self.assertRaises(DvprError):
            tarsafe.extract(self.dir / "bad.tar", self.dir / "out")
        self.assertFalse((self.dir / "evil").exists())

    def test_refuses_links(self):
        make_tar(self.dir / "link.tar", [("target/passwd", "link")])
        with self.assertRaises(DvprError):
            tarsafe.extract(self.dir / "link.tar", self.dir / "out")


class CacheTest(unittest.TestCase):
    def test_cache_is_the_tools_own_never_m2(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"XDG_CACHE_HOME": tmp}):
            self.assertEqual(build.maven_repo(), Path(tmp) / "gh-dataverse-pr" / "m2")
        self.assertNotIn(".m2", str(build.maven_repo()))

    def test_a_prs_own_modules_never_stay_for_the_next_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            m2 = Path(tmp)
            for keep in ("io/gdcc/xoai-common/1.0/x.jar", "org/apache/x/1/x.jar"):
                (m2 / keep).parent.mkdir(parents=True)
                (m2 / keep).write_text("")
            for gone in ("io/gdcc/dataverse-spi/2.1.0-M1/s.jar", "edu/harvard/iq/dataverse/6.13/d.war"):
                (m2 / gone).parent.mkdir(parents=True)
                (m2 / gone).write_text("")
            build.purge_private(m2)
            self.assertTrue((m2 / "io/gdcc/xoai-common").exists())
            self.assertTrue((m2 / "org/apache/x").exists())
            self.assertFalse((m2 / "io/gdcc/dataverse-spi").exists())
            self.assertFalse((m2 / "edu/harvard/iq/dataverse").exists())

    def test_maven_always_rechecks_snapshots(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(build, "step"), \
                mock.patch.object(build, "ok"), mock.patch("subprocess.Popen") as popen:
            popen.return_value.wait.return_value = 0
            build.maven(Path(tmp), Path(tmp) / "m2", Path(tmp) / "log", "x", "package")
        self.assertIn("-U", popen.call_args.args[0])

    def test_native_platform(self):
        for arch, platform in (("x86_64", "linux/amd64"), ("aarch64", "linux/arm64"), ("riscv64", None)):
            with mock.patch.object(build, "run", return_value=mock.Mock(stdout=arch.encode())):
                self.assertEqual(build.native_platform(), platform)



class FreshClassesTest(unittest.TestCase):
    JAVA = github.JavaBuild(run_id=1, run_url="u", commit="14df1518cc1caac98fed05814bea79ce030ac2ae")

    def fresh(self, current):
        from dataverse_pr import stack
        with mock.patch.object(github, "find_java_build", return_value=self.JAVA), \
                mock.patch.object(github, "current_commit", return_value=current), \
                mock.patch.object(stack, "detail"):
            return stack.fresh_java_build(mock.Mock())

    def test_classes_of_todays_commit_are_used(self):
        self.assertEqual(self.fresh(self.JAVA.commit), self.JAVA)

    def test_classes_of_an_older_merge_are_stale(self):
        self.assertIsNone(self.fresh("7265744232d6b382aeb6af81004e817f30bb01ba"))

    def test_a_pr_with_conflicts_has_no_merge_to_match(self):
        self.assertIsNone(self.fresh(None))


if __name__ == "__main__":
    unittest.main()


class CiBehindTest(unittest.TestCase):
    PR = github.PullRequest(repo="r", number=13005, title="t", state="open", merged=False,
                            head_sha="280f117f", url="u", base_ref="develop")
    BUILD = github.Build(run_id=1, run_url="u", workflow="w", size_bytes=1, expires_at="x")

    def behind(self, built, today, pr=PR):
        from dataverse_pr import stack
        with mock.patch.object(github, "run_commit", return_value=built), \
                mock.patch.object(github, "current_commit", return_value=today):
            return stack._ci_is_behind(pr, self.BUILD)

    def test_ci_built_an_older_merge(self):
        self.assertEqual(self.behind("14df1518", "72657442"), "72657442")

    def test_ci_built_todays(self):
        self.assertIsNone(self.behind("72657442", "72657442"))

    def test_unknown_is_not_reported(self):
        self.assertIsNone(self.behind(None, "72657442"))
        self.assertIsNone(self.behind("14df1518", None))

    def test_a_branch_builds_its_head(self):
        branch = github.Branch(repo="r", name="develop", title="t", head_sha="abc", url="u")
        self.assertIsNone(self.behind("x", "y", pr=branch))


class BaseTagTest(unittest.TestCase):
    def test_parse_version_as_the_plugin_does(self):
        v = build.parsed_version("6.13")
        self.assertEqual((v["majorVersion"], v["nextMinorVersion"]), ("6", "14"))
        self.assertEqual(build.parsed_version("6.14.1-SNAPSHOT")["nextIncrementalVersion"], "2")
        self.assertEqual(build.parsed_version("not a version"), {})

    def test_the_tag_maven_leaves_unresolved_is_resolved(self):
        answers = {"base.image": "gdcc/base:${parsedVersion.majorVersion}.${parsedVersion.nextMinorVersion}-noble-p7.2026.9-j21",
                   "project.version": "6.13"}
        with mock.patch.object(build, "evaluate", side_effect=lambda src, m2, log, expr, pom=None, **k: answers[expr]):
            self.assertEqual(build.expected_base_image(Path("/s"), Path("/m"), Path("/l")),
                             "gdcc/base:6.14-noble-p7.2026.9-j21")

    def test_an_unknown_placeholder_means_no_name(self):
        with mock.patch.object(build, "evaluate", return_value="gdcc/base:${something.else}"):
            self.assertIsNone(build.expected_base_image(Path("/s"), Path("/m"), Path("/l")))
