"""Helpers for reading pages and git repositories."""

from __future__ import annotations

import copy
import functools
import hashlib
import re
import subprocess
import time
from pathlib import Path

import yaml

HOME = "home"  # a GitLab wiki's front page

# Sections that `brain update` (or a brain's own scripts) writes into pages and rewrites
# every time: page lists, related pages, knowledge connections. They are not the page's
# content, so they never make an imported page count as "edited in the brain".
GENERATED_RE = re.compile(
    r"\n*<!-- brain:(?P<name>[\w-]+) start -->.*?<!-- brain:(?P=name) end -->\n?"
    r"|\n*<!-- knowledge-connections:start -->.*?<!-- knowledge-connections:end -->\n?",
    re.S)


def block(name: str, content: str) -> str:
    return f"<!-- brain:{name} start -->\n{content.rstrip()}\n<!-- brain:{name} end -->"


def set_block(text: str, name: str, content: str | None, *, after: str | None = None) -> str:
    """Put a generated section in a page (replacing the one already there), at the end
    unless `after` (a heading line) is found; None or "" removes it."""
    pattern = re.compile(rf"\n*<!-- brain:{re.escape(name)} start -->.*?<!-- brain:{re.escape(name)} end -->\n?", re.S)
    new = block(name, content) if content else ""
    if pattern.search(text):
        return pattern.sub(("\n\n" + new + "\n") if new else "\n", text, count=1)
    if not new:
        return text
    if after and after in text:
        i = text.index(after) + len(after)
        return text[:i] + "\n\n" + new + "\n" + text[i:]
    return text.rstrip("\n") + "\n\n" + new + "\n"


# Front-matter keys the brain owns, not the page's source: which nodes a page belongs to
# (set by people, AI assistants or `brain update`), and what makes a page a node. Like
# generated sections, they never make an imported page count as edited, and `brain update`
# keeps them when it refreshes the page from its source.
BRAIN_KEYS = ("nodes", "suggested_nodes", "node", "link", "part_of")   # part_of: older brains, see flat.one_line


def plain(text: str) -> str:
    """Text as `brain` writes it. git on Windows checks files out with other line endings, and
    some editors start a file with a mark (BOM): both would hide the page's front matter."""
    return text.removeprefix("\ufeff").replace("\r\n", "\n")


def _plain_bytes(data: bytes) -> bytes:
    if b"\0" in data:       # an image, a PDF: not text
        return data
    return data.removeprefix(b"\xef\xbb\xbf").replace(b"\r\n", b"\n")


def _front_bounds(text: str) -> tuple[int, int] | None:
    """(start, end) of the front matter's YAML lines, if the page has front matter."""
    if not text.startswith("---\n"):
        return None
    end = text.find("\n---", 3)
    return (4, end + 1) if end != -1 else None


def strip_keys(text: str, keys=BRAIN_KEYS) -> str:
    """The page without the given top-level front-matter keys (their lines and any
    indented or `- ` lines below them). Nothing else changes."""
    bounds = _front_bounds(text)
    if not bounds:
        return text
    start, end = bounds
    lines = text[start:end].splitlines(keepends=True)
    out, skipping = [], False
    for line in lines:
        top = re.match(r"([A-Za-z_][\w-]*)\s*:", line)
        if top and not line[:1].isspace():
            skipping = top.group(1) in keys
        elif not (line.startswith((" ", "\t", "-")) and skipping):
            skipping = False
        if not skipping:
            out.append(line)
    return text[:start] + "".join(out) + text[end:]


def set_front(text: str, **values) -> str:
    """Set (or, with None or an empty list, remove) top-level front-matter keys, keeping
    every other line as it is. A page without front matter gets some."""
    text = strip_keys(plain(text), tuple(values))
    add = {k: v for k, v in values.items() if v not in (None, [], "")}
    if not add:
        return text
    lines = ""
    for key, value in add.items():  # lists on one line (`nodes: [a, b]`), the rest as usual
        if isinstance(value, (list, tuple)):
            flow = yaml.safe_dump(list(value), allow_unicode=True, width=1000, default_flow_style=True)
            lines += f"{key}: {flow.strip()}\n"
        else:
            lines += yaml.safe_dump({key: value}, allow_unicode=True, width=1000, default_flow_style=False)
    bounds = _front_bounds(text)
    if not bounds:
        return f"---\n{lines}---\n\n{text.lstrip(chr(10))}"
    _start, end = bounds
    return text[:end] + lines + text[end:]


