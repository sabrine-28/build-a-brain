"""Helpers for reading pages and git repositories."""

from __future__ import annotations

import subprocess
from pathlib import Path

import yaml

HOME = "home"  # a GitLab wiki's front page


def title_for(key: str, label: str = "Home") -> str:
    if key.lower() == HOME:
        return label
    return key.rsplit("/", 1)[-1].replace("-", " ")


def split_front_matter(text: str) -> tuple[dict, str]:
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        if end != -1:
            try:
                data = yaml.safe_load(text[4:end]) or {}
                if isinstance(data, dict):
                    return data, text[end + 4:].lstrip("\n")
            except yaml.YAMLError:
                pass
    return {}, text


def read_tree(repo: Path, commit: str) -> dict[str, bytes] | None:
    """Every file (blob) in `commit`, as stored by git, keyed by repo-relative path."""
    try:
        listing = subprocess.run(["git", "-C", str(repo), "ls-tree", "-r", "-z", commit],
                                 capture_output=True, timeout=60)
        if listing.returncode != 0:
            return None
        entries = []  # (path, object id)
        for record in listing.stdout.split(b"\0"):
            if not record:
                continue
            info, _, path = record.partition(b"\t")
            _mode, kind, oid = info.split(b" ")
            if kind == b"blob":  # skip nested submodules
                entries.append((path.decode("utf-8"), oid.decode("ascii")))
        batch = subprocess.run(["git", "-C", str(repo), "cat-file", "--batch"],
                               input="".join(f"{oid}\n" for _, oid in entries).encode("ascii"),
                               capture_output=True, timeout=120)
        if batch.returncode != 0:
            return None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    out, files, pos = batch.stdout, {}, 0
    for path, _oid in entries:  # output is "<oid> blob <size>\n<bytes>\n" per input line
        header_end = out.index(b"\n", pos)
        size = int(out[pos:header_end].split(b" ")[2])
        start = header_end + 1
        files[path] = out[start:start + size]
        pos = start + size + 1
    return files
