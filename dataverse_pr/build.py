"""Building a PR's images on this machine, when CI has none to reuse. Opt-in: `up` asks first.

The steps are CI's: IQSS/dataverse's dataverse_tests.yml "Build Containers" job builds the base
image, then the app and configbaker images, from refs/pull/<N>/merge. dataverse-ansible's container
mode (tasks/container-mode.yml) runs the same steps outside CI and checks the images exist afterwards.

Three shortcuts make it minutes instead of three quarters of an hour, without building anything
different from what CI builds:
  - The base image is built for this machine's platform only. Its pom builds linux/amd64 and
    linux/arm64; the second runs under emulation here and the stack never uses it.
  - The base image isn't built at all when this machine already has one built from identical inputs:
    another stack's, whose commit has the same modules/container-base files and whose tag is the one
    this commit's poms ask for.
  - CI's compiled classes are reused, as CI's own image build does (dataverse_tests.yml with
    use-maven-build): java-artifacts from the unit-test job, at exactly the commit that job compiled,
    then `-Dmaven.main.skip=true`. Without them, or if that commit can't be fetched, everything is compiled here.

Everything else the build writes stays in the PR's working directory: the source, buildx's bookkeeping
(its own --config instead of ~/.docker), Maven's config files (XDG_CONFIG_HOME: JGit, used to stamp the
build with its commit, otherwise writes ~/.config/jgit) and the build output. The exception is Maven's
downloads, kept between builds in this tool's own cache (maven_repo(), never ~/.m2): `gh dataverse-pr
cache` shows it and clears it. Only one build runs at a time, so it's never shared by two. What a build
leaves in Docker is found by comparing before and after, and recorded in the PR's state for `delete`:
build cache records, the buildx builder container the Maven plugin starts, its state volume, and
images pulled to run it (moby/buildkit).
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
from . import tarsafe
from .util import DvprError, Key, detail, ok, run, step, warn
from .util import label as key_label

ESTIMATE = "about 30 to 45 minutes the first time, a few minutes after that"
# A PR's own modules, which CI's java-artifacts carry and a build may install: never kept between
# builds, so no build uses another PR's
PRIVATE_ARTIFACTS = ("io/gdcc/dataverse-*", "edu/harvard/iq/dataverse*")
PLATFORMS = {"x86_64": "linux/amd64", "amd64": "linux/amd64", "aarch64": "linux/arm64", "arm64": "linux/arm64"}


def cache_root() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(Path.home(), ".cache")
    return Path(base) / "gh-dataverse-pr"


def maven_repo() -> Path:
    return cache_root() / "m2"


def purge_private(m2: Path) -> None:
    for pattern in PRIVATE_ARTIFACTS:
        for path in m2.glob(pattern):
            shutil.rmtree(path, ignore_errors=True)


def dir_size(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file() and not f.is_symlink())


def native_platform() -> str | None:
    """linux/amd64 or linux/arm64, as Docker reports this machine; None if it's something else."""
    arch = run(["docker", "info", "--format", "{{.Architecture}}"], check=False).stdout.decode().strip()
    return PLATFORMS.get(arch)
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


def fetch_commit(repo: str, commit: str, dest: Path) -> bool:
    """Shallow-fetch one commit by its SHA. False if GitHub won't serve it."""
    dest.mkdir(parents=True, exist_ok=True)
    run(["git", "init", "-q", str(dest)])
    proc = run(["git", "-C", str(dest), "fetch", "-q", "--depth", "1", f"https://github.com/{repo}.git", commit],
               check=False)
    if proc.returncode != 0:
        return False
    run(["git", "-C", str(dest), "checkout", "-q", "FETCH_HEAD"])
    return run(["git", "-C", str(dest), "rev-parse", "HEAD"]).stdout.decode().strip() == commit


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
    # -U: the cache is kept between builds, so check every SNAPSHOT against its remote rather than
    # use one up to a day old
    cmd = ["mvn", "-B", "-U", f"-Dmaven.repo.local={m2}", *args]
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


