"""Turning the PR's docker-compose-dev.yml into a stack this tool owns.

The PR's compose file is rendered to JSON by `docker compose config`, so no YAML handling is needed
here, then rewritten so that the stack:
  - uses the images loaded from the PR's artifact, under per-PR tags, and never builds or pulls them
  - has no fixed container names (dev_dataverse...), so several stacks can run side by side
  - keeps its data in named volumes, which `down` removes, instead of bind mounts on disk
  - still answers to each service's hostname (postgres, solr...) on its networks
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

from .util import DvprError, output

COMPOSE_FILE = "docker-compose-dev.yml"
ENV_FILE = ".env"
# Bind mounts under these directories aren't fetched from GitHub:
DATA_DIR = "docker-dev-volumes"  # becomes named volumes
WAR_DIR = "target"  # the exploded WAR, from the artifact


def normalize(ref: str) -> str:
    """gdcc/keycloak -> gdcc/keycloak:latest, docker.io/library/postgres:17 -> postgres:17"""
    for prefix in ("docker.io/library/", "docker.io/"):
        if ref.startswith(prefix):
            ref = ref[len(prefix):]
    if "@" not in ref and ":" not in ref.rsplit("/", 1)[-1]:
        ref += ":latest"
    return ref


def maven_substitute(text: str, props: dict[str, str]) -> str:
    """Replace ${prop} with its value, as the docker-maven-plugin does with Maven properties before
    it hands docker-compose-dev.yml to Docker. CI's -Ddataverse.* properties only reach the stack this way."""
    for name, value in props.items():
        text = text.replace("${" + name + "}", value)
    return text


def clean_env() -> dict[str, str]:
    """Only what Docker itself needs. CI renders the compose file from .env and Maven properties alone,
    so variables exported in the person's shell (POSTGRES_VERSION...) mustn't leak in."""
    keep = ("PATH", "HOME", "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME")
    env = {k: v for k, v in os.environ.items() if k in keep or k.startswith("DOCKER_")}
    return env


