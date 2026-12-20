"""Finding a pull request's or branch's build artifact and fetching files from its commit, through the gh CLI."""
from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Union

from .util import DvprError, run, say

DEFAULT_REPO = "IQSS/dataverse"
# Uploaded by the "Build Containers" job of IQSS/dataverse's .github/workflows/dataverse_tests.yml
ARTIFACT = "dataverse-build"


class NotFound(DvprError):
    pass


class NoArtifact(DvprError):
    """CI has no images to reuse for this PR. reason is one of the REASON_* values."""

    def __init__(self, reason: str, message: str, hint: str = "") -> None:
        super().__init__(message, hint)
        self.reason = reason


REASON_NO_RUNS = "no-runs"
REASON_BUILDING = "building"
REASON_APPROVAL = "needs-approval"
REASON_EXPIRED = "expired"
REASON_NOT_PRODUCED = "not-produced"


def api(path: str, *, raw: bool = False):
    """GET a GitHub API path. Returns parsed JSON, or bytes with raw=True."""
    cmd = ["gh", "api", path]
    if raw:
        cmd += ["-H", "Accept: application/vnd.github.raw"]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        err = proc.stderr.decode(errors="replace").strip()
        # 422 is what GitHub answers for a commit it doesn't have
        if "HTTP 404" in err or "HTTP 422" in err:
            raise NotFound(f"Not found on GitHub: {path}")
        raise DvprError(f"GitHub API request failed: {path}\n{err}",
                        hint="Check that you're logged in with: gh auth status")
    return proc.stdout if raw else json.loads(proc.stdout)


@dataclass
class PullRequest:
    repo: str
    number: int
    title: str
    state: str
    merged: bool
    head_sha: str
    url: str
    base_ref: str = ""  # the branch it merges into, such as develop


def get_pr(repo: str, number: int) -> PullRequest:
    try:
        data = api(f"repos/{repo}/pulls/{number}")
    except NotFound:
        raise DvprError(f"{repo} has no pull request #{number}.", code="not_found") from None
    return PullRequest(
        repo=repo,
        number=number,
        title=data["title"],
        state=data["state"],
        merged=bool(data.get("merged_at")),
        head_sha=data["head"]["sha"],
        url=data["html_url"],
        base_ref=data.get("base", {}).get("ref", ""),
    )


@dataclass
class Branch:
    repo: str
    name: str
    title: str  # the head commit's subject line
    head_sha: str
    url: str
    base_ref: str = ""  # a branch has none


def get_branch(repo: str, name: str) -> Branch:
    try:
        data = api(f"repos/{repo}/branches/{name}")
    except NotFound:
        raise DvprError(f"{repo} has no branch {name}.", code="not_found") from None
    commit = data["commit"]
    return Branch(
        repo=repo,
        name=name,
        title=commit["commit"]["message"].split("\n", 1)[0],
        head_sha=commit["sha"],
        url=f"https://github.com/{repo}/tree/{name}",
    )


# What a stack is built from
Source = Union[PullRequest, Branch]


@dataclass
class Build:
    run_id: int
    run_url: str
    workflow: str
    size_bytes: int
    expires_at: str


