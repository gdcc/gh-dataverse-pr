"""Building a PR's images on this machine, when CI has none to reuse. Opt-in: `up` asks first.

The steps are CI's: IQSS/dataverse's dataverse_tests.yml "Build Containers" job builds the base
image, then the app and configbaker images, from refs/pull/<N>/merge. dataverse-ansible's container
mode (tasks/container-mode.yml) runs the same steps outside CI and checks the images exist afterwards.

What neither has to do, and this module does, is leave no trace. Everything the build writes on disk
stays in the PR's working directory: the source, the Maven repository (-Dmaven.repo.local instead of
~/.m2), buildx's bookkeeping (its own --config instead of ~/.docker), Maven's config files (XDG_CONFIG_HOME: JGit, used to stamp the build with its commit, otherwise
writes ~/.config/jgit) and the build output. What it leaves in Docker is found by comparing before and
after, and recorded in the PR's state for `down`: build cache records, the buildx builder container
the Maven plugin starts, its state volume, and images pulled to run it (moby/buildkit).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from . import compose, github, images
from .util import DvprError, Key, detail, ok, run, step, warn
from .util import label as key_label

ESTIMATE = "about 30 to 45 minutes"
BUILDER_PREFIX = "buildx_buildkit_"
HEARTBEAT = 120  # seconds between "still building" lines


@dataclass
class DockerSnapshot:
    tags: dict[str, str]
    cache_ids: set[str]
    builder_containers: set[str]
    builder_volumes: set[str]


def docker_host() -> dict[str, str]:
    """DOCKER_HOST for the current Docker context, for commands run with their own --config, which
    would otherwise lose the context. Reading the context writes nothing."""
    if os.environ.get("DOCKER_HOST"):
        return {}
    proc = run(["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"], check=False)
    host = proc.stdout.decode().strip()
    return {"DOCKER_HOST": host} if proc.returncode == 0 and host else {}


@contextmanager
def buildx_cmd(config: Path | None = None) -> Iterator[tuple[list[str], dict[str, str]]]:
    """`docker --config <dir>` and its environment, so buildx keeps its bookkeeping (current builder,
    build history) out of ~/.docker: in config if given, else in a directory deleted afterwards."""
    env = docker_host()
    if config is not None:
        config.mkdir(parents=True, exist_ok=True)
        yield ["docker", "--config", str(config)], env
        return
    with tempfile.TemporaryDirectory(prefix="gh-dataverse-pr-docker-") as tmp:
        yield ["docker", "--config", tmp], env


def cache_ids() -> set[str]:
    with buildx_cmd() as (docker, env):
        proc = run(docker + ["buildx", "du", "--format", "json"], check=False, env=env)
    ids = set()
    for line in proc.stdout.decode().splitlines():
        line = line.strip()
        if line.startswith("{"):
            ids.add(json.loads(line)["ID"])
    return ids


def _names(cmd: list[str]) -> set[str]:
    return {n for n in run(cmd).stdout.decode().split() if n.startswith(BUILDER_PREFIX)}


def snapshot() -> DockerSnapshot:
    return DockerSnapshot(
        tags=images.local_tags(),
        cache_ids=cache_ids(),
        builder_containers=_names(["docker", "ps", "-a", "--format", "{{.Names}}"]),
        builder_volumes=_names(["docker", "volume", "ls", "-q"]),
    )


def java_required(repo: str, ref: str) -> int:
    """<target.java.version> from modules/dataverse-parent/pom.xml, as IQSS/dataverse's setup-maven action reads it."""
    text = github.api(f"repos/{repo}/contents/modules/dataverse-parent/pom.xml?ref={ref}", raw=True).decode()
    m = re.search(r"<target\.java\.version>\s*(\d+)\s*</target\.java\.version>", text)
    if not m:
        raise DvprError("Couldn't find <target.java.version> in modules/dataverse-parent/pom.xml.")
    return int(m.group(1))


def fetch_source(repo: str, number: Key, dest: Path) -> tuple[str, str]:
    """Shallow-fetch the PR's merge commit, or the branch's head, as CI checks it out. Returns (commit, what it is)."""
    dest.mkdir(parents=True, exist_ok=True)
    run(["git", "init", "-q", str(dest)])
    url = f"https://github.com/{repo}.git"
    label = f"refs/pull/{number}/merge" if isinstance(number, int) else f"refs/heads/{number}"
    proc = run(["git", "-C", str(dest), "fetch", "-q", "--depth", "1", url, label], check=False)
    if proc.returncode != 0 and not isinstance(number, int):
        raise DvprError(f"Couldn't fetch {label} from {repo}.")
    if proc.returncode != 0:
        # No merge ref: the PR has conflicts with its base branch, or is closed
        warn("The PR has merge conflicts: building its head, without develop's latest changes.")
        label = f"refs/pull/{number}/head"
        run(["git", "-C", str(dest), "fetch", "-q", "--depth", "1", url, label])
    run(["git", "-C", str(dest), "checkout", "-q", "FETCH_HEAD"])
    commit = run(["git", "-C", str(dest), "rev-parse", "HEAD"]).stdout.decode().strip()
    return commit, label