def evaluate(src: Path, m2: Path, log: Path, expression: str, pom: str | None = None, *,
             allow_unresolved: bool = False) -> str | None:
    """A property as Maven resolves it for this commit with the ct profile, or None."""
    config_home = m2.parent / "config"
    config_home.mkdir(parents=True, exist_ok=True)
    cmd = ["mvn", "-B", "-q", f"-Dmaven.repo.local={m2}", "-Pct", "help:evaluate",
           f"-Dexpression={expression}", "-DforceStdout"] + (["-f", pom] if pom else [])
    proc = subprocess.run(cmd, cwd=src, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          env=dict(os.environ, XDG_CONFIG_HOME=str(config_home)))
    text = proc.stdout.decode(errors="replace").strip().splitlines()
    value = text[-1].strip() if text else ""
    if proc.returncode != 0 or not value or " " in value or ("${" in value and not allow_unresolved):
        with log.open("ab") as out:
            out.write(f"\n$ {' '.join(cmd)}\n".encode() + proc.stdout)
        return None
    return value


_PARSED = re.compile(r"\$\{parsedVersion\.(\w+)\}")


def parsed_version(version: str) -> dict[str, str]:
    """build-helper-maven-plugin's parse-version properties for a version such as 6.13 or 6.14.1-SNAPSHOT,
    which Maven only sets while a build runs: help:evaluate leaves them unresolved."""
    m = re.match(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:-(.+))?$", version)
    if not m:
        return {}
    major, minor, incremental = (int(m.group(i) or 0) for i in (1, 2, 3))
    return {"majorVersion": str(major), "minorVersion": str(minor), "incrementalVersion": str(incremental),
            "nextMajorVersion": str(major + 1), "nextMinorVersion": str(minor + 1),
            "nextIncrementalVersion": str(incremental + 1), "qualifier": m.group(4) or ""}


def expected_base_image(src: Path, m2: Path, log: Path) -> str | None:
    """The base image name this commit's poms ask for (gdcc/base:<tag>). None if it can't be told."""
    name = evaluate(src, m2, log, "base.image", allow_unresolved=True)
    if name and _PARSED.search(name):
        version = evaluate(src, m2, log, "project.version")
        values = parsed_version(version or "")
        name = _PARSED.sub(lambda m: values.get(m.group(1), m.group(0)), name)
    return name if name and name.startswith("gdcc/base:") and "${" not in name else None


def upstream_layers(image: str, platform: str) -> list[str] | None:
    """The layers (diff IDs) the registry serves for image on platform right now, or None."""
    with buildx_cmd() as (docker, env):
        proc = run(docker + ["buildx", "imagetools", "inspect", "--format", "{{json .Image}}", image],
                   check=False, env=env)
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        return None
    config = data.get(platform) if platform in data else data
    layers = (config or {}).get("rootfs", {}).get("diff_ids")
    return layers or None


def image_layers(image: str) -> list[str]:
    proc = run(["docker", "image", "inspect", "--format", "{{json .RootFS.Layers}}", image], check=False)
    try:
        return json.loads(proc.stdout) or []
    except ValueError:
        return []


def tree_under(entries: dict[str, str], prefix: str) -> dict[str, str]:
    return {p: sha for p, sha in entries.items() if p.startswith(prefix)}


def local_tree(src: Path, path: str) -> dict[str, str]:
    """path -> blob SHA for every file under path in the checkout's HEAD."""
    out = run(["git", "-C", str(src), "ls-tree", "-r", "HEAD", path]).stdout.decode()
    found = {}
    for line in out.splitlines():
        meta, _, file = line.partition("\t")
        found[file] = meta.split()[2]
    return found


@dataclass
class BaseCandidate:
    image: str  # a per-stack name, such as dvpr-develop/gdcc/base:6.14-noble-p7.2026.9-j21
    commit: str  # the commit it was built from


def reusable_base(repo: str, src: Path, wanted: str, candidates: list[BaseCandidate],
                  fresh_layers: list[str] | None) -> BaseCandidate | None:
    """A base image on this machine built from the same inputs this commit would build it from today:
    the same tag, the same files in modules/container-base, and on top of the image its Dockerfile
    starts FROM as the registry serves it now (fresh_layers). A base image built on an older
    eclipse-temurin is stale: so is one whose freshness can't be told (fresh_layers None)."""
    if not fresh_layers:
        return None
    tag = wanted.split(":", 1)[1]
    mine = local_tree(src, "modules/container-base")
    if not mine:
        return None
    for c in candidates:
        if not c.commit or c.image.split(":", 1)[-1] != tag or not c.image.endswith("/" + wanted):
            continue
        try:
            theirs = {p: e["sha"] for p, e in github.tree(repo, c.commit).items()}
        except DvprError:
            continue
        if tree_under(theirs, "modules/container-base/") != mine:
            continue
        if image_layers(c.image)[:len(fresh_layers)] != fresh_layers:
            detail(f"Not reusing {c.image}: it's built on an older {c.image.split('/')[0]} upstream image")
            continue
        return c
    return None


