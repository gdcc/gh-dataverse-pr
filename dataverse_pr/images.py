"""Loading the artifact's images under per-PR tags, without disturbing the person's own images.

`docker load` would tag what it loads as gdcc/dataverse:unstable and so on, replacing any local image
with that name, and the image another stack's local build has just made. So load() renames the images
inside the archive on its way to `docker load`: they arrive as dvpr-12345/gdcc/dataverse:unstable and
the gdcc/* names are never touched.

A local build can't name its images that way: they come out of Maven as gdcc/*. adopt() gives them
their per-PR names and puts the original names back as they were.
"""
from __future__ import annotations

import io
import json
import subprocess
import tarfile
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


CONTAINERD_NAME = "io.containerd.image.name"


def _rename(ref: str, prefix: str) -> str:
    """gdcc/dataverse:unstable -> dvpr-1/gdcc/dataverse:unstable; docker.io/gdcc/x:y -> docker.io/dvpr-1/gdcc/x:y"""
    for registry in ("docker.io/library/", "docker.io/"):
        if ref.startswith(registry):
            return "docker.io/" + prefix + ref[len(registry):]
    return prefix + ref


def rename_metadata(name: str, data: bytes, prefix: str) -> bytes:
    """The archive's own record of image names, with prefix put before each: manifest.json and
    repositories (docker save's format) and index.json's containerd annotation (the OCI layout)."""
    doc = json.loads(data)
    if name == "manifest.json":
        for entry in doc:
            entry["RepoTags"] = [_rename(t, prefix) for t in entry.get("RepoTags") or []]
    elif name == "repositories":
        doc = {_rename(repo, prefix): tags for repo, tags in doc.items()}
    elif name == "index.json":
        for m in doc.get("manifests") or []:
            ann = m.get("annotations") or {}
            if CONTAINERD_NAME in ann:
                ann[CONTAINERD_NAME] = _rename(ann[CONTAINERD_NAME], prefix)
    return json.dumps(doc).encode()


def retag_stream(src, dst, prefix: str) -> None:
    """Copy an image archive (a tar stream) from src to dst, renaming its images (rename_metadata)."""
    with tarfile.open(fileobj=src, mode="r|*") as tin, tarfile.open(fileobj=dst, mode="w|", format=tarfile.PAX_FORMAT) as tout:
        for member in tin:
            if member.isfile() and member.name.lstrip("./") in ("manifest.json", "repositories", "index.json"):
                data = rename_metadata(member.name.lstrip("./"), tin.extractfile(member).read(), prefix)
                member.size = len(data)
                tout.addfile(member, io.BytesIO(data))
            elif member.isfile():
                tout.addfile(member, tin.extractfile(member))
            else:
                tout.addfile(member)


def load(images_tar_zst: Path, pr: Key) -> dict[str, str]:
    """zstd -dc images.tar.zst | (rename) | docker load. Returns original name -> per-PR name of each image."""
    prefix = tag_prefix(pr)
    zstd = subprocess.Popen(["zstd", "-dc", str(images_tar_zst)], stdout=subprocess.PIPE)
    loader = subprocess.Popen(["docker", "load"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    error = None
    try:
        retag_stream(zstd.stdout, loader.stdin, prefix)
    except (tarfile.TarError, ValueError, OSError) as e:
        error = f"{type(e).__name__}: {e}"
    finally:
        zstd.stdout.close()
        try:
            loader.stdin.close()
        except OSError:
            pass
    out, err = loader.communicate()
    if zstd.wait() != 0 or loader.returncode != 0 or error:
        raise DvprError("Loading the images failed:\n" + (error or err.decode(errors="replace").strip()))
    mapping = {}
    for line in out.decode().splitlines():
        if line.startswith("Loaded image: "):
            mine = line[len("Loaded image: "):].strip()
            if mine.startswith("docker.io/"):
                mine = mine[len("docker.io/"):]
            if mine.startswith(prefix):
                mapping[mine[len(prefix):]] = mine
    if not mapping:
        raise DvprError("The artifact's images.tar.zst contained no tagged images.")
    return mapping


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
