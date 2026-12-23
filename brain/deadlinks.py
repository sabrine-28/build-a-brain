"""Links that lead nowhere, repaired by `brain update` (`brain check` stops the site on them).

- To a file of a source's repository that was not imported (`../examples/input.toml` in a
  tool's docs): to the file on the repository's website, or plain text if it has none.
- To an imported page that was renamed and edited here: to the page as it is named now,
  known by the source page both came from.
- To a page whose name has other capitals: to the page. Windows and macOS open it anyway,
  the site does not.
- To a page a source with `mirror: true` deleted: plain text. Its reviewed connections go.
- To a page people deleted: only listed (`deleted`), and made plain text when they say so
  (`unlink`), since the page may have been renamed instead.

A link that never led anywhere is left for `brain check` to report.
"""

from __future__ import annotations

import functools
import json
import posixpath
import re
from pathlib import Path
from urllib.parse import quote, unquote

from brain import moves
from brain.links import Target, find_targets, is_external, split_anchor
from brain.pages import content_sha, read_page, split_front_matter, unedited
from brain.project import Brain, git

_CLOSE = re.compile(r""">?[ \t]*(?:"[^"\n]*"|'[^'\n]*'|\([^)\n]*\))?[ \t]*\)""")


def _dead(text: str, page: str, files: set[str]) -> list[Target]:
    out = []
    for t in find_targets(text):
        if is_external(t.dest) or t.dest.startswith("#") or not split_anchor(t.dest)[0].strip():
            continue
        if moves._resolve(split_anchor(t.dest)[0], posixpath.dirname(page), files) is None:
            out.append(t)
    return out


def _without_link(text: str, t: Target) -> str:
    """The text with one link replaced by its words."""
    opening = text.rfind("](", 0, t.start + 1)
    closing = _CLOSE.match(text, t.end)
    depth, i = 1, opening - 1
    while i >= 0 and depth:
        if text[i] in "[]" and text[i - 1:i] != "\\":
            depth += 1 if text[i] == "]" else -1
        i -= 1
    if opening < 0 or depth or not closing:
        return text
    start = i + 1
    words = text[start + 1:opening]
    if start and text[start - 1] == "!":
        start -= 1
    return text[:start] + words + text[closing.end():]


def _pages(brain: Brain):
    """(path in the vault, text) of every page."""
    for page in sorted(f for f in moves._files(brain) if f.endswith(".md")):
        yield page, read_page(brain.vault / page, raw=True)


def _save(brain: Brain, records: dict, page: str, text: str) -> None:
    """Write a page; an imported one nobody edited stays "not edited", and keeps its updates."""
    path = brain.vault / page
    raw = path.read_bytes()
    path.write_text(text.replace("\r\n", "\n"), encoding="utf-8", newline="\n")
    if page in records and unedited(raw, records[page][1].get("sha", "")):
        record = records[page][1]
        record.setdefault("src", record["sha"])
        record["sha"] = content_sha(path.read_bytes())


def match_case(brain: Brain) -> list[str]:
    files, records = moves._files(brain), moves._records_by_path(brain)
    lower: dict[str, list[str]] = {}
    for f in files:
        lower.setdefault(f.lower(), []).append(f)
    fixed = 0
    for page, text in _pages(brain):
        new = text
        for t in reversed(_dead(text, page, files)):
            path, anchor = split_anchor(t.dest)
            named = [path.lstrip("/"), path.lstrip("/") + ".md", posixpath.join(posixpath.dirname(page), path)]
            found = next((lower[k][0] for k in (posixpath.normpath(unquote(n).strip()).lower() for n in named)
                          if len(lower.get(k, [])) == 1), None)
            if found:
                new = moves._apply(new, [(t, found + anchor)])
                fixed += 1
        if new != text:
            _save(brain, records, page, new)
    if fixed:
        brain.save_lock()
    return [f"{fixed} links with other capitals than their page: corrected"] if fixed else []


# ------------------------------------------------------------------ files of a repository