def render(src_dir: Path, project: str) -> dict:
    """`docker compose config` of the PR's compose file, as JSON, with paths made absolute."""
    proc = subprocess.run(
        ["docker", "compose", "-p", project, "--project-directory", str(src_dir),
         "-f", str(src_dir / COMPOSE_FILE), "config", "--format", "json"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=clean_env(),
    )
    if proc.returncode != 0:
        raise DvprError(f"docker compose couldn't read the PR's {COMPOSE_FILE}:\n"
                        + proc.stderr.decode(errors="replace").strip())
    return json.loads(proc.stdout)


def _under(path: str, root: Path) -> Path | None:
    p = Path(path)
    try:
        return p.relative_to(root)
    except ValueError:
        return None


def needed_files(config: dict, src_dir: Path, artifact_images: set[str]) -> list[str]:
    """Repo paths the stack mounts or builds from, besides its data and the WAR."""
    paths: set[str] = set()
    for svc in config["services"].values():
        for vol in svc.get("volumes") or []:
            if vol.get("type") != "bind":
                continue
            rel = _under(vol["source"], src_dir)
            if rel is None or rel.parts[0] in (DATA_DIR, WAR_DIR):
                continue
            paths.add(rel.as_posix())
        build = svc.get("build")
        if build and normalize(svc.get("image", "")) not in artifact_images:
            rel = _under(build["context"], src_dir)
            if rel is not None:
                paths.add(rel.as_posix())
    return sorted(paths)


def rewrite(config: dict, *, src_dir: Path, image_map: dict[str, str], allow_builds: bool = False) -> dict:
    """Make the rendered config this tool's own. image_map: normalized artifact image -> per-PR tag."""
    volumes: dict[str, dict] = {}
    for name, svc in config["services"].items():
        svc.pop("container_name", None)

        image = normalize(svc.get("image", ""))
        if image in image_map:
            svc["image"] = image_map[image]
            svc["pull_policy"] = "never"
            svc.pop("build", None)
        elif svc.get("build") and not allow_builds:
            raise DvprError(f'Service "{name}" builds image {image}, which isn\'t in the PR\'s artifact.',
                            hint="This tool only runs images that CI built; it doesn't build any itself.")

        hostname = svc.get("hostname")
        if hostname:
            nets = svc.get("networks") or {"default": None}
            for net, opts in list(nets.items()):
                opts = dict(opts or {})
                aliases = opts.get("aliases") or []
                if hostname not in aliases:
                    opts["aliases"] = aliases + [hostname]
                nets[net] = opts
            svc["networks"] = nets

        for vol in svc.get("volumes") or []:
            if vol.get("type") != "bind":
                continue
            rel = _under(vol["source"], src_dir)
            if rel is None or rel.parts[0] != DATA_DIR:
                continue
            vname = "-".join(rel.parts[1:]) or "data"
            volumes[vname] = {}
            vol["type"] = "volume"
            vol["source"] = vname
            vol.pop("bind", None)
            # A bind mount starts empty; don't let Docker copy the image's files in, as it would
            # into a new named volume.
            vol["volume"] = {"nocopy": True}

    if volumes:
        config.setdefault("volumes", {}).update(volumes)
    return config


def published_ports(config: dict) -> list[tuple[str, int, str, int]]:
    """(service, host port, host ip, container port) for every published port."""
    found = []
    for name, svc in config["services"].items():
        for port in svc.get("ports") or []:
            if port.get("published"):
                found.append((name, int(port["published"]), port.get("host_ip", ""), int(port["target"])))
    return found


_LOCALHOST_PORT = re.compile(r"(?<![\w.-])(localhost|127\.0\.0\.1):(\d+)\b")


def published_host_ports(config: dict) -> set[int]:
    return {int(p["published"]) for svc in config["services"].values()
            for p in svc.get("ports") or [] if p.get("published")}


def move_urls(text: str, published: set[int], offset: int) -> str:
    """localhost:<port> and 127.0.0.1:<port> moved by offset, for each published port."""
    def move(m):
        port = int(m.group(2))
        return f"{m.group(1)}:{port + offset}" if port in published else m.group(0)
    return _LOCALHOST_PORT.sub(move, text)


def find_urls(text: str, ports: set[int]) -> list[str]:
    """localhost:<port> and 127.0.0.1:<port> in text, for these ports."""
    return [m.group(0) for m in _LOCALHOST_PORT.finditer(text) if int(m.group(2)) in ports]


def shift_ports(config: dict, offset: int) -> dict:
    """Publish every port `offset` higher, for a stack running beside another one.

    Some services tell browsers where to find them, as http://localhost:<published port> in an
    environment variable or the command (Keycloak's KC_HOSTNAME, the previewers' PREVIEWERS_PROVIDER_URL).
    Those move with the ports. Names such as s3.localhost:4566 don't: containers use them too, at the
    container's own port. isolation.stray_urls() finds what's left."""
    if not offset:
        return config
    published = published_host_ports(config)

    def move(text: str) -> str:
        return move_urls(text, published, offset)

    for svc in config["services"].values():
        for port in svc.get("ports") or []:
            if port.get("published"):
                port["published"] = str(int(port["published"]) + offset)
        env = svc.get("environment")
        if isinstance(env, dict):
            svc["environment"] = {k: move(v) if isinstance(v, str) else v for k, v in env.items()}
        elif isinstance(env, list):
            svc["environment"] = [move(v) for v in env]
        cmd = svc.get("command")
        if isinstance(cmd, str):
            svc["command"] = move(cmd)
        elif isinstance(cmd, list):
            svc["command"] = [move(c) for c in cmd]
    return config


def env_value(svc: dict, key: str) -> str | None:
    """A service's environment variable, matched without regard to case."""
    env = svc.get("environment") or {}
    pairs = env.items() if isinstance(env, dict) else ((e.split("=", 1) + [""])[:2] for e in env)
    return next((v for k, v in pairs if k.lower() == key.lower()), None)


def set_env(svc: dict, key: str, value: str) -> None:
    env = svc.get("environment")
    if isinstance(env, list):
        env.append(f"{key}={value}")
    else:
        svc["environment"] = dict(env or {}, **{key: value})


def service_with_image(config: dict, image: str) -> str | None:
    for name, svc in config["services"].items():
        if svc.get("image") == image:
            return name
    return None


def service_running(config: dict, needle: str) -> str | None:
    """The first service whose command mentions needle, e.g. bootstrap.sh."""
    for name, svc in config["services"].items():
        cmd = svc.get("command") or []
        if isinstance(cmd, str):
            cmd = [cmd]
        if any(needle in part for part in cmd):
            return name
    return None


def write(config: dict, path: Path) -> None:
    path.write_text(json.dumps(config, indent=2) + "\n")


def compose_cmd(project: str, compose_json: Path, *args: str) -> list[str]:
    return ["docker", "compose", "--progress", "quiet", "-p", project, "-f", str(compose_json), *args]


def project_names() -> list[str]:
    out = output(["docker", "compose", "ls", "-a", "--format", "json"])
    return [p["Name"] for p in json.loads(out or "[]")]
