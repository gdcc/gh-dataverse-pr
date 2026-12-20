"""up, down, delete and status: one PR's (or branch's) Dataverse stack, from its CI artifact to nothing left behind.

`down` only stops a stack's containers: its data, images and ports stay, and `up` starts it again.
`delete` removes everything below.

Everything a PR's stack leaves on the machine is one of:
  - its working directory, $XDG_STATE_HOME/gh-dataverse-pr/pr-<N> (state.json, compose.json, conf files, WAR)
  - Docker containers, volumes and networks of Compose project dvpr-<N>
  - images tagged dvpr-<N>/..., and public images (postgres, solr...) that weren't here before `up`
  - after a local build: the build cache records and buildx builders it created (see build.py)
A branch's stack is the same with its name in place of the number: branch-develop, dvpr-develop.
Several stacks can run at once: the first keeps the compose file's ports, the others move them up
(ports.py).
`delete` removes all of them. state.json is written before anything else is created, so `delete` works
after a failed or interrupted `up` too.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import time
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import build, ci_settings, compose, contract, doctor, github, images, isolation, lock, ports as portmap
from .doctor import port_in_use
from .util import GREEN, ORANGE, RED, DvprError, Key, ask, detail, label, ok, paint, run, say, slug, step, warn

READY_TIMEOUT = 15 * 60
APP_PORT = 8080  # Dataverse's HTTP port inside its container


def state_root() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(Path.home(), ".local", "state")
    return Path(base) / "gh-dataverse-pr"


def project_name(pr: Key) -> str:
    return f"dvpr-{slug(pr)}"


def state_dir(pr: Key) -> Path:
    return state_root() / (f"pr-{pr}" if isinstance(pr, int) else f"branch-{slug(pr)}")


@dataclass
class State:
    repo: str
    pr: Key  # a PR's number, or a branch's name
    title: str = ""
    project: str = ""
    run_url: str = ""
    commit: str = ""
    url: str = ""
    app_service: str = ""
    # Host ports this PR's stack claims. Written under the lock before they're used, so no other
    # `up` takes them; released by `down` (a stopped stack claims none) and `delete`.
    ports: list[int] = field(default_factory=list)
    # How far this stack's ports are moved from the compose file's, to run beside other stacks
    port_offset: int = 0
    # What this stack's compose file shares with other stacks (isolation.shared): it then runs alone
    shared: list[str] = field(default_factory=list)
    # localhost URLs left at the usual ports after they moved (isolation.stray_urls)
    stray_urls: list[str] = field(default_factory=list)
    # "ci": images from the PR's CI artifact; "local": built on this machine
    source: str = "ci"
    build_label: str = ""
    # What a local build reused instead of building (CI's compiled classes, another stack's base image)
    build_reused: list[str] = field(default_factory=list)
    # Today's commit, when the CI images in use were built from an older one (the base branch moved)
    newer_commit: str = ""
    # Public images that `up` pulled, so `down` removes them again
    pulled_images: list[str] = field(default_factory=list)
    # The person's own gdcc/* images before up replaced their names; put back by `down` if up was
    # interrupted before it could (restore_pending)
    restore_tags: dict[str, str] = field(default_factory=dict)
    restore_pending: bool = False
    # What a local build left in Docker besides images
    build_cache: list[str] = field(default_factory=list)
    build_containers: list[str] = field(default_factory=list)
    build_volumes: list[str] = field(default_factory=list)
    build_images: list[str] = field(default_factory=list)
    ready: bool = False
    # The `up` process building this stack's images, while it does: a build whose process is gone
    # (failed or interrupted) doesn't hold up the next one
    build_pid: int = 0
    # The `up` process starting this stack: while it's alive and the stack isn't ready, it's starting
    up_pid: int = 0
    # Where CI's settings came from when the built commit has no start-dataverse-stack action:
    # the base branch, which the person agreed to. Empty when they came from the commit itself.
    settings_from: str = ""
    base_ref: str = ""
    base_settings_ok: bool = False
    # Stopped by `down`: containers, data and images are all there, and `up` starts them again
    stopped: bool = False
    # Started with --beside: allowed to run next to another stack, on other ports
    beside: bool = False
    # CI's admin settings for the stack, at the compose file's own ports: moved with the stack's ports
    # and applied again when a restart moves them
    admin_settings: dict[str, str] = field(default_factory=dict)

    @property
    def workdir(self) -> Path:
        return state_dir(self.pr)

    @property
    def compose_json(self) -> Path:
        return self.workdir / "compose.json"

    @property
    def compose_base_json(self) -> Path:
        """The compose file as rewritten for this stack, at its own ports: compose.json is this, moved."""
        return self.workdir / "compose.base.json"

    def save(self) -> None:
        self.workdir.mkdir(parents=True, exist_ok=True)
        (self.workdir / "state.json").write_text(json.dumps(asdict(self), indent=2) + "\n")

    @classmethod
    def load(cls, pr: Key) -> State | None:
        return cls.read(state_dir(pr) / "state.json")

    @classmethod
    def read(cls, path: Path) -> State | None:
        if not path.exists():
            return None
        return cls(**json.loads(path.read_text()))


def all_states() -> list[State]:
    root = state_root()
    if not root.is_dir():
        return []
    found = []
    for d in sorted([*root.glob("pr-*"), *root.glob("branch-*")]):
        try:
            state = State.read(d / "state.json")
        except (ValueError, json.JSONDecodeError, TypeError):
            continue
        if state:
            found.append(state)
    return found


def check_docker() -> None:
    if run(["docker", "info"], check=False).returncode != 0:
        raise DvprError("Can't reach Docker.", hint="Is the Docker daemon running, and can you use it without sudo?",
                        code="docker_unavailable")
    if run(["docker", "compose", "version"], check=False).returncode != 0:
        raise DvprError("Docker Compose isn't installed (docker compose version failed).", code="docker_unavailable")


def api_version(url: str) -> str | None:
    try:
        with urllib.request.urlopen(f"{url}/api/info/version", timeout=5) as resp:
            data = json.load(resp)
    except Exception:
        return None
    if data.get("status") == "OK":
        return data.get("data", {}).get("version", "?")
    return None


# ---------------------------------------------------------------------------------------------
# up
# ---------------------------------------------------------------------------------------------

def _check_no_leftover(number: Key) -> None:
    """Call under the lock when claiming."""
    if State.load(number):
        raise DvprError(f"{label(number)} has a stack left over from an earlier run that didn't finish.",
                        hint=f"Remove it with: gh dataverse-pr delete {number}", code="leftover_stack")


SITE_URL_ENV = "DATAVERSE_SITEURL"


def _give_site_url(app: dict, url: str, admin_settings: dict[str, str]) -> None:
    """Dataverse puts its own address in links, exports and mail, and without one set it assumes
    http://localhost:8080: on a moved stack, that's another stack. Give it its real one, unless the
    compose file or CI's settings already do (shift_ports has moved theirs)."""
    if compose.env_value(app, SITE_URL_ENV) is not None or compose.env_value(app, "dataverse.siteUrl") is not None:
        return
    if any(k.lower() == ":siteurl" for k in admin_settings):
        return
    compose.set_env(app, SITE_URL_ENV, url)