def _repository(brain: Brain, source: dict):
    """(the local copy of a source's repository, the commit imported), or None."""
    cache = brain.cache / "sources" / source["id"]
    commit = ((brain.lock.get("sources") or {}).get(source["id"]) or {}).get("commit")
    if source.get("wiki_urls") or not commit or not (cache / "HEAD").is_file():
        return None
    return (cache, commit) if git(cache, "cat-file", "-e", f"{commit}^{{commit}}").returncode == 0 else None


def _in_repository(source: dict, path: str) -> str:
    sub = str(source.get("path") or "").strip("/")
    return posixpath.normpath(posixpath.join("" if sub == "." else sub, path))


def link_repository_files(brain: Brain) -> list[str]:
    from brain.sources import repo_url
    files, records = moves._files(brain), moves._records_by_path(brain)
    known = {s["id"]: s for s in brain.sources()}
    repos: dict = {}            # asked of git only for a source with such a link
    fixed = pages = 0
    for page, text in _pages(brain):
        source = known.get(records[page][0]) if page in records else None
        origin = records[page][1].get("from", "") if source else ""
        dead = _dead(text, page, files) if source and not origin.startswith("(") else []
        if not dead:
            continue
        if source["id"] not in repos:
            repos[source["id"]] = _repository(brain, source)
        repo = repos[source["id"]]
        if not repo:
            continue
        new, count = text, 0
        for t in reversed(dead):
            path, anchor = split_anchor(t.dest)
            at = _in_repository(source, posixpath.join(posixpath.dirname(origin), unquote(path).strip()))
            kind = "" if at.startswith("..") else git(repo[0], "cat-file", "-t", f"{repo[1]}:{at}").stdout.strip()
            if kind not in ("blob", "tree"):
                continue
            url = repo_url(source, quote(at), kind)
            new = new[:t.start] + url + anchor + new[t.end:] if url else _without_link(new, t)
            count += 1
        if new != text:
            _save(brain, records, page, new)
            fixed += count
            pages += 1
    if fixed:
        brain.save_lock()
    return [f"{fixed} links to files that were not imported, in {pages} pages: to the source's website "
            f"(plain text if it has none)"] if fixed else []


# ------------------------------------------------------------------ removed pages


@functools.lru_cache(maxsize=4)
def _history(root: Path, head: str) -> tuple[frozenset, dict[str, str]]:
    """The pages in the last commit, and page -> the last commit that deleted it. Read in one
    go: starting git once per link takes minutes on Windows."""
    now = git(root, "ls-tree", "-r", "-z", "--name-only", head, "--", "vault").stdout.split("\0")
    log = git(root, "log", "--full-history", "-m", "--no-renames", "--diff-filter=D", "--format=%x01%H",
              "--name-only", "-z", head, "--", "vault").stdout
    deleted: dict[str, str] = {}
    commit = ""
    for part in log.replace("\x01", "\0\x01").split("\0"):
        part = part.strip("\n")
        if part.startswith("\x01"):
            commit = part[1:].strip()
        elif part.endswith(".md"):
            deleted.setdefault(part, commit)
    return frozenset(now), deleted


@functools.lru_cache(maxsize=1024)
def _show(root: Path, commit: str, name: str) -> str | None:
    shown = git(root, "show", f"{commit}:{name}")
    return shown.stdout if shown.returncode == 0 else None


def _last_version(brain: Brain, page: str, head: str) -> str | None:
    """The text of a page that is gone, as git last had it."""
    name = f"vault/{page}"
    if not head:
        return None
    now, deleted = _history(brain.root, head)
    if name in now:
        return _show(brain.root, head, name)
    if name not in deleted:
        return None
    first = _show(brain.root, f"{deleted[name]}^1", name)
    return first if first is not None else _show(brain.root, f"{deleted[name]}^2", name)


def _head(brain: Brain) -> str:
    done = git(brain.root, "rev-parse", "-q", "--verify", "HEAD")
    return done.stdout.strip() if done.returncode == 0 else ""


