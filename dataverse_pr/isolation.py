"""Keeping stacks that run side by side apart, whatever docker-compose-dev.yml says tomorrow.

Compose already scopes most of a stack to its project (dvpr-<N>): containers, and networks and volumes
it names itself. compose.rewrite() drops fixed container names and turns the data bind mounts into
named volumes; ports move (ports.py). What's left is what the compose file can share on purpose:

  - shared(): things two stacks would both use. A network or volume with a `name:` of its own is
    renamed into the project, which keeps it apart. What can't be renamed, an `external` one, the host's
    network (network_mode: host or container:...), a writable bind mount outside the stack's own
    directory, or the Docker socket, is reported. `up` refuses to run such a stack beside another.
  - stray_urls(): addresses that still send a browser to the usual ports after they moved, so a test
    on this stack would end up on another one. `up` warns, and `status --json` lists them.

    python3 -m dataverse_pr.isolation <directory with docker-compose-dev.yml> checks a compose file as
    a second stack would use it: exit 1 if anything is shared or a stray URL is found.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from . import compose

DOCKER_SOCKETS = ("/var/run/docker.sock", "/run/docker.sock")
SKIP_KEYS = ("healthcheck",)  # run inside the container: localhost there is the container itself
MAX_SCAN = 1_000_000  # bytes: mounted files larger than this aren't read for URLs


def shared(config: dict, src_dir: Path, project: str) -> list[str]:
    """Rename networks and volumes into the project, and return what's still shared between stacks."""
    found = []
    for kind in ("networks", "volumes"):
        for key, spec in (config.get(kind) or {}).items():
            spec = spec or {}
            config[kind][key] = spec
            if spec.get("external"):
                found.append(f'{kind[:-1]} "{key}" is external ({spec.get("name", key)}): every stack uses the same one')
            elif spec.get("name") and not spec["name"].startswith(project + "_"):
                spec["name"] = f"{project}_{key}"
    for name, svc in config["services"].items():
        mode = svc.get("network_mode")
        if mode and mode not in ("bridge", "none", "default") and not mode.startswith("service:"):
            found.append(f'service "{name}" uses network_mode {mode}')
        for vol in svc.get("volumes") or []:
            if vol.get("type") != "bind":
                continue
            source = vol.get("source", "")
            if source in DOCKER_SOCKETS:
                found.append(f'service "{name}" mounts the Docker socket ({source})')
            elif compose._under(source, src_dir) is None and not vol.get("read_only"):
                found.append(f'service "{name}" mounts {source} from this machine, writable')
    return found


def _strings(node, path: str):
    if isinstance(node, str):
        yield path, node
    elif isinstance(node, dict):
        for k, v in node.items():
            if k not in SKIP_KEYS:
                yield from _strings(v, f"{path}.{k}" if path else str(k))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _strings(v, f"{path}[{i}]")


def stray_urls(config: dict, src_dir: Path, usual_ports: set[int], settings: dict[str, str] | None = None) -> list[str]:
    """localhost URLs at the usual ports, which on a moved stack lead to another stack: in the compose
    file, in CI's settings, and in the files the stack mounts from its directory."""
    found = []
    for path, text in _strings(config.get("services", {}), "services"):
        found += [f"{path}: {url}" for url in compose.find_urls(text, usual_ports)]
    for key, value in (settings or {}).items():
        found += [f"setting {key}: {url}" for url in compose.find_urls(value, usual_ports)]
    seen = set()
    for svc in config["services"].values():
        for vol in svc.get("volumes") or []:
            rel = compose._under(vol.get("source", ""), src_dir) if vol.get("type") == "bind" else None
            if rel is None or rel.parts[0] in (compose.DATA_DIR, compose.WAR_DIR):
                continue
            base = src_dir / rel
            for f in [base] if base.is_file() else sorted(p for p in base.rglob("*") if p.is_file()):
                if f in seen or f.stat().st_size > MAX_SCAN:
                    continue
                seen.add(f)
                text = f.read_text(errors="replace")
                found += [f"{f.relative_to(src_dir)}: {url}" for url in compose.find_urls(text, usual_ports)]
    return found


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    src = Path(argv[0]).resolve()
    project = "dvpr-isolation-check"
    config = compose.rewrite(compose.render(src, project), src_dir=src, image_map={}, allow_builds=True)
    usual = compose.published_host_ports(config)
    problems = shared(config, src, project)
    strays = stray_urls(compose.shift_ports(config, 10000), src, usual)
    print(json.dumps({"shared": problems, "stray_urls": strays}, indent=2))
    return 1 if problems or strays else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