def _check_isolated(state: State) -> None:
    """A stack whose compose file shares something with other stacks (isolation.py) runs alone.
    Call under the lock when claiming."""
    others = [s for s in all_states() if s.pr != state.pr]
    if not others:
        return
    sharing = next((s for s in others if s.shared), None)
    if sharing:
        raise DvprError(f"{label(sharing.pr)}'s stack shares part of this machine with any other stack: "
                        + "; ".join(sharing.shared) + ".",
                        hint=f"Run it alone: stop it first with gh dataverse-pr down {sharing.pr}.", code="not_isolated")
    if state.shared:
        raise DvprError(f"{label(state.pr)}'s compose file shares part of this machine with other stacks: "
                        + "; ".join(state.shared) + ".",
                        hint="It can only run alone: take the other stacks down first ("
                             + ", ".join(str(s.pr) for s in others) + ").", code="not_isolated")


def _check_no_other_build(number: Key, *, local: bool) -> None:
    """Two local builds at once would mix up each other's images: both produce gdcc/dataverse:unstable
    and the like before `up` gives them per-PR names. Call under the lock when claiming."""
    if not local:
        return
    building = [s for s in all_states() if s.pr != number and is_building(s)]
    if building:
        raise DvprError(f"{label(building[0].pr)} is building its images on this machine; one build runs at a time.",
                        hint="Wait for it to finish, then run up again.", code="other_build_running")


def _alive(pid: int) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def is_building(state: State) -> bool:
    """A local build still running: its `up` process is alive and hasn't finished the images."""
    return state.source == "local" and not state.commit and _alive(state.build_pid)


ONE_AT_A_TIME = ("Dataverse's test suites and its sign-on reach Keycloak at localhost:8090 and LocalStack at "
                 "localhost:4566 whatever port Dataverse is on, so a second stack's logins, tokens and uploads "
                 "would reach the first one's.")


def running_others(number: Key) -> list[State]:
    """The other stacks that are running (finished starting, not stopped), or starting: their `up` is
    still alive. One whose `up` died before it finished is a leftover, not a running stack: it doesn't
    block, and the port check still sees any of its containers that hold a standard port."""
    return [s for s in all_states() if s.pr != number and not s.stopped and s.ports
            and (s.ready or _alive(s.up_pid))]


def _check_alone(number: Key, beside: bool) -> None:
    """One stack at a time, unless --beside."""
    others = running_others(number)
    if others and not beside:
        names = " and ".join(label(s.pr) for s in others)
        raise DvprError(f"{names} {'is' if len(others) == 1 else 'are'} running, and only one stack runs at a "
                        f"time: {ONE_AT_A_TIME}",
                        hint="Stop it first, keeping its data: "
                             + "; ".join(f"gh dataverse-pr down {s.pr}" for s in others)
                             + ". In an emergency, --beside starts this one on other ports.",
                        code="other_stack_up")


def claimed_ports(except_pr: Key) -> dict[int, Key]:
    """host port -> PR, for every other PR's claim. A stack stopped with `down` claims none: the next
    `up` takes the usual ports, and the stopped one starts again only once they're free."""
    return {port: s.pr for s in all_states() if s.pr != except_pr and not s.stopped for port in s.ports}