def find_build(pr: Source) -> Build:
    """The newest unexpired dataverse-build artifact from CI's runs on the PR's or branch's head commit.

    A PR's images come from its pull_request runs, which build its merge commit; a branch's from the
    push runs on its head. Raises NoArtifact saying why there is none, in one sentence, with at most
    a link as its hint.
    """
    event = "pull_request" if isinstance(pr, PullRequest) else "push"
    runs = api(f"repos/{pr.repo}/actions/runs?head_sha={pr.head_sha}&event={event}&per_page=100")
    runs = sorted(runs["workflow_runs"], key=lambda r: r["created_at"], reverse=True)
    if not runs:
        raise NoArtifact(REASON_NO_RUNS, "No CI-built images: CI hasn't run on this commit.")

    building, expired = [], []
    for wf_run in runs:
        artifacts = api(f"repos/{pr.repo}/actions/runs/{wf_run['id']}/artifacts?name={ARTIFACT}")["artifacts"]
        live = [a for a in artifacts if not a["expired"]]
        if live:
            art = live[0]
            return Build(
                run_id=wf_run["id"],
                run_url=wf_run["html_url"],
                workflow=wf_run["name"],
                size_bytes=art["size_in_bytes"],
                expires_at=art["expires_at"],
            )
        if artifacts:
            expired.append((wf_run, artifacts[0]))
        elif wf_run["status"] != "completed":
            building.append(wf_run)

    if building:
        raise NoArtifact(REASON_BUILDING, "No CI-built images yet: CI is still building this commit.",
                         hint=building[0]["html_url"])
    if expired:
        wf_run, art = expired[0]
        raise NoArtifact(REASON_EXPIRED, f"No CI-built images: they expired on {art['expires_at'][:10]}.",
                         hint=f"Re-run CI to rebuild them: {wf_run['html_url']}")
    if any(r["conclusion"] == "action_required" for r in runs):
        raise NoArtifact(REASON_APPROVAL, "No CI-built images: CI is waiting for a maintainer to approve it.",
                         hint=pr.url)
    failed = [r for r in runs if r["conclusion"] not in ("success", "skipped", "neutral")]
    if failed:
        raise NoArtifact(REASON_NOT_PRODUCED, "No CI-built images: CI failed on this commit.",
                         hint=failed[0]["html_url"])
    raise NoArtifact(REASON_NOT_PRODUCED, "No CI-built images: CI didn't save any for this commit.")


# Uploaded by the unit-test job of IQSS/dataverse's .github/workflows/maven_unit_test.yml, for every PR
# (forks included) and branch push, kept 3 days: the compiled target/ directory and the io/gdcc
# modules it installed. CI's own image build reuses it (dataverse_tests.yml, use-maven-build).
JAVA_ARTIFACT = "java-artifacts"
_CHECKOUT_SHA = re.compile(r"git log -1 --format=%H\s*\n\S*\s*([0-9a-f]{40})\b")
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


@dataclass
class JavaBuild:
    run_id: int
    run_url: str
    commit: str  # the commit CI checked out and compiled: for a PR, its merge commit at the time