def restore_java(archive_dir: Path, src: Path, m2: Path) -> None:
    """CI's java-builddir.tar (target/) into the checkout, and the io/gdcc modules from
    java-m2-selection.tar (stored under the runner's ~/.m2/repository) into the Maven repository."""
    tarsafe.extract(archive_dir / "java-builddir.tar", src, keep=lambda name: name.startswith("target/"))
    marker = ".m2/repository/"
    tarsafe.extract(archive_dir / "java-m2-selection.tar", m2,
                    rename=lambda name: name.split(marker, 1)[1] if marker in name else None)


def build(repo: str, number: Key, workdir: Path, before: DockerSnapshot, *,
          java: github.JavaBuild | None = None,
          base_candidates: list[BaseCandidate] | None = None) -> tuple[str, str, list[str], Path, list[str]]:
    """Build the PR's images and WAR. Returns (commit, ref label, image names built, exploded WAR dir,
    what was reused instead of built, in words).

    The images end up under their usual names (gdcc/dataverse:unstable...), like after `docker load`;
    the caller gives them per-PR names and puts the person's own images back.
    """
    src = workdir / "build" / "src"
    m2 = maven_repo()
    m2.mkdir(parents=True, exist_ok=True)
    log = workdir / "build.log"
    reused: list[str] = []
    purge_private(m2)
    try:
        commit = label = ""
        if java:
            step(f"Fetching the commit CI compiled for {key_label(number)}")
            if fetch_commit(repo, java.commit, src):
                commit, label = java.commit, f"{java.commit} (CI's compiled classes)"
            else:
                warn(f"GitHub no longer serves {java.commit[:8]}, which CI compiled: compiling here instead.")
                shutil.rmtree(src, ignore_errors=True)
                java = None
        if not java:
            step(f"Fetching {key_label(number)}'s source")
            commit, label = fetch_source(repo, number, src)
        detail(f"{commit[:8]}. Build log: {log}")

        # Built from this commit rather than pulled, as CI does: a PR may change modules/container-base.
        # Reused only when another stack's base came from identical inputs.
        wanted = expected_base_image(src, m2, log)
        found = None
        platform = native_platform()
        if wanted and base_candidates and platform:
            java_image = evaluate(src, m2, log, "java.image", "modules/container-base/pom.xml")
            fresh = upstream_layers(java_image, platform) if java_image else None
            found = reusable_base(repo, src, wanted, base_candidates, fresh)
        if found:
            run(["docker", "tag", found.image, wanted])
            ok(f"Base image: reusing {found.image}, built from the same modules/container-base")
            reused.append(f"base image from {found.image}")
        else:
            args = ["-Pct", "clean", "package", "-f", "modules/container-base/pom.xml"]
            if platform:
                args.append(f"-Ddocker.platforms={platform}")
            if wanted:
                args.append(f"-Dbase.image={wanted}")
            maven(src, m2, log, f"Building the base image (1/2){' for ' + platform if platform else ''}", *args)

        # The app image starts FROM base.image: name it, so it's the one just built or reused, and
        # never one pulled from Docker Hub under a name the build computed differently
        app_args = ["-Pct", "-T", "1C", "package"] + ([f"-Dbase.image={wanted}"] if wanted else [])
        if java:
            step("Downloading the classes CI compiled")
            arch = workdir / "build" / "java"
            github.download_java(repo, java, arch)
            restore_java(arch, src, m2)
            shutil.rmtree(arch, ignore_errors=True)
            app_args.append("-Dmaven.main.skip=true")
            reused.append(f"compiled classes from {java.run_url}")
        # The ct profile skips tests, and builds the app and configbaker images on top of the base image
        maven(src, m2, log, "Building Dataverse (2/2)" + (" from CI's classes" if java else ""), *app_args)
    finally:
        purge_private(m2)

    built = built_images(before.tags, images.local_tags())
    built += build_compose_images(src, {compose.normalize(r) for r in built}, log)
    for needed in ("gdcc/dataverse:unstable", "gdcc/configbaker:unstable"):
        if needed not in built:
            raise DvprError(f"The build finished, but didn't produce {needed}.", hint=f"See {log}")

    war = src / "target" / "dataverse"
    if not war.is_dir():
        raise DvprError("The build finished, but there's no exploded WAR in target/dataverse.", hint=f"See {log}")
    return commit, label, built, war, reused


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