def _claim_ports(state: State, ports: list[tuple[str, int, str, int]]) -> None:
    """Claim the PR's ports, as the compose file publishes them, and save its state. Call with the lock held.

    If another stack has claimed any of them, or another program holds one, all of them move up by
    the same step (ports.py), and the state records how far. A stack that has claimed before keeps
    its step if it can. A claim is what stops another `up` taking a port before this one's stack
    binds it. The live check catches programs outside this tool, such as your own docker-compose-dev.yml stack."""
    others = claimed_ports(state.pr)
    mine = set(state.ports)
    in_use = lambda port, ip: port not in mine and port_in_use(port, ip)  # noqa: E731
    if not state.beside:
        _check_alone(state.pr, False)
        busy = [f"{port} for {svc} (held by {doctor.holder(port)})" for svc, port, ip, _ in ports if in_use(port, ip)]
        if busy:
            leftovers = [s.pr for s in all_states() if s.pr != state.pr and not s.ready and not _alive(s.up_pid)]
            hint = ("An interrupted up left a stack: remove it with "
                    + "; ".join(f"gh dataverse-pr delete {t}" for t in leftovers) + "." if leftovers else
                    "Free them (gh dataverse-pr doctor says by what).")
            raise DvprError("The standard ports are in use: " + ", ".join(busy),
                            hint=hint + " In an emergency, --beside starts this stack on other ports.",
                            code="ports_busy")
        state.port_offset = 0
        state.ports = sorted({port for _, port, _, _ in ports})
        state.save()
        return
    offset = portmap.find_offset(ports, others, in_use, prefer=state.port_offset if state.ports else None)
    if offset is None:
        taken = [f"{port} (claimed by {label(others[port])})" for _, port, _, _ in ports if port in others]
        taken += [f"{port} for {svc} (held by {doctor.holder(port)})"
                  for svc, port, ip, _ in ports if port not in others and port_in_use(port, ip)]
        raise DvprError("Ports in use: " + ", ".join(taken),
                        hint="Every free set of ports was tried. Take another stack down first.", code="ports_busy")
    if offset != state.port_offset and state.ports:
        warn(f"Ports {', '.join(map(str, state.ports))} were taken meanwhile: moving this stack's ports.")
    state.port_offset = offset
    state.ports = sorted({port for _, port, _, _ in portmap.shifted(ports, offset)})
    state.save()

class Declined(DvprError):
    """CI has no images and the person (or a program, by not passing --auto-approve) declined a local build."""


def own_version(state: State) -> str | None:
    """The Dataverse version at the stack's URL, if that answer can be this stack's. A stack stopped with
    `down` has no running Dataverse: when its URL answers, another stack on the same ports is answering."""
    if state.stopped or not state.url:
        return None
    return api_version(state.url)


def is_up(state: State | None) -> bool:
    return bool(state and state.ready and own_version(state))


def _settings_question(label_: str, commit: str, base_ref: str) -> str:
    return (f"{label_}'s commit {commit[:8]} has no {ci_settings.ACTION_PATH}: it's older than CI's current "
            f"setup, so this tool can't tell how CI configured its stack. It can use {base_ref}'s CI settings "
            f"instead, but they're for newer code: settings may be missing or wrong, and test results on this "
            f"stack aren't what CI would have got. Use {base_ref}'s settings anyway?")


def _confirm_base_settings(label_: str, commit: str, base_ref: str, base_settings: bool) -> None:
    """The commit has no CI settings: say why the base branch's are a poor stand-in, and stop unless the
    person says yes. --auto-approve doesn't answer this: only --base-settings or a typed yes."""
    if not base_ref:
        raise DvprError(f"{label_}'s commit {commit[:8]} has no {ci_settings.ACTION_PATH}, and a branch has no "
                        "base branch to take CI's settings from.", code="no_ci_settings")
    warn(f"No CI settings at {commit[:8]}.")
    if not ask(_settings_question(label_, commit, base_ref), auto_approve=base_settings, flag="--base-settings"):
        raise DvprError("Nothing was started.", code="no_ci_settings",
                        hint=f"Pass --base-settings to start it with {base_ref}'s CI settings anyway.")


def _ci_is_behind(pr: github.Source, ci_build: github.Build) -> str | None:
    """Today's commit, if CI built its images from an older one: a PR's merge commit from before its
    base branch moved. None when they match, or it can't be told."""
    if not isinstance(pr, github.PullRequest):
        return None  # a branch's run builds its head, which find_build matched
    try:
        built, today = github.run_commit(pr.repo, ci_build.run_id), github.current_commit(pr)
    except DvprError:
        return None
    return today if built and today and built != today else None