# What `brain` itself puts in front matter: a header of only these, above another one, is not
# something a person wrote.
_WRITTEN_KEYS = {*BRAIN_KEYS, "title", "source", "harvested_from", "source_file"}


def join_headers(text: str) -> str:
    """A page whose front matter was not recognised (line endings, see `plain`) was given a
    second one above it: both as one. The upper one is newer; lists are joined."""
    upper, body = split_front_matter(text)
    if not upper or not set(upper) <= _WRITTEN_KEYS or not plain(body).startswith("---\n"):
        return text
    lower, _ = split_front_matter(body)
    if not {"title", "source", "node", "nodes", "tags"} & set(lower):
        return text
    keys = {}
    for key, value in upper.items():
        old = lower.get(key)
        if isinstance(value, list) and isinstance(old, list):
            value = old + [v for v in value if v not in old]
        if value != old:
            keys[key] = value
    return set_front(body, **keys)


def strip_generated(data: bytes) -> bytes:
    data = _plain_bytes(data)
    text = data.decode("utf-8", errors="replace")
    stripped = strip_keys(GENERATED_RE.sub("\n", text))
    if stripped == text:
        return data
    return (stripped.rstrip("\n") + "\n").encode("utf-8")


def carry_keys(old: bytes, new: bytes) -> bytes:
    """`new` (a page refreshed from its source) with the brain's own front-matter keys
    from `old` (the page in the brain)."""
    front, _ = split_front_matter(old.decode("utf-8", errors="replace"))
    keep = {k: front[k] for k in BRAIN_KEYS if k in front}
    if not keep:
        return new
    return set_front(new.decode("utf-8", errors="replace"), **keep).encode("utf-8")


def content_sha(data: bytes) -> str:
    """The hash `brain update` records for what it wrote: generated sections left out."""
    return hashlib.sha256(strip_generated(data)).hexdigest()


def unedited(data: bytes, recorded: str) -> bool:
    """Whether a page is still what `brain update` last wrote (hash `recorded`), apart
    from generated sections. Writing a section can change the page's trailing blank
    lines, so those are allowed to differ."""
    if hashlib.sha256(data).hexdigest() == recorded:
        return True
    # Records written before `sha` left the brain's own keys out counted the page's `nodes`:
    # those are recognised with the keys still in.
    cores = (strip_generated(data).decode("utf-8", errors="replace"),
             GENERATED_RE.sub("\n", _plain_bytes(data).decode("utf-8", errors="replace")))
    return any(hashlib.sha256((core.rstrip("\n") + tail).encode("utf-8")).hexdigest() == recorded
               for core in cores for tail in ("\n", "", "\n\n"))


def title_for(key: str, label: str = "Home") -> str:
    if key.lower() == HOME:
        return label
    return key.rsplit("/", 1)[-1].replace("-", " ")


_read: dict[str, tuple[tuple, bytes, str]] = {}     # file -> (size, times, number), bytes, text


def read_page(path: Path, *, raw: bool = False) -> str:
    """A page's text, opened again only when the file changed: one `brain update` looks at every
    page many times, and opening files is slow on Windows. `raw`: line endings as they are."""
    st = path.stat()
    mark = (st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino)
    held = _read.get(str(path))
    if held is None or held[0] != mark:
        now = time.time_ns()
        data = path.read_bytes()
        text = data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
        held = (mark, data, text)
        if now - st.st_mtime_ns > 3_000_000_000:   # else it could change again under the same time
            _read[str(path)] = held
        else:
            _read.pop(str(path), None)
    return held[1].decode("utf-8", errors="replace") if raw else held[2]


@functools.lru_cache(maxsize=4096)
def _yaml(header: str):
    """A page's front matter: `brain update` reads each page's many times."""
    return yaml.safe_load(header) or {}


def split_front_matter(text: str) -> tuple[dict, str]:
    text = plain(text)
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        if end != -1:
            try:
                data = _yaml(text[4:end])
                if isinstance(data, dict):
                    return copy.deepcopy(data), text[end + 4:].lstrip("\n")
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
