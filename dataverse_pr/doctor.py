"""doctor: check that everything `up` needs is in place, before it downloads anything.

What the machine needs is the same for every PR, except the ports: those come from the compose file,
which a PR can change. `gh dataverse-pr doctor` checks develop's ports. `up` runs the same checks with
the PR's head before downloading, then checks the ports again against the merge commit CI built.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import compose, github, windows
from . import ports as portmap
from .util import GREEN, ORANGE, RED, DvprError, detail, fail, ok, paint, say, warn

MIN_PYTHON = (3, 9)
NEED_WORKDIR_GB = 2  # the 1.1 GB artifact and the unpacked WAR
NEED_DOCKER_GB = 6  # loaded images, public images and the stack's volumes
WANT_DOCKER_MEM_GB = 6  # Dataverse alone is limited to 2.5 GB, then Solr, Postgres, Keycloak...

OK, WARN, FAIL = "ok", "warn", "FAIL"


@dataclass
class Check:
    name: str
    result: str
    detail: str = ""
    hint: str = ""


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except FileNotFoundError:
        return subprocess.CompletedProcess(cmd, 127, b"", b"not found")


def _free_gb(path: Path) -> float | None:
    """Free space on the filesystem holding path, or its nearest existing parent."""
    for candidate in [path, *path.parents]:
        try:
            return shutil.disk_usage(candidate).free / 1e9
        except OSError:
            continue
    return None


def check_platform() -> Check:
    if windows.is_windows():
        return Check("Operating system", WARN, "Windows",
                     "Dataverse's Docker setup constantly fails and misbehaves on Windows. `up` will ask first.")
    return Check("Operating system", OK, sys.platform)


def check_python() -> Check:
    found = ".".join(map(str, sys.version_info[:3]))
    if sys.version_info < MIN_PYTHON:
        return Check("Python", FAIL, found, "Python 3.9 or newer is needed.")
    return Check("Python", OK, found)


def check_programs() -> list[Check]:
    checks = []
    for name, why in (("gh", "GitHub CLI, to find and download the artifact"),
                      ("docker", "to run the stack"),
                      ("zstd", "to unpack the artifact"),
                      ("tar", "to unpack the WAR")):
        path = shutil.which(name)
        checks.append(Check(f"{name} on PATH", OK, path) if path
                      else Check(f"{name} on PATH", FAIL, "missing", f"Install {name} ({why})."))
    return checks


def check_gh_auth() -> Check:
    proc = _run(["gh", "auth", "status", "--hostname", "github.com"])
    if proc.returncode != 0:
        return Check("gh logged in", FAIL, "not logged in to github.com",
                     "Run: gh auth login. Downloading Actions artifacts requires it.")
    return Check("gh logged in", OK, "github.com")


def docker_info() -> dict | None:
    proc = _run(["docker", "info", "--format", "{{json .}}"])
    if proc.returncode != 0:
        return None
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None


def check_docker(info: dict | None) -> list[Check]:
    if info is None or info.get("ServerVersion") is None:
        return [Check("Docker daemon", FAIL, "can't reach it",
                      "Is Docker running, and can you use it without sudo (are you in the docker group)?")]
    checks = [Check("Docker daemon", OK, f"{info.get('ServerVersion')} ({info.get('OperatingSystem', '?')})")]

    proc = _run(["docker", "compose", "version", "--short"])
    if proc.returncode != 0:
        checks.append(Check("Docker Compose", FAIL, "missing", "Install the Docker Compose plugin (docker compose)."))
    else:
        version = proc.stdout.decode().strip().lstrip("v")
        major = int(version.split(".")[0]) if version[:1].isdigit() else 0
        checks.append(Check("Docker Compose", OK, version) if major >= 2
                      else Check("Docker Compose", FAIL, version, "Compose v2 or newer is needed."))

    arch = info.get("Architecture", "")
    if arch in ("x86_64", "amd64"):
        checks.append(Check("Docker architecture", OK, arch))
    else:
        checks.append(Check("Docker architecture", WARN, arch,
                            "CI builds linux/amd64 images; they'll run under emulation and start slowly."))

    mem_gb = (info.get("MemTotal") or 0) / 1e9
    if mem_gb and mem_gb < WANT_DOCKER_MEM_GB:
        checks.append(Check("Docker memory", WARN, f"{mem_gb:.1f} GB",
                            f"The stack wants about {WANT_DOCKER_MEM_GB} GB. Dataverse may be killed or very slow."))
    else:
        checks.append(Check("Docker memory", OK, f"{mem_gb:.1f} GB"))

    root = info.get("DockerRootDir")
    free = _free_gb(Path(root)) if root else None
    if free is None:
        checks.append(Check("Disk space for Docker", WARN, f"can't read {root}"))
    elif free < NEED_DOCKER_GB:
        checks.append(Check("Disk space for Docker", FAIL, f"{free:.1f} GB free at {root}",
                            f"Needs about {NEED_DOCKER_GB} GB for the images and data."))
    else:
        checks.append(Check("Disk space for Docker", OK, f"{free:.1f} GB free"))
    return checks


def java_major() -> int | None:
    """The major version of the `java` on PATH (or JAVA_HOME's, which Maven uses), from java -version."""
    java = os.path.join(os.environ["JAVA_HOME"], "bin", "java") if os.environ.get("JAVA_HOME") else "java"
    proc = _run([java, "-version"])
    m = re.search(r'version "(\d+)(?:\.(\d+))?', proc.stderr.decode(errors="replace"))
    if proc.returncode != 0 or not m:
        return None
    major = int(m.group(1))
    return int(m.group(2) or 0) if major == 1 else major  # 1.8 -> 8


DNS_PROBE_IMAGE = "busybox:stable"
DNS_PROBE_NAME = "registry-1.docker.io"
DNS_PROBE_TIMEOUT = 30
DNS_FIX_URL = "https://github.com/gdcc/gh-dataverse-pr/blob/main/docs/troubleshooting.md#container-dns"


DNS_PULL_TIMEOUT = 180


def check_container_dns() -> Check:
    """Can a container on Docker's default network resolve names? The local build's builder container
    runs there, and pulls its base images by name. Compose stacks don't need this: on their own networks,
    Docker's internal DNS proxy resolves through the host. Leaves no trace: the probe image is removed
    again if it wasn't here before.

    The probe image is pulled first, on its own and with its own timeout: a slow first pull must not
    look like a DNS failure. And the pull is the host's daemon resolving names, not a container, so a
    failed pull is reported as what it is."""
    had_image = _run(["docker", "image", "inspect", DNS_PROBE_IMAGE]).returncode == 0
    name = f"gh-dataverse-pr-dns-{os.getpid()}"
    if not had_image:
        try:
            pulled = subprocess.run(["docker", "pull", "-q", DNS_PROBE_IMAGE], stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, timeout=DNS_PULL_TIMEOUT).returncode == 0
        except subprocess.TimeoutExpired:
            pulled = False
        if not pulled:
            _run(["docker", "rmi", DNS_PROBE_IMAGE])
            return Check("Container DNS", WARN, f"couldn't pull {DNS_PROBE_IMAGE} to check it",
                         "Docker couldn't reach its registry. Check your network and `docker pull` yourself.")
    try:
        try:
            proc = subprocess.run(
                ["docker", "run", "--rm", "--name", name, "--network", "bridge", DNS_PROBE_IMAGE,
                 "nslookup", DNS_PROBE_NAME],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=DNS_PROBE_TIMEOUT)
            # The server's own "Address:" comes first; an answer is an address after a "Name:" line
            _, found, answer = proc.stdout.partition(b"Name:")
            resolved = proc.returncode == 0 and bool(found) and b"Address" in answer
        except subprocess.TimeoutExpired:
            resolved = False
    finally:
        _run(["docker", "rm", "-f", name])
        if not had_image:
            _run(["docker", "rmi", DNS_PROBE_IMAGE])
    if resolved:
        return Check("Container DNS", OK, "containers on Docker's default network can resolve names")
    return Check("Container DNS", FAIL, "containers on Docker's default network can't resolve names",
                 f"Local builds need this. Common with a VPN connected, or on VMs whose DNS only answers over TCP. "
                 f"How to fix: {DNS_FIX_URL}")


REACH_PROBE_TIMEOUT = 10
REACH_FIX_URL = "https://github.com/gdcc/gh-dataverse-pr/blob/main/docs/troubleshooting.md#containers-unreachable"


def _answers(url: str, timeout: float) -> bool:
    """True once url answers "ok", trying until timeout. A published port accepts connections even when
    the container behind it can't be reached, so only an answer from the container counts."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=3) as resp:
                if resp.read().strip() == b"ok":
                    return True
        except Exception:
            pass
        time.sleep(1)
    return False


def check_container_reachable() -> Check:
    """Can this machine reach a container through a published port? `up` waits for Dataverse that way.
    VPN clients such as Cisco Secure Client can drop all traffic to Docker's networks: the stack then
    starts, but `up` never hears from it. Leaves no trace, like the DNS probe."""
    had_image = _run(["docker", "image", "inspect", DNS_PROBE_IMAGE]).returncode == 0
    name = f"gh-dataverse-pr-reach-{os.getpid()}"
    started = reached = False
    try:
        started = _run(["docker", "run", "-d", "--rm", "--name", name, "-p", "127.0.0.1::8080", DNS_PROBE_IMAGE,
                        "sh", "-c", "mkdir /www && echo ok > /www/index.html && httpd -f -p 8080 -h /www"]
                       ).returncode == 0
        if started:
            port = _run(["docker", "port", name, "8080"]).stdout.decode().strip().rpartition(":")[2]
            reached = port.isdigit() and _answers(f"http://127.0.0.1:{port}/", REACH_PROBE_TIMEOUT)
    finally:
        _run(["docker", "rm", "-f", name])
        if not had_image:
            _run(["docker", "rmi", DNS_PROBE_IMAGE])
    if not started:
        return Check("Containers reachable", WARN, "not checked: the probe container didn't start")
    if reached:
        return Check("Containers reachable", OK, "a container's published port answers")
    return Check("Containers reachable", FAIL, "a container's published port doesn't answer",
                 f"Is a VPN connected? It can block traffic to Docker's networks. How to fix: {REACH_FIX_URL}")


def check_build_tools(java_required: int) -> list[Check]:
    """What a local build needs on top of running the stack. Only checked when one is offered."""
    checks = []
    for name, why in (("git", "to fetch the PR's source"), ("mvn", "Maven, to build Dataverse")):
        path = shutil.which(name)
        checks.append(Check(f"{name} on PATH", OK, path) if path
                      else Check(f"{name} on PATH", FAIL, "missing", f"Install {name} ({why})."))

    major = java_major()
    if major is None:
        checks.append(Check("JDK", FAIL, "no java found", f"Install JDK {java_required} and put it on PATH "
                                                         f"(or set JAVA_HOME)."))
    elif major < java_required:
        checks.append(Check("JDK", FAIL, f"{major}", f"Dataverse needs JDK {java_required}. Set JAVA_HOME to one."))
    elif major > java_required:
        checks.append(Check("JDK", WARN, f"{major}, but CI uses {java_required}",
                            f"If the build fails, set JAVA_HOME to a JDK {java_required}."))
    else:
        checks.append(Check("JDK", OK, f"{major}"))

    proc = _run(["docker", "buildx", "version"])
    checks.append(Check("docker buildx", OK, proc.stdout.decode().split()[1] if proc.stdout.split() else "")
                  if proc.returncode == 0
                  else Check("docker buildx", FAIL, "missing", "Install the Docker buildx plugin; the image build uses it."))
    checks.append(check_container_dns())
    return checks


def check_workdir_space(state_root: Path) -> Check:
    free = _free_gb(state_root)
    if free is None:
        return Check("Disk space for downloads", WARN, f"can't read {state_root}")
    if free < NEED_WORKDIR_GB:
        return Check("Disk space for downloads", FAIL, f"{free:.1f} GB free at {state_root}",
                     f"Needs about {NEED_WORKDIR_GB} GB. Set XDG_STATE_HOME to put it elsewhere.")
    return Check("Disk space for downloads", OK, f"{free:.1f} GB free")


def port_in_use(port: int, host_ip: str = "") -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex((host_ip or "127.0.0.1", port)) == 0


def holder(port: int) -> str:
    """The container publishing this port, if it's a container."""
    proc = _run(["docker", "ps", "--filter", f"publish={port}", "--format", "{{.Names}}"])
    names = proc.stdout.decode().split() if proc.returncode == 0 else []
    return f"container {names[0]}" if names else "another program"


def ports_at(repo: str, ref: str) -> list[tuple[str, int, str, int]]:
    """The ports the compose file at ref publishes: (service, host port, host ip, container port)."""
    with tempfile.TemporaryDirectory(prefix="gh-dataverse-pr-") as tmp:
        src = Path(tmp)
        github.fetch(repo, ref, compose.COMPOSE_FILE, src)
        try:
            github.fetch(repo, ref, compose.ENV_FILE, src)
        except github.NotFound:
            pass
        return compose.published_ports(compose.render(src, "dvpr-doctor"))


def check_ports(repo: str, ref: str, label: str) -> Check:
    try:
        ports = ports_at(repo, ref)
    except DvprError as e:
        return Check("Ports", FAIL, f"couldn't read the compose file at {label}", e.message)
    busy = [(svc, port) for svc, port, ip, _ in ports if port_in_use(port, ip)]
    if busy:
        listing = ", ".join(f"{port} for {svc} (held by {holder(port)})" for svc, port in busy)
        offset = portmap.find_offset(ports, set(), port_in_use)
        if offset is None:
            return Check("Ports", FAIL, f"in use: {listing}, and no free set 10000 up either",
                         "Stop whatever holds them, such as another stack or your own docker-compose-dev.yml stack.")
        return Check("Ports", OK, f"in use: {listing}; a stack would use them {offset} higher "
                                  f"(Dataverse at {next((p[1] + offset for p in ports if p[3] == 8080), '?')})")
    return Check("Ports", OK, f"{len(ports)} free ({', '.join(str(p[1]) for p in sorted(ports, key=lambda p: p[1]))})")


def run_checks(repo: str, ref: str, label: str, state_root: Path) -> list[Check]:
    checks = [check_platform(), check_python(), *check_programs()]
    have_gh = shutil.which("gh") is not None
    if have_gh:
        checks.append(check_gh_auth())
    info = docker_info() if shutil.which("docker") else None
    checks += check_docker(info)
    if info is not None and info.get("ServerVersion") is not None:
        checks.append(check_container_reachable())
    checks.append(check_workdir_space(state_root))
    if have_gh and info is not None and all(c.result != FAIL for c in checks if c.name == "gh logged in"):
        checks.append(check_ports(repo, ref, label))
    else:
        checks.append(Check("Ports", WARN, "not checked", "Needs gh and Docker working first."))
    return checks


def report(checks: list[Check], *, verbose: bool = False, ready: str = "Machine ready") -> bool:
    """Print the checks. True if none failed.

    Compact (for `up`): only what isn't ok, then one line. Verbose (`doctor`): every check."""
    if verbose:
        width = max(len(c.name) for c in checks)
        for c in checks:
            mark = {OK: paint("✓", GREEN), WARN: paint("!", ORANGE), FAIL: paint("✗", RED)}[c.result]
            say(f"{mark} {c.name:<{width}}  {c.detail}")
            if c.hint and c.result != OK:
                detail(f"{'':<{width}}{c.hint}")
    else:
        for c in checks:
            if c.result == OK:
                continue
            (warn if c.result == WARN else fail)(f"{c.name}: {c.detail}")
            if c.hint:
                detail(c.hint)
    passed = all(c.result != FAIL for c in checks)
    if passed and not verbose:
        ok(ready)
    return passed