def up(repo: str, number: Key, *, auto_approve: bool = False, replace: bool = False,
       base_settings: bool = False, build_locally: bool = False, beside: bool = False) -> State:
    """Start the PR's or branch's stack and return its state. Raises Declined if nothing was started
    because a local build was needed and declined. With replace, a stack this target left behind by a
    run that didn't finish is removed first; a healthy one is reused either way."""
    existing = State.load(number)
    if existing and build_locally and (existing.ready or is_up(existing)):
        raise DvprError(f"{label(number)} already has a stack ({existing.url}), from "
                        f"{'a local build' if existing.source == 'local' else 'CI'}: --build-locally builds a new one.",
                        hint=f"Remove the one there first: gh dataverse-pr delete {number}", code="stack_exists")
    if is_up(existing):
        ok(f"{label(number)} is already up at {existing.url}")
        return existing
    _check_alone(number, beside)  # before anything is downloaded or built; again when ports are claimed
    if existing and existing.ready and existing.compose_json.exists():
        return _restart(existing, beside)
    if existing and replace:
        warn(f"{label(number)} has a stack left over from an earlier run: removing it first (--replace).")
        delete(repo, number)
    _check_no_leftover(number)  # again under the lock, before claiming ports

    if isinstance(number, int):
        pr = github.get_pr(repo, number)
        step(f"PR #{number}: {pr.title}")
        if pr.state != "open":
            warn(f"PR #{number} is {'merged' if pr.merged else 'closed'}.")
    else:
        pr = github.get_branch(repo, number)
        step(f"{number} at {pr.head_sha[:8]}: {pr.title}")

    if not doctor.report(doctor.run_checks(repo, pr.head_sha, f"{label(number)}'s head", state_root())):
        raise DvprError("This machine isn't ready: fix the lines above, then run up again.", code="machine_not_ready")

    # Asked before any download or build. A merged or conflicting PR is built from its head, so the
    # head is what's checked; a merge commit has the base branch's action anyway.
    base_settings_ok = False
    if not github.has_file(repo, pr.head_sha, ci_settings.ACTION_PATH):
        _confirm_base_settings(label(number), pr.head_sha, pr.base_ref, base_settings)
        base_settings_ok = True

    newer = ""
    if build_locally:
        ci_build = None
        step("Building locally (--build-locally), not using CI's images")
        if not doctor.report(doctor.check_build_tools(build.java_required(repo, pr.head_sha)),
                             ready="Ready to build locally"):
            raise DvprError("Can't build locally: fix the lines above.", code="cannot_build")
    else:
        try:
            ci_build = github.find_build(pr)
        except github.NoArtifact as e:
            ci_build = None
            if not _offer_local_build(repo, pr, e, auto_approve):
                raise Declined("Nothing was started.", hint=f"{e.message} Pass --auto-approve to build locally.",
                               code=contract.NO_ARTIFACT_REASONS.get(e.reason, "no_artifact"))
        else:
            ok("Found CI-built images")
            detail(ci_build.run_url)
            newer = _ci_is_behind(pr, ci_build) or ""
            if newer:
                warn(f"CI built them before {pr.base_ref or 'the base branch'} moved: today's merge commit is "
                     f"{newer[:8]}, so they test the PR against an older {pr.base_ref or 'base branch'}.")
                if ask(f"Build today's {newer[:8]} locally instead? ({build.ESTIMATE}; "
                       "no means CI's images, as CI tested them)", flag="--build-locally"):
                    if not doctor.report(doctor.check_build_tools(build.java_required(repo, pr.head_sha)),
                                         ready="Ready to build locally"):
                        raise DvprError("Can't build locally: fix the lines above, or answer no to use CI's images.",
                                        code="cannot_build")
                    ci_build, newer = None, ""
                else:
                    detail("Using CI's images as CI tested them")

    # Claim this PR's ports before the slow part (download or build), as published by its head.
    # The merge commit's compose file can differ; they're claimed again before the stack starts.
    head_ports = doctor.ports_at(repo, pr.head_sha)
    with lock.held(state_root()):
        _check_no_leftover(number)
        _check_no_other_build(number, local=not ci_build)
        state = State(repo=repo, pr=number, title=pr.title, project=project_name(number),
                      source="ci" if ci_build else "local", run_url=ci_build.run_url if ci_build else "",
                      base_ref=pr.base_ref, base_settings_ok=base_settings_ok or base_settings,
                      newer_commit=newer, beside=beside, up_pid=os.getpid())
        _check_isolated(state)
        _claim_ports(state, head_ports)
    if state.port_offset:
        others = ", ".join(label(s.pr) for s in all_states() if s.pr != number) or "another program"
        app = next((p[1] for p in head_ports if p[3] == APP_PORT), APP_PORT)
        detail(f"Its usual ports are taken ({others}): every port moves {state.port_offset} up, "
               f"Dataverse to {app + state.port_offset}")
    src = state.workdir / "src"

    if ci_build:
        ref, image_map = _images_from_artifact(state, ci_build, src)
    else:
        java = fresh_java_build(pr)
        if java:
            ok(f"CI compiled {java.commit[:8]}, today's commit: building from its classes, as CI's image build does")
            detail(java.run_url)
        else:
            detail("No current compiled classes from CI to reuse: compiling here")
        ref, image_map = _images_from_build(state, src, java)
    _run_stack(state, ref, image_map, src)
    return state


def _base_config(state: State) -> dict:
    """The stack's compose file at its own ports. A stack started by an older version kept only the
    moved one: moving it back by the same step gives the same thing."""
    if state.compose_base_json.exists():
        return json.loads(state.compose_base_json.read_text())
    return compose.shift_ports(json.loads(state.compose_json.read_text()), -state.port_offset)


def _restart(state: State, beside: bool = False) -> State:
    """Start a stack that `down` stopped, or whose containers stopped on their own (a reboot), with its
    data and images. It takes the standard ports, as a new stack does; if it ran on other ports before,
    its containers are recreated on these, and CI's settings applied again for them."""
    step(f"Starting {label(state.pr)} again")
    base = _base_config(state)
    before = state.port_offset
    with lock.held(state_root()):
        state.beside = beside
        _check_isolated(state)
        _claim_ports(state, compose.published_ports(base))
        state.stopped = False  # claims its ports, before the lock is let go
        state.save()
    if state.port_offset == before:
        run(compose.compose_cmd(state.project, state.compose_json, "start"), capture=False)
        _wait_ready(state)
    else:
        config, settings = _place(state, base)
        compose.write(config, state.compose_json)
        state.save()
        step(f"Moving it to {state.url}: recreating its containers there, keeping its data")
        run(compose.compose_cmd(state.project, state.compose_json, "up", "-d"), capture=False)
        _wait_ready(state)
        if settings:
            _apply_settings(state, settings)
        elif not state.compose_base_json.exists():
            warn("Started by an older version: CI's settings in its database still name the old ports. "
                 f"For a clean stack: gh dataverse-pr delete {state.pr}, then up {state.pr}.")
    say(paint(f"{label(state.pr)} is up: {state.url}", GREEN))
    return state


