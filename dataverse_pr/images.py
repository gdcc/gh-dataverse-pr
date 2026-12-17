"""Loading the artifact's images under per-PR tags, without disturbing the person's own images.

`docker load` tags what it loads as gdcc/dataverse:unstable and so on, replacing any local image
with that name. So the tool notes what those names pointed to before, loads, gives each loaded image
a per-PR name (dvpr-12345/gdcc/dataverse:unstable) and puts the original names back as they were.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from .util import DvprError, Key, run, slug


def tag_prefix(pr: Key) -> str:
    return f"dvpr-{slug(pr)}/"


def local_tags() -> dict[str, str]:
    """name:tag -> image ID for every tagged local image."""
    proc = run(["docker", "image", "ls", "--no-trunc", "--format", "{{.Repository}}:{{.Tag}} {{.ID}}"])
    tags = {}
    for line in proc.stdout.decode().splitlines():
        ref, _, image_id = line.partition(" ")
        if "<none>" not in ref:
            tags[ref] = image_id
    return tags


def load(images_tar_zst: Path) -> list[str]:
    """zstd -dc images.tar.zst | docker load. Returns the names it loaded."""
    zstd = subprocess.Popen(["zstd", "-dc", str(images_tar_zst)], stdout=subprocess.PIPE)
    proc = subprocess.run(["docker", "load"], stdin=zstd.stdout, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    zstd.stdout.close()
    if zstd.wait() != 0 or proc.returncode != 0:
        raise DvprError("Loading the images failed:\n" + proc.stderr.decode(errors="replace").strip())
    names = []
    for line in proc.stdout.decode().splitlines():
        if line.startswith("Loaded image: "):
            names.append(line[len("Loaded image: "):].strip())
    if not names:
        raise DvprError("The artifact's images.tar.zst contained no tagged images.")
    return names


def adopt(loaded: list[str], before: dict[str, str], pr: Key) -> dict[str, str]:
    """Give each loaded image its per-PR name and restore the original names. Returns original -> per-PR."""
    mapping = {}
    for name in loaded:
        mine = tag_prefix(pr) + name
        run(["docker", "tag", name, mine])
        if name in before:
            run(["docker", "tag", before[name], name])
        else:
            run(["docker", "rmi", name])  # only removes the name: the image keeps its per-PR one
        mapping[name] = mine
    return mapping


def pr_tags(pr: Key) -> list[str]:
    return [ref for ref in local_tags() if ref.startswith(tag_prefix(pr))]


def missing(refs: list[str]) -> list[str]:
    """Which of these images aren't on this machine yet (and so will be pulled)."""
    have = local_tags()
    out = []
    for ref in refs:
        if ref in have:
            continue
        if run(["docker", "image", "inspect", ref], check=False).returncode != 0:
            out.append(ref)
    return out