def job_log(repo: str, job_id: int) -> str:
    proc = subprocess.run(["gh", "api", f"repos/{repo}/actions/jobs/{job_id}/logs", "--allow-escape-sequences"],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        return ""
    return _ANSI.sub("", proc.stdout.decode(errors="replace"))


def checkout_commit(log: str) -> str | None:
    """The commit actions/checkout checked out, from a job's log: it prints `git log -1 --format=%H`."""
    m = _CHECKOUT_SHA.search(log)
    return m.group(1) if m else None


def find_java_build(pr: Source) -> JavaBuild | None:
    """The newest unexpired java-artifacts from CI's runs on the head commit, and the commit it was
    compiled from. None if there's none, or the commit can't be told: then everything is compiled here."""
    event = "pull_request" if isinstance(pr, PullRequest) else "push"
    runs = api(f"repos/{pr.repo}/actions/runs?head_sha={pr.head_sha}&event={event}&per_page=100")
    for wf_run in sorted(runs["workflow_runs"], key=lambda r: r["created_at"], reverse=True):
        artifacts = api(f"repos/{pr.repo}/actions/runs/{wf_run['id']}/artifacts?name={JAVA_ARTIFACT}")["artifacts"]
        if not any(not a["expired"] for a in artifacts):
            continue
        commit = run_commit(pr.repo, wf_run["id"])
        if commit:
            return JavaBuild(run_id=wf_run["id"], run_url=wf_run["html_url"], commit=commit)
    return None


def run_commit(repo: str, run_id: int) -> str | None:
    """The commit a CI run checked out, from its first successful job's log. Every job of a run checks
    out the same one (GITHUB_SHA): for a PR, its merge commit as it was when the run started."""
    jobs = api(f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=100")["jobs"]
    for job in jobs:
        if job.get("conclusion") != "success":
            continue
        commit = checkout_commit(job_log(repo, job["id"]))
        if commit:
            return commit
    return None


def current_commit(pr: Source) -> str | None:
    """What a build would build now: a PR's test merge commit as GitHub has it today (None while it has
    conflicts), or a branch's head."""
    if isinstance(pr, PullRequest):
        return api(f"repos/{pr.repo}/pulls/{pr.number}").get("merge_commit_sha")
    return pr.head_sha


def download_java(repo: str, java: JavaBuild, dest: Path) -> None:
    run(["gh", "run", "download", str(java.run_id), "-R", repo, "-n", JAVA_ARTIFACT, "-D", str(dest)])


def download(repo: str, build: Build, dest: Path) -> None:
    try:
        run(["gh", "run", "download", str(build.run_id), "-R", repo, "-n", ARTIFACT, "-D", str(dest)])
    except DvprError as e:
        if "HTTP 403" not in e.message:
            raise
        raise DvprError(
            "GitHub refused to download CI's images with this token (HTTP 403).",
            hint="Downloading Actions artifacts needs a token with Actions read access, even on a public "
                 "repository: your `gh auth` login, or GH_TOKEN set to a fine-grained token with public "
                 "repositories read-only. Some organizations also limit fine-grained tokens' lifetime. "
                 "GitHub's message: " + e.message.splitlines()[-1].strip(),
            code="artifact_forbidden") from None


def commit_exists(repo: str, sha: str) -> bool:
    try:
        api(f"repos/{repo}/commits/{sha}")
        return True
    except NotFound:
        return False


_trees: dict[tuple[str, str], dict[str, dict]] = {}

GIT_FILE, GIT_EXECUTABLE = "100644", "100755"


def tree(repo: str, ref: str) -> dict[str, dict]:
    """path -> git tree entry (mode, type, sha) for every file in the commit. Fetched once per commit.

    The git tree, unlike the contents API, has each file's mode: the stack runs scripts such as
    conf/keycloak/setup-spi.sh straight from their mounts, so they must keep their executable bit."""
    key = (repo, ref)
    if key not in _trees:
        data = api(f"repos/{repo}/git/trees/{ref}?recursive=1")
        if data.get("truncated"):
            raise DvprError(f"GitHub truncated the file list of {repo} at {ref[:8]}, so some files can't be found.")
        _trees[key] = {e["path"]: e for e in data["tree"] if e["type"] == "blob"}
    return _trees[key]


def has_file(repo: str, ref: str, path: str) -> bool:
    return path.strip("/") in tree(repo, ref)


def fetch(repo: str, ref: str, path: str, dest_root: Path) -> list[Path]:
    """Fetch a file, or a directory recursively, from the repo at ref into dest_root/path, keeping modes."""
    files = tree(repo, ref)
    path = path.strip("/")
    entries = [e for p, e in files.items() if p == path or p.startswith(path + "/")]
    if not entries:
        raise NotFound(f"{repo} has no {path} at {ref[:8]}.")
    written: list[Path] = []
    for entry in sorted(entries, key=lambda e: e["path"]):
        if entry["mode"] not in (GIT_FILE, GIT_EXECUTABLE):
            raise DvprError(f"Can't fetch {entry['path']} at {ref[:8]}: git mode {entry['mode']} "
                            f"(a symlink or submodule) isn't supported.")
        target = dest_root / entry["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(api(f"repos/{repo}/git/blobs/{entry['sha']}", raw=True))
        target.chmod(0o755 if entry["mode"] == GIT_EXECUTABLE else 0o644)
        written.append(target)
    return written


def read_build_info(path: Path) -> dict[str, str]:
    info = {}
    for line in path.read_text().splitlines():
        key, sep, value = line.partition("=")
        if sep:
            info[key.strip()] = value.strip()
    # pr_head_sha is blank in a branch's (push) artifact
    for key in ("commit", "run_id"):
        if not info.get(key):
            raise DvprError(f"build-info.txt in the {ARTIFACT} artifact has no {key}= line.",
                            hint="The artifact's format changed: see dataverse_tests.yml, step \"Record build info\".")
    return info