def _offer_local_build(repo: str, pr: github.Source, reason: github.NoArtifact, auto_approve: bool) -> bool:
    """Explain why there's no artifact, check the build tools, and ask. True to build."""
    warn(reason.message)
    if reason.hint:
        detail(reason.hint)
    checks = doctor.check_build_tools(build.java_required(repo, pr.head_sha))
    if not doctor.report(checks, ready="Ready to build locally"):
        raise DvprError("Can't build locally: fix the lines above.", hint=reason.message, code="cannot_build")
    if reason.reason == github.REASON_APPROVAL:
        warn("Nobody has approved this PR's CI yet: building runs its code on this machine.")
    say("")
    return ask(f"Build the images locally instead? It takes {build.ESTIMATE}.", auto_approve=auto_approve)


def _images_from_artifact(state: State, ci_build: github.Build, src: Path) -> tuple[str, dict[str, str]]:
    work = state.workdir
    step(f"Downloading CI's images ({ci_build.size_bytes / 1e9:.1f} GB)")
    art = work / "artifact"
    github.download(state.repo, ci_build, art)
    info = github.read_build_info(art / "build-info.txt")

    # The merge commit CI built is what the artifact's images contain. GitHub may have dropped it
    # since if the base branch moved; the PR's head then gives the closest stack definition.
    ref = info["commit"]
    if not github.commit_exists(state.repo, ref):
        if not info.get("pr_head_sha"):
            raise DvprError(f"Commit {ref[:8]}, which CI built, is gone from GitHub.")
        warn(f"Merge commit {ref[:8]} is gone from GitHub: using the PR's head for the stack setup.")
        ref = info["pr_head_sha"]
    state.commit = ref
    state.save()

    step("Loading the images")
    image_map = {compose.normalize(k): v for k, v in images.load(art / "images.tar.zst", state.pr).items()}
    (art / "images.tar.zst").unlink()

    _extract_war(art / "target-dataverse.tar.zst", src / compose.WAR_DIR)
    shutil.rmtree(art, ignore_errors=True)
    return ref, image_map


def fresh_java_build(pr: github.Source) -> github.JavaBuild | None:
    """CI's compiled classes, only if they were compiled from the commit a build would build today. When
    the base branch has moved since CI ran, they're stale: everything is compiled here instead."""
    java = github.find_java_build(pr)
    if not java:
        return None
    current = github.current_commit(pr)
    if java.commit != current:
        detail(f"CI compiled {java.commit[:8]}, but the commit to build is now "
               f"{current[:8] if current else 'its head (merge conflicts)'}: compiling that here instead")
        return None
    return java


def _base_candidates(pr: Key) -> list[build.BaseCandidate]:
    """Base images other stacks on this machine have, with the commit each was built from."""
    found = []
    for other in all_states():
        if other.pr == pr or not other.commit:
            continue
        prefix = images.tag_prefix(other.pr)
        found += [build.BaseCandidate(image=ref, commit=other.commit) for ref in images.pr_tags(other.pr)
                  if ref.startswith(prefix + "gdcc/base:")]
    return found


def _images_from_build(state: State, src: Path, java: github.JavaBuild | None = None) -> tuple[str, dict[str, str]]:
    before = build.snapshot()
    state.build_pid = os.getpid()
    _remember_tags(state, before.tags)
    try:
        commit, build_label, built, war, reused = build.build(
            state.repo, state.pr, state.workdir, before,
            java=java, base_candidates=_base_candidates(state.pr))
    except DvprError as e:
        e.code = e.code or "build_failed"
        raise
    finally:
        # Even after a failed build, `down` must find what it left in Docker
        found = build.leftovers(before)
        # Another stack may have started meanwhile and pulled postgres, solr...: those are its own
        others = images_of_other_stacks(state.pr)
        state.build_cache, state.build_containers = found.cache, found.containers
        state.build_volumes = found.volumes
        state.build_images = [ref for ref in found.images if ref not in others]
        state.save()
    state.commit = commit
    state.build_label = build_label
    state.build_reused = reused
    state.save()
    image_map = _adopt(state, built, before.tags)

    (src / compose.WAR_DIR).mkdir(parents=True, exist_ok=True)
    shutil.move(str(war), str(src / compose.WAR_DIR / "dataverse"))
    build.remove_source(state.workdir)
    return commit, image_map


def stack_images(state: State) -> set[str]:
    """The images a stack runs, from its compose file, and those it pulled."""
    refs = set(state.pulled_images)
    try:
        config = json.loads(state.compose_json.read_text())
    except (OSError, ValueError):
        return refs
    return refs | {svc["image"] for svc in config.get("services", {}).values() if svc.get("image")}


def images_of_other_stacks(pr: Key) -> set[str]:
    return {ref for s in all_states() if s.pr != pr for ref in stack_images(s)}


def _remember_tags(state: State, tags: dict[str, str]) -> None:
    """Loading or building images replaces the person's gdcc/* images of the same names. Note what they
    pointed to before that happens, so `down` can put them back even if `up` is interrupted."""
    state.restore_tags = {ref: image_id for ref, image_id in tags.items() if ref.startswith("gdcc/")}
    state.restore_pending = True
    state.save()


