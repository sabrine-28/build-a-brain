"""Find Markdown link targets and resolve them the way GitLab wikis do.

GitLab wiki rules (https://docs.gitlab.com/user/project/wiki/markdown/):
- a bare slug, `Page` or `Folder/Page`, is resolved from the wiki root;
- `./x` and `../x` are relative to the current page's folder;
- `/x` is from the wiki root;
- `uploads/...` attachments live at the wiki root.
GitLab also matches page names case-insensitively and turns spaces into hyphens.
"""

from __future__ import annotations

import functools
import re
from dataclasses import dataclass
from posixpath import normpath
from urllib.parse import unquote

SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:|^//")
FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


@dataclass(frozen=True)
class Target:
    start: int  # span of the destination text inside the document
    end: int
    dest: str


def code_mask(text: str) -> list[tuple[int, int]]:
    """Character ranges inside fenced code blocks or inline code spans."""
    ranges: list[tuple[int, int]] = []
    pos = 0
    fence: str | None = None
    fence_start = 0
    for line in text.splitlines(keepends=True):
        m = FENCE_RE.match(line)
        if fence is None and m:
            fence, fence_start = m.group(1)[0] * 3, pos
        elif fence is not None and m and m.group(1).startswith(fence):
            ranges.append((fence_start, pos + len(line)))
            fence = None
        elif fence is None:
            for cm in re.finditer(r"(`+)(?:(?!\1).)+?\1", line):
                ranges.append((pos + cm.start(), pos + cm.end()))
        pos += len(line)
    if fence is not None:
        ranges.append((fence_start, len(text)))
    return ranges


def _inside(i: int, ranges: list[tuple[int, int]]) -> bool:
    return any(a <= i < b for a, b in ranges)


def find_targets(text: str) -> list[Target]:
    """Destinations of inline links and images, `[text](dest "title")`, outside code."""
    return list(_targets(text))


@functools.lru_cache(maxsize=4096)      # an update looks at the same text for several reasons
def _targets(text: str) -> tuple[Target, ...]:
    mask = code_mask(text)
    targets: list[Target] = []
    i = text.find("](")
    while i != -1:
        start = i + 2
        if not _inside(i, mask):
            span = _parse_destination(text, start)
            if span:
                a, b = span
                targets.append(Target(a, b, text[a:b]))
        i = text.find("](", start)
    return tuple(targets)


def _parse_destination(text: str, i: int) -> tuple[int, int] | None:
    n = len(text)
    while i < n and text[i] in " \t":
        i += 1
    if i < n and text[i] == "<":
        j = text.find(">", i)
        return (i + 1, j) if j != -1 and "\n" not in text[i:j] else None
    depth, j = 0, i
    while j < n:
        c = text[j]
        if c == "\\" and j + 1 < n:
            j += 2
            continue
        if c == "\n":
            break
        if c in " \t":
            # GitLab accepts spaces in wiki links, e.g. (Guides/Getting started).
            # Keep going unless what follows is a link title: "...", '...' or (...).
            rest = text[j:].lstrip(" \t")
            if not rest or rest[0] in "\"'(\n" or rest[0] == ")":
                break
        if c == "(":
            depth += 1
        elif c == ")":
            if depth == 0:
                break
            depth -= 1
        j += 1
    return (i, j) if j > i else None


def is_external(dest: str) -> bool:
    return bool(SCHEME_RE.match(dest))


def split_anchor(dest: str) -> tuple[str, str]:
    path, sep, anchor = dest.partition("#")
    path = path.split("?", 1)[0]
    return path, (sep + anchor if sep else "")


def wiki_path(dest: str, page_dir: str, wiki_urls: list[str]) -> tuple[list[str], str] | None:
    """Turn a link destination into candidate wiki-root paths (without .md, best first)
    and its #anchor. Returns None for external links and same-page anchors."""
    dest = dest.strip()
    if not dest or dest.startswith("#"):
        return None
    for prefix in wiki_urls:
        if dest.lower().startswith(prefix.lower()):
            path, anchor = split_anchor(dest[len(prefix):])
            return [_normalise(path)], anchor
    if is_external(dest):
        return None
    path, anchor = split_anchor(dest)
    path = unquote(path)
    if path.startswith("/"):
        return [_normalise(path.lstrip("/"))], anchor
    relative = _normalise(f"{page_dir}/{path}") if page_dir else _normalise(path)
    if path.startswith("./") or path.startswith("../"):
        return [relative], anchor
    # Bare slug: GitLab resolves pages from the wiki root, but files with an extension
    # relative to the page. Try both, root first (uploads/ always lives at the root).
    root = _normalise(path)
    return ([root, relative] if relative != root else [root]), anchor


def _normalise(path: str) -> str:
    path = unquote(path).strip().replace(" ", "-").rstrip("/")
    if path.lower().endswith(".md"):
        path = path[:-3]
    path = normpath(path) if path else ""
    return "" if path in (".", "..") or path.startswith("../") else path