def _places(t: Target, page: str) -> list[str]:
    """The pages a link can mean: from the vault's root, or beside the page it is in."""
    path = unquote(split_anchor(t.dest)[0]).strip()
    path = path if path.endswith(".md") else path + ".md"
    out = [posixpath.normpath(path.lstrip("/"))]
    if not path.startswith("/"):
        out.append(posixpath.normpath(posixpath.join(posixpath.dirname(page), path)))
    return [p for p in dict.fromkeys(out) if not p.startswith("..")]


def _removed(brain: Brain) -> dict[str, tuple[str, list[str]]]:
    """Pages that are gone but still linked -> (their last text, the pages linking to them)."""
    files = moves._files(brain)
    linked: dict[str, list[str]] = {}
    for page, text in _pages(brain):
        for t in _dead(text, page, files):
            for path in _places(t, page):
                if page not in linked.setdefault(path, []):
                    linked[path].append(page)
    head = _head(brain) if linked else ""
    texts = {p: _last_version(brain, p, head) for p in linked}
    return {p: (texts[p], by) for p, by in sorted(linked.items()) if texts[p] is not None}


def _origin(text: str) -> tuple:
    front, _ = split_front_matter(text)
    return front.get("source"), front.get("source_path")


def follow_edited_renames(brain: Brain) -> list[str]:
    now: dict[tuple, list[str]] = {}
    gone = _removed(brain)
    for page, text in _pages(brain) if gone else ():
        if all(_origin(text)):
            now.setdefault(_origin(text), []).append(page)
    mapping = {}
    for page, (text, _by) in gone.items():
        found = now.get(_origin(text), [])
        if len(found) == 1 and found[0] not in mapping.values():
            mapping[page] = found[0]
    if not mapping:
        return []
    from brain.flat import stem
    return [f"{len(mapping)} pages renamed and edited, known by their source: "
            + ", ".join(f"{stem(o)} -> {stem(n)}" for o, n in mapping.items()),
            *moves.apply_moves(brain, mapping, moved=True)]


def unlink(brain: Brain, removed: set[str]) -> str:
    """Links to pages that are gone become plain text; their reviewed connections go."""
    files, records = moves._files(brain), moves._records_by_path(brain)
    count = pages = 0
    for page, text in _pages(brain):
        new = text
        for t in reversed(_dead(text, page, files)):
            if removed & set(_places(t, page)):
                changed = _without_link(new, t)
                count += changed != new
                new = changed
        if new != text:
            _save(brain, records, page, new)
            pages += 1
    brain.save_lock()
    dropped = drop_connections(brain, removed)
    return (f"links to removed pages made plain text: {count} in {pages} pages ({', '.join(sorted(removed))})"
            + (f"; {dropped} reviewed connections dropped" if dropped else ""))


def drop_connections(brain: Brain, removed) -> int:
    from brain.check import RELATIONSHIPS
    path = brain.root / RELATIONSHIPS
    if not path.is_file():
        return 0
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return 0      # `brain check` reports it
    kept = [r for r in data if not (isinstance(r, dict) and {r.get("source"), r.get("target")} & set(removed))]
    if len(kept) != len(data):
        path.write_text(json.dumps(kept, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    return len(data) - len(kept)


def unlink_mirrored(brain: Brain) -> list[str]:
    removed = set()
    for page, (text, _by) in _removed(brain).items():
        sid, origin = _origin(text)
        source = brain.source(sid) if sid and origin else None
        repo = _repository(brain, source) if source and source.get("mirror") else None
        if repo and git(repo[0], "cat-file", "-e", f"{repo[1]}:{_in_repository(source, origin)}").returncode != 0:
            removed.add(page)
    return [unlink(brain, removed)] if removed else []


def deleted(brain: Brain) -> dict[str, list[str]]:
    """Pages people deleted that are still linked -> the pages linking to them."""
    return {p: by for p, (_text, by) in _removed(brain).items()}