def _adopt(state: State, names: list[str], before: dict[str, str]) -> dict[str, str]:
    mapping = images.adopt(names, before, state.pr)
    state.restore_pending = False
    state.save()
    return {compose.normalize(k): v for k, v in mapping.items()}


def _run_stack(state: State, ref: str, image_map: dict[str, str], src: Path) -> None:
    """From images under per-PR names and a WAR in src/target: settings, compose file, start, configure."""
    repo, number = state.repo, state.pr
    try:
        action = github.fetch(repo, ref, ci_settings.ACTION_PATH, state.workdir / "ci")[0]
    except github.NotFound:
        if not state.base_settings_ok:
            _confirm_base_settings(label(number), ref, state.base_ref, False)
        warn(f"Using {state.base_ref}'s CI settings: {ref[:8]} has none of its own.")
        action = github.fetch(repo, state.base_ref, ci_settings.ACTION_PATH, state.workdir / "ci")[0]
        state.settings_from = state.base_ref
        state.save()
    settings = ci_settings.parse(action.read_text())
    github.fetch(repo, ref, compose.COMPOSE_FILE, src)
    try:
        github.fetch(repo, ref, compose.ENV_FILE, src)
    except github.NotFound:
        warn(f"No {compose.ENV_FILE} at {ref[:8]}: the compose file's variables will be blank.")
    compose_path = src / compose.COMPOSE_FILE
    compose_path.write_text(compose.maven_substitute(compose_path.read_text(), settings.maven_properties))

    config = compose.render(src, state.project)
    for path in compose.needed_files(config, src, set(image_map)):
        github.fetch(repo, ref, path, src)
    config = compose.rewrite(compose.render(src, state.project), src_dir=src, image_map=image_map)
    state.shared = isolation.shared(config, src, state.project)
    state.save()

    app_image = image_map.get("gdcc/dataverse:unstable") or next(
        (v for k, v in image_map.items() if k.startswith("gdcc/dataverse:")), "")
    state.app_service = compose.service_with_image(config, app_image) or ""
    if not state.app_service:
        raise DvprError("Couldn't find the Dataverse service in the compose file (no service uses gdcc/dataverse).")
    ports = compose.published_ports(config)
    if not any(p[0] == state.app_service and p[3] == APP_PORT for p in ports):
        raise DvprError(f'The compose file doesn\'t publish port {APP_PORT} of service "{state.app_service}".')

    with lock.held(state_root()):
        _check_isolated(state)
        _claim_ports(state, ports)
    if state.shared:
        warn("This stack shares part of this machine with any other stack, so no other can start beside it: "
             + "; ".join(state.shared))
    state.admin_settings = dict(settings.admin_settings)
    compose.write(config, state.compose_base_json)
    config, admin_settings = _place(state, config)
    state.save()
    compose.write(config, state.compose_json)
    public = sorted({svc["image"] for svc in config["services"].values()
                     if not svc["image"].startswith(images.tag_prefix(number))})
    state.pulled_images = images.missing(public)
    state.save()

    step("Starting the stack")
    run(compose.compose_cmd(state.project, state.compose_json, "up", "-d", "--quiet-pull"), capture=False)

    step("Waiting for Dataverse (the first start takes a few minutes)")
    _wait_ready(state)
    _bootstrap(state, config)

    _apply_settings(state, admin_settings)

    state.ready = True
    state.save()
    say("")
    say(paint(f"{label(number)} is up: {state.url}", GREEN))
    detail("Log in as dataverseAdmin / admin1")
    detail(_origin(state))
    detail(f"When you're done: gh dataverse-pr down {number} stops it; delete {number} removes it")


def _place(state: State, base: dict) -> tuple[dict, dict[str, str]]:
    """The compose file and CI's settings at the stack's ports (state.port_offset), and its URL."""
    config = compose.shift_ports(copy.deepcopy(base), state.port_offset)
    settings = dict(state.admin_settings)
    state.stray_urls = []
    if state.port_offset:
        usual = compose.published_host_ports(base)
        settings = {k: compose.move_urls(v, usual, state.port_offset) for k, v in settings.items()}
        state.stray_urls = isolation.stray_urls(config, state.workdir / "src", usual, settings)
        for stray in state.stray_urls:
            warn(f"Still at the usual port, so a browser would reach another stack: {stray}")
    app_port = next(p[1] for p in compose.published_ports(config)
                    if p[0] == state.app_service and p[3] == APP_PORT)
    state.url = f"http://localhost:{app_port}"
    if state.port_offset:
        _give_site_url(config["services"][state.app_service], state.url, settings)
    return config, settings


def _apply_settings(state: State, settings: dict[str, str]) -> None:
    for key, value in settings.items():
        run(compose.compose_cmd(state.project, state.compose_json, "exec", "-T", state.app_service,
                                "curl", "--fail-with-body", "-sS", "-X", "PUT", "-d", value,
                                f"http://localhost:{APP_PORT}/api/admin/settings/{key}"))
    ok(f"Applied CI's {len(settings)} settings")


def _origin(state: State) -> str:
    if state.source == "local":
        return f"Built locally from {state.commit[:8]}, not by CI"
    return f"Built by CI: {state.run_url}"


