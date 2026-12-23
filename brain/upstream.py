"""What to do when a source renames or deletes pages.

- Renames are followed: `brain update` asks git which pages were renamed between the two
  commits (or, for a folder that is not a git repository, matches pages whose text is
  identical), and treats the brain's copy as the renamed page instead of keeping the old
  copy and importing a duplicate.
- Deletions are recorded (`gone` in the page's brain.lock record) and listed in the task
  list, because whether to keep a page depends on why it was deleted.
- `brain prune [<source>]` removes, in one go, pages deleted in their source that were not
  edited in the brain, are not linked from other pages and have no typed connections.
- A source with `mirror: true` always follows the source: its pages are overwritten even
  if edited here, and pages deleted in the source are removed from the brain.
"""

from __future__ import annotations

import json
import posixpath
import re
from pathlib import Path

from brain.links import find_targets, is_external, split_anchor
from brain.pages import GENERATED_RE, read_page, split_front_matter, unedited
from brain.project import Brain, BrainError, git


def git_renames(brain: Brain, source: dict, old: str, new: str) -> dict[str, str]:
    """old -> new source paths of pages git saw renamed between two commits."""
    cache = brain.cache / "sources" / source["id"]
    if not old or not new or old == new or not (cache / "HEAD").is_file():
        return {}
    proc = git(cache, "diff", "-M", "--name-status", "-z", old, new)
    if proc.returncode != 0:
        return {}
    parts = proc.stdout.split("\0")
    out, i = {}, 0
    sub = str(source.get("path") or "").strip("/")
    while i < len(parts) - 1:
        status = parts[i]
        if status.startswith("R") and i + 2 < len(parts):
            a, b = parts[i + 1], parts[i + 2]
            i += 3
            if sub not in ("", "."):
                if not (a.startswith(sub + "/") and b.startswith(sub + "/")):
                    continue
                a, b = a[len(sub) + 1:], b[len(sub) + 1:]
            if a.lower().endswith(".md") and b.lower().endswith(".md"):
                out[a] = b
        else:
            i += 2 if status else 1
    return out


def _body(data: bytes) -> str:
    text = data.decode("utf-8", errors="replace")
    _front, body = split_front_matter(GENERATED_RE.sub("\n", text))
    return re.sub(r"\s+", " ", body).strip()


def content_renames(brain: Brain, files: dict, gone: list[str], new_planned: dict[str, bytes],
                    plan_origin: dict[str, str]) -> dict[str, str]:
    """For sources without git history: a deleted page whose text is the same as a new
    page's is that page renamed. old -> new source paths."""
    bodies = {}
    for planned, data in new_planned.items():
        if planned.endswith(".md"):
            bodies.setdefault(_body(data), plan_origin[planned])
    out = {}
    for rel in gone:
        path = brain.vault / rel
        if not rel.endswith(".md") or not path.exists():
            continue
        new = bodies.get(_body(path.read_bytes()))
        if new and new not in out.values():
            out[files[rel]["from"]] = new
    return out


# ------------------------------------------------------------------ links into a page


def inbound(brain: Brain) -> dict[str, set[str]]:
    """page -> the pages that link to it (generated sections left out)."""
    from brain.moves import _files, _resolve
    all_files = _files(brain)
    out: dict[str, set[str]] = {}
    for page in (f for f in all_files if f.endswith(".md")):
        text = GENERATED_RE.sub("\n", read_page(brain.vault / page))
        for t in find_targets(text):
            if is_external(t.dest) or t.dest.startswith("#"):
                continue
            found = _resolve(split_anchor(t.dest)[0], posixpath.dirname(page), all_files)
            if found and found[0] != page:
                out.setdefault(found[0], set()).add(page)
    return out


def connected(brain: Brain) -> set[str]:
    path = brain.root / "knowledge" / "relationships.json"
    try:
        rel = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
    except ValueError:
        return set()
    return {e.get(k) for e in rel if isinstance(e, dict) for k in ("source", "target")}


def gone_pages(brain: Brain, sid: str | None = None) -> list[tuple[str, str, dict]]:
    """(source id, vault path, record) of pages deleted in their source and still here."""
    out = []
    for s, state in (brain.lock.get("sources") or {}).items():
        if sid and s != sid:
            continue
        for rel, rec in (state.get("files") or {}).items():
            if rec.get("gone") and (brain.vault / rel).exists():
                out.append((s, rel, rec))
    return sorted(out, key=lambda x: x[1])


def describe_gone(brain: Brain) -> list[str]:
    links, conn = inbound(brain), connected(brain)
    lines = []
    for sid, rel, rec in gone_pages(brain):
        notes = []
        if not unedited((brain.vault / rel).read_bytes(), rec.get("sha", "")):
            notes.append("edited in the brain")
        if links.get(rel):
            notes.append(f"linked from {len(links[rel])} pages")
        if rel in conn:
            notes.append("has typed connections")
        lines.append(f"- `{rel}` (from {sid}: `{rec.get('from')}`)" + (f": {', '.join(notes)}" if notes else
                     ": not edited, not linked (`brain prune` removes it)"))
    return lines


# ------------------------------------------------------------------ brain prune


def prune(brain: Brain, sid: str | None = None, *, dry_run: bool = False,
          only: set[str] | None = None) -> list[str]:
    """Remove pages deleted in their source (all, one source's, or `only` these paths)."""
    if sid and not brain.source(sid):
        raise BrainError(f"no source `{sid}` in brain.yml (see `brain status`)")
    links, conn = inbound(brain), connected(brain)
    removed, kept = [], []
    for s, rel, rec in gone_pages(brain, sid):
        if only is not None and rel not in only:
            continue
        reasons = []
        if not unedited((brain.vault / rel).read_bytes(), rec.get("sha", "")):
            reasons.append("edited in the brain")
        if links.get(rel):
            reasons.append(f"linked from {', '.join(sorted(links[rel])[:3])}"
                           + (" ..." if len(links[rel]) > 3 else ""))
        if rel in conn:
            reasons.append("has typed connections")
        if reasons:
            kept.append(f"  kept {rel}: {'; '.join(reasons)}")
            continue
        removed.append(rel)
        if not dry_run:
            (brain.vault / rel).unlink()
            brain.lock["sources"][s]["files"].pop(rel, None)
    # records of gone pages that were already deleted by hand
    if not dry_run:
        for s, state in (brain.lock.get("sources") or {}).items():
            if sid and s != sid:
                continue
            for rel in [r for r, rec in state.get("files", {}).items()
                        if rec.get("gone") and not (brain.vault / r).exists()]:
                state["files"].pop(rel)
        brain.save_lock()
        _prune_dirs(brain, removed)
    verb = "would remove" if dry_run else "removed"
    out = [f"{verb} {len(removed)} pages deleted in their source"] + [f"  {r}" for r in removed]
    if kept:
        out += [f"{len(kept)} deleted in their source but kept:"] + kept
    if not removed and not kept:
        out = ["no pages deleted in their source"]
    return out


def _prune_dirs(brain: Brain, removed: list[str]) -> None:
    for rel in removed:
        d = posixpath.dirname(rel)
        while d:
            p = brain.vault / d
            if p.is_dir() and not any(p.iterdir()):
                p.rmdir()
                d = posixpath.dirname(d)
            else:
                break