def maven(src: Path, m2: Path, log: Path, description: str, *args: str) -> None:
    """Run Maven with its repository in the working directory, output to the log, a line every few minutes."""
    step(description)
    cmd = ["mvn", "-B", f"-Dmaven.repo.local={m2}", *args]
    config_home = m2.parent / "config"
    config_home.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, XDG_CONFIG_HOME=str(config_home))
    started = time.monotonic()
    with log.open("ab") as out:
        out.write(f"\n$ {' '.join(cmd)}\n".encode())
        out.flush()
        proc = subprocess.Popen(cmd, cwd=src, stdout=out, stderr=subprocess.STDOUT, env=env)
        while True:
            try:
                rc = proc.wait(timeout=HEARTBEAT)
                break
            except subprocess.TimeoutExpired:
                detail(f"still building ({int(time.monotonic() - started) // 60} min)")
    minutes = int(time.monotonic() - started) // 60
    if rc != 0:
        tail = "\n".join(log.read_text(errors="replace").splitlines()[-30:])
        raise DvprError(f"The build failed after {minutes} min. Last lines of the log:\n{tail}",
                        hint=f"Full log: {log}")
    ok(f"Done in {minutes} min")


def build_compose_images(src: Path, built: set[str], log: Path) -> list[str]:
    """Images docker-compose-dev.yml builds itself (gdcc/keycloak from conf/keycloak), if Maven didn't."""
    config = compose.render(src, "dvpr-build")
    extra = []
    for name, svc in config["services"].items():
        b = svc.get("build")
        image = compose.normalize(svc.get("image", ""))
        if not b or image in built:
            continue
        step(f"Building {image} for service {name}")
        dockerfile = str(Path(b["context"]) / b.get("dockerfile", "Dockerfile"))
        with log.open("ab") as out:
            with buildx_cmd(src.parent / "docker-config") as (docker, env):
                proc = subprocess.run(docker + ["build", "-t", image, "-f", dockerfile, b["context"]],
                                      stdout=out, stderr=subprocess.STDOUT, env=dict(os.environ, **env))
        if proc.returncode != 0:
            raise DvprError(f"Building {image} failed.", hint=f"See the end of {log}")
        extra.append(image)
    return extra


def build(repo: str, number: Key, workdir: Path, before: DockerSnapshot) -> tuple[str, str, list[str], Path]:
    """Build the PR's images and WAR. Returns (commit, ref label, image names built, exploded WAR dir).

    The images end up under their usual names (gdcc/dataverse:unstable...), like after `docker load`;
    the caller gives them per-PR names and puts the person's own images back.
    """
    src = workdir / "build" / "src"
    m2 = workdir / "build" / "m2"
    log = workdir / "build.log"

    step(f"Fetching {key_label(number)}'s source")
    commit, label = fetch_source(repo, number, src)
    detail(f"{commit[:8]}. Build log: {log}")

    # Built from this commit rather than pulled, as CI does: a PR may change modules/container-base
    maven(src, m2, log, "Building the base image (1/2)",
          "-Pct", "clean", "package", "-f", "modules/container-base/pom.xml")
    # The ct profile skips tests, and builds the app and configbaker images on top of the base image
    maven(src, m2, log, "Building Dataverse (2/2)", "-Pct", "-T", "1C", "package")

    built = built_images(before.tags, images.local_tags())
    built += build_compose_images(src, {compose.normalize(r) for r in built}, log)
    for needed in ("gdcc/dataverse:unstable", "gdcc/configbaker:unstable"):
        if needed not in built:
            raise DvprError(f"The build finished, but didn't produce {needed}.", hint=f"See {log}")

    war = src / "target" / "dataverse"
    if not war.is_dir():
        raise DvprError("The build finished, but there's no exploded WAR in target/dataverse.", hint=f"See {log}")
    return commit, label, built, war


@dataclass
class Leftovers:
    cache: list[str]
    containers: list[str]
    volumes: list[str]
    # New images that aren't the build's own output (gdcc/*, handled by the tag restore and the
    # per-PR names): what was pulled to run the build, such as moby/buildkit for the builder
    images: list[str]


def built_images(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """The images the build produced: gdcc/* names that are new or point at a new image, the same set
    CI's artifact holds. Images the build only pulled (base images, moby/buildkit) aren't among them:
    leftovers() finds those, for `down` to remove."""
    return sorted(ref for ref, image_id in after.items()
                  if ref.startswith("gdcc/") and before.get(ref) != image_id)


def leftovers(before: DockerSnapshot) -> Leftovers:
    """What the build added in Docker, other than the images it built."""
    now = snapshot()
    return Leftovers(
        cache=sorted(now.cache_ids - before.cache_ids),
        containers=sorted(now.builder_containers - before.builder_containers),
        volumes=sorted(now.builder_volumes - before.builder_volumes),
        images=sorted(ref for ref in set(now.tags) - set(before.tags)
                      if not ref.startswith("gdcc/") and not ref.startswith("dvpr-")),
    )


def remove_leftovers(found: Leftovers) -> None:
    """Remove what leftovers() found. Call after the PR's images are gone: cache records still used by
    an image can't be pruned. The builder container goes before its image and volume."""
    if found.containers:
        run(["docker", "rm", "-f", *found.containers], check=False)
    if found.volumes:
        run(["docker", "volume", "rm", *found.volumes], check=False)
    for ref in found.images:
        run(["docker", "rmi", ref], check=False)
    with buildx_cmd() as (docker, env):
        for cache_id in found.cache:
            run(docker + ["buildx", "prune", "-f", "--filter", f"id={cache_id}"], check=False, env=env)


def remove_source(workdir: Path) -> None:
    """The checkout and Maven repository (a few GB), once the images and WAR are out of them."""
    shutil.rmtree(workdir / "build", ignore_errors=True)