def _extract_war(archive: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    zstd = subprocess.Popen(["zstd", "-dc", str(archive)], stdout=subprocess.PIPE)
    proc = subprocess.run(["tar", "-C", str(dest), "-xf", "-"], stdin=zstd.stdout, stderr=subprocess.PIPE)
    zstd.stdout.close()
    if zstd.wait() != 0 or proc.returncode != 0:
        raise DvprError("Unpacking the WAR failed:\n" + proc.stderr.decode(errors="replace").strip())
    if not (dest / "dataverse").is_dir():
        raise DvprError("The artifact's target-dataverse.tar.zst has no dataverse/ directory.")


def _wait_ready(state: State) -> None:
    deadline = time.monotonic() + READY_TIMEOUT
    next_note = time.monotonic() + 60
    while time.monotonic() < deadline:
        version = api_version(state.url)
        if version:
            ok(f"Dataverse {version} is up")
            return
        if time.monotonic() >= next_note:
            detail(f"still waiting ({int(READY_TIMEOUT - (deadline - time.monotonic())) // 60} min)")
            next_note += 60
        time.sleep(10)
    logs = run(compose.compose_cmd(state.project, state.compose_json, "logs", "--tail", "40", state.app_service),
               check=False).stdout.decode(errors="replace")
    raise DvprError(f"Dataverse didn't answer within {READY_TIMEOUT // 60} minutes. Its last log lines:\n{logs}",
                    hint=f"The stack is still there to look at. Remove it with: gh dataverse-pr delete {state.pr}",
                    code="timeout")


def _bootstrap(state: State, config: dict) -> None:
    """The bootstrap container creates the root collection and the admin user. It only waits a few
    minutes for Dataverse, so on a slow first start it can give up: run it again if so."""
    service = compose.service_running(config, "bootstrap.sh")
    if not service:
        warn("No bootstrap service in the compose file: skipping it.")
        return
    cid = run(compose.compose_cmd(state.project, state.compose_json, "ps", "-a", "-q", service)).stdout.decode().strip()
    if not cid:
        raise DvprError(f'The bootstrap container ("{service}") wasn\'t created.')
    rc = run(["docker", "wait", cid]).stdout.decode().strip()
    if rc != "0":
        detail("bootstrap gave up before Dataverse was ready; running it again")
        if run(["docker", "start", "-a", cid], capture=False, check=False).returncode != 0:
            raise DvprError("Bootstrapping Dataverse failed twice.",
                            hint=f"See its output with: docker logs {cid}", code="bootstrap_failed")


# ---------------------------------------------------------------------------------------------
# down: stop, keeping everything
# ---------------------------------------------------------------------------------------------

def down(repo: str, number: Key) -> State:
    """Stop the stack's containers. Its data, images, files and ports stay; `up` starts it again."""
    check_docker()
    state = State.load(number)
    if state is None:
        raise DvprError(f"{label(number)} has no stack on this machine.", code="no_stack")
    if not state.ready or not state.compose_json.exists():
        raise DvprError(f"{label(number)}'s stack never finished starting, so there's nothing to stop.",
                        hint=f"Remove what it left with: gh dataverse-pr delete {number}", code="not_finished")
    step(f"Stopping {label(number)}")
    run(compose.compose_cmd(state.project, state.compose_json, "stop", "-t", "60"), capture=False)
    state.stopped = True
    state.save()
    ok(f"{label(number)} is stopped. Its data and images are kept, and its ports are free for another stack: "
       f"up starts it again at {state.url} once they're free")
    return state


# ---------------------------------------------------------------------------------------------
# delete: remove everything
# ---------------------------------------------------------------------------------------------

def what_delete_removes(number: Key) -> list[str]:
    """What `delete` would remove, in words, for its question. Empty if there's nothing."""
    state = State.load(number)
    tags = images.pr_tags(number)
    if state is None and not tags:
        return []
    found = []
    if state is not None:
        found.append(f"its containers and data (database, Solr index, uploaded files) at {state.url or 'no URL yet'}")
    if tags:
        if state is not None and state.source == "local":
            found.append(f"{len(tags)} images built on this machine: getting them back means building again "
                         f"({build.ESTIMATE})")
        else:
            found.append(f"{len(tags)} images from CI: up downloads them again only while CI keeps them (7 days)")
    if state is not None:
        found.append(f"its working directory, {state.workdir}")
    return found


def delete(repo: str, number: Key) -> None:
    check_docker()
    state = State.load(number) or State(repo=repo, pr=number)
    project = project_name(number)
    project_filter = f"label=com.docker.compose.project={project}"

    step(f"Removing {label(number)}")
    if state.compose_json.exists():
        run(compose.compose_cmd(project, state.compose_json, "down", "-v", "--remove-orphans", "-t", "60"),
            capture=False, check=False)
    # Whatever Compose missed, or everything if compose.json is gone: find it by its project label.
    for kind, ls in (("container", ["docker", "ps", "-aq", "--filter", project_filter]),
                     ("volume", ["docker", "volume", "ls", "-q", "--filter", project_filter]),
                     ("network", ["docker", "network", "ls", "-q", "--filter", project_filter])):
        ids = run(ls).stdout.decode().split()
        if ids:
            rm = ["docker", "rm", "-f"] if kind == "container" else ["docker", kind, "rm"]
            run(rm + ids, check=False)

    # The builder container uses an image of its own: remove it before the images
    if state.build_containers:
        run(["docker", "rm", "-f", *state.build_containers], check=False)
    if state.restore_pending:
        _restore_tags(state)
    for ref in images.pr_tags(number):
        run(["docker", "rmi", ref], check=False)
    with lock.held(state_root()):
        _pass_on_pulled_images(state)
    for ref in state.pulled_images:
        if run(["docker", "rmi", ref], check=False).returncode != 0:
            warn(f"Kept {ref}: something else is using it")

    if state.build_cache or state.build_containers or state.build_volumes or state.build_images:
        build.remove_leftovers(build.Leftovers(state.build_cache, state.build_containers,
                                               state.build_volumes, state.build_images))

    with lock.held(state_root()):
        if state.workdir.exists():
            shutil.rmtree(state.workdir)  # releases its port claim
        lock.remove_root_if_empty(state_root())

    leftovers = run(["docker", "ps", "-aq", "--filter", project_filter]).stdout.decode().split()
    if leftovers or images.pr_tags(number) or state.workdir.exists():
        raise DvprError(f"Some of {label(number)}'s stack couldn't be removed.",
                        hint="Run delete again, or look for containers, images and volumes named "
                             f"{project_name(number)}.")
    ok(f"{label(number)} is gone")


def _pass_on_pulled_images(state: State) -> None:
    """A public image this stack pulled may be one another stack uses too: that one found it here
    already, so it didn't note it as pulled. Leave it for that stack's `down` to remove. Call with the lock held."""
    keep = []
    for ref in state.pulled_images:
        heir = next((s for s in all_states() if s.pr != state.pr and ref in stack_images(s)), None)
        if heir is None:
            keep.append(ref)
        else:
            if ref not in heir.pulled_images:
                heir.pulled_images.append(ref)
                heir.save()
            detail(f"Kept {ref}: {label(heir.pr)} uses it, and its delete removes it")
    state.pulled_images = keep


def _restore_tags(state: State) -> None:
    """up was interrupted between loading or building images and renaming them: the gdcc/* names
    point at this PR's images. Point them back at the person's own, or remove the ones they didn't have."""
    for ref, image_id in images.local_tags().items():
        if not ref.startswith("gdcc/") or state.restore_tags.get(ref) == image_id:
            continue
        if ref in state.restore_tags:
            run(["docker", "tag", state.restore_tags[ref], ref], check=False)
            ok(f"Restored your {ref}")
        else:
            run(["docker", "rmi", ref], check=False)


# ---------------------------------------------------------------------------------------------
# status
# ---------------------------------------------------------------------------------------------

def describe(state: State) -> dict:
    """A stack as the contract shows it (docs/contract.md)."""
    version = own_version(state)
    containers = {}
    if state.compose_json.exists():
        for line in run(compose.compose_cmd(state.project, state.compose_json, "ps", "-a", "--format", "json"),
                        check=False).stdout.decode(errors="replace").splitlines():
            try:
                rows = json.loads(line)
            except json.JSONDecodeError:
                continue
            for row in rows if isinstance(rows, list) else [rows]:
                if row.get("Service") and row.get("Name"):
                    containers[row["Service"]] = row["Name"]
    return {
        "target": state.pr,
        "kind": "pr" if isinstance(state.pr, int) else "branch",
        "repo": state.repo,
        "title": state.title,
        "health": "up" if version else ("stopped" if state.stopped else "not_answering" if state.ready else "not_finished"),
        "url": state.url or None,
        "version": version,
        "commit": state.commit or None,
        "images": {"source": state.source, "run_url": state.run_url or None, "build": state.build_label or None,
                   "reused": state.build_reused, "newer_commit": state.newer_commit or None},
        "admin": {"user": "dataverseAdmin", "password": "admin1"},
        "app_service": state.app_service or None,
        "containers": containers,
        "project": state.project or project_name(state.pr),
        "isolation": {"port_offset": state.port_offset, "shared": state.shared, "stray_urls": state.stray_urls},
        "ci_settings_from": state.settings_from or None,
    }


def clear_cache() -> None:
    """Remove the Maven cache, unless a build is using it."""
    with lock.held(state_root()):
        building = [s for s in all_states() if is_building(s)]
        if building:
            raise DvprError(f"{label(building[0].pr)} is building with the cache: clear it once that's done.",
                            code="other_build_running")
        shutil.rmtree(build.maven_repo(), ignore_errors=True)


def status_data() -> list[dict]:
    return [describe(s) for s in all_states()]


def status() -> None:
    states = all_states()
    cache = build.dir_size(build.maven_repo())
    if cache:
        detail(f"Maven cache for local builds: {cache / 1e9:.1f} GB (gh dataverse-pr cache)")
    if not states:
        say("No stacks.")
        return
    for state in states:
        version = own_version(state)
        if version:
            health = paint(f"up, Dataverse {version}", GREEN)
        elif state.stopped:
            health = paint("stopped (up starts it again)", ORANGE)
        elif state.ready:
            health = paint("not answering", RED)
        else:
            health = paint("didn't finish starting", ORANGE)
        say(f"{label(state.pr)}  {state.title}")
        say(f"  {state.url or '-'}  {health}")
        if state.newer_commit:
            say(paint(f"  CI's images predate today's merge commit {state.newer_commit[:8]}: to test that one, "
                      f"delete this stack, then up {state.pr} --build-locally", ORANGE))
        if state.settings_from:
            say(paint(f"  CI settings from {state.settings_from}, not its own commit: results may differ from CI's", ORANGE))
        detail(_origin(state) if state.commit else "not built yet")
