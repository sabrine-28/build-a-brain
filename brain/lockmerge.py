"""What `brain sync` sorts out by itself when git cannot merge two people's changes.

- brain.lock is brain's own record: the two versions are joined entry by entry (`merge`).
  A page's record is one entry, never a mix; where the two differ, the one that matches the
  page as it is now is kept (`settle`), so an imported page nobody edited keeps its updates.
- Sections brain writes in pages (related pages, a node's pages, ...) are written again by
  the next `brain update`: either version will do, so this computer's is kept.
- A page deleted on one side, where the other side changed only such sections, stays deleted.

What people wrote is never chosen for them.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from brain.pages import strip_generated, unedited
from brain.project import LOCK, VAULT, BrainError, git

_NONE = object()
_START = re.compile(r"<!-- brain:[\w-]+ start -->|<!-- knowledge-connections:start -->")
_END = re.compile(r"<!-- brain:[\w-]+ end -->|<!-- knowledge-connections:end -->")
MARKER = "<<<<<<< "


# ------------------------------------------------------------------ brain.lock


def merge(base, ours, theirs, path: tuple = ()):
    """Three versions as one: what one side changed is taken, tables and lists are joined,
    and where both changed the same entry differently, ours is kept."""
    if ours is _NONE and theirs is _NONE or ours == theirs:
        return ours
    if ours == base:
        return theirs
    if theirs == base:
        return ours
    record = len(path) == 4 and path[0] == "sources" and path[2] == "files"
    if isinstance(ours, dict) and isinstance(theirs, dict) and not record:
        base = base if isinstance(base, dict) else {}
        out = {}
        for k in [*ours, *(k for k in theirs if k not in ours)]:
            value = merge(base.get(k, _NONE), ours.get(k, _NONE), theirs.get(k, _NONE), (*path, k))
            if value is not _NONE:
                out[k] = value
        return out
    if isinstance(ours, list) and isinstance(theirs, list):
        base = base if isinstance(base, list) else []
        return [x for x in ours if x in theirs or x not in base] + \
               [x for x in theirs if x not in ours and x not in base]
    return ours


def settle(root: Path, base: dict, ours: dict, theirs: dict) -> dict:
    """The joined lock, with each imported page's record matching the page in the vault."""
    out = merge(base, ours, theirs)
    for sid, state in (out.get("sources") or {}).items():
        files = state.setdefault("files", {})
        mine, other = (((v.get("sources") or {}).get(sid) or {}).get("files") or {} for v in (ours, theirs))
        for rel in sorted({*mine, *other}):
            page = root / VAULT / rel
            if mine.get(rel) == other.get(rel) or not page.is_file():
                continue
            data = page.read_bytes()
            for record in (files.get(rel), mine.get(rel), other.get(rel)):
                if record and unedited(data, record.get("sha", "")):
                    files[rel] = record
                    break
        # Moved on one side: the record under the old path goes
        here = {r.get("from") for rel, r in files.items() if (root / VAULT / rel).is_file()}
        for rel in [rel for rel, r in files.items() if not (root / VAULT / rel).is_file()
                    and r.get("from") in here and not str(r.get("from")).startswith("(")]:
            files.pop(rel)
    return out


def _stage(root: Path, n: int, path: str) -> str | None:
    shown = git(root, "show", f":{n}:{path}")
    return shown.stdout if shown.returncode == 0 else None


def _write(root: Path, lock: dict) -> None:
    text = json.dumps(lock, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
    (root / LOCK).write_text(text, encoding="utf-8", newline="\n")


def _parsed(texts) -> list[dict]:
    try:
        return [json.loads(t) if t else {} for t in texts]
    except ValueError as exc:
        raise BrainError(f"{LOCK} could not be read in one of the two versions to join: {exc}. "
                         f"`brain undo` takes the sync back.") from exc


def settle_lock(root: Path) -> None:
    """During a merge, while git still holds both versions of brain.lock: write them as one."""
    texts = [_stage(root, n, LOCK) for n in (1, 2, 3)]
    if any(texts[1:]):
        _write(root, settle(root, *_parsed(texts)))


def repair_merged_lock(root: Path) -> bool:
    """git merged brain.lock line by line without a conflict, but not into valid JSON."""
    try:
        json.loads((root / LOCK).read_text(encoding="utf-8"))
        return False
    except FileNotFoundError:
        return False
    except ValueError:
        pass
    common = git(root, "merge-base", "HEAD^1", "HEAD^2").stdout.strip()
    texts = [git(root, "show", f"{at}:{LOCK}").stdout for at in (common, "HEAD^1", "HEAD^2")]
    _write(root, settle(root, *_parsed(texts)))
    return True


# ------------------------------------------------------------------ pages


def _written(lines: list[str], inside: bool) -> tuple[list[str], bool]:
    """The lines outside brain's own sections, and whether a section is still open."""
    out = []
    for line in lines:
        if inside:
            inside = not _END.search(line)
        elif _START.search(line):
            inside = not _END.search(line)
        elif line.strip():
            out.append(line.rstrip())
    return out, inside


def settle_text(text: str) -> str:
    """A page with conflict markers, without those where only brain's own sections differ."""
    out, inside, lines, i = [], False, text.split("\n"), 0
    while i < len(lines):
        if not lines[i].startswith(MARKER):
            _, inside = _written([lines[i]], inside)
            out.append(lines[i])
            i += 1
            continue
        end = next((j for j in range(i, len(lines)) if lines[j].startswith(">>>>>>> ")), None)
        mid = next((j for j in range(i, end or 0) if lines[j].rstrip() == "======="), None)
        if end is None or mid is None:
            return "\n".join(out + lines[i:])      # edited by hand halfway: leave the rest alone
        ours, theirs = lines[i + 1:mid], lines[mid + 1:end]
        ours = ours[:next((j for j, x in enumerate(ours) if x.startswith("||||||| ")), len(ours))]
        mine, after = _written(ours, inside)
        if (mine, after) == _written(theirs, inside):
            out += ours
        else:
            out += lines[i:end + 1]
        inside = after
        i = end + 1
    return "\n".join(out)


def settle_pages(root: Path) -> list[str]:
    """Settle what brain can in the pages git left in conflict. Returns the pages that stay
    deleted (deleted on one side, only brain's own sections changed on the other)."""
    gone = []
    for f, stages in unmerged(root).items():
        if not (f.startswith(f"{VAULT}/") and f.endswith(".md")):
            continue
        path = root / f
        if {2, 3} <= stages:
            if not path.is_file():
                continue
            text = path.read_bytes().decode("utf-8", errors="replace").replace("\r\n", "\n")
            new = settle_text(text)
            if new != text:
                path.write_text(new, encoding="utf-8", newline="\n")
                if MARKER not in new:
                    git(root, "add", "--", f, check=True)
        elif 1 in stages and len(stages) == 2:
            old, new = (strip_generated((_stage(root, n, f) or "").encode("utf-8")) for n in sorted(stages))
            if old.strip() == new.strip():
                git(root, "rm", "--quiet", "--force", "--", f, check=True)
                gone.append(f)
    return gone


def unmerged(root: Path) -> dict[str, set[int]]:
    """Files git could not merge -> which versions it holds (1 common, 2 ours, 3 theirs)."""
    out: dict[str, set[int]] = {}
    for line in git(root, "ls-files", "--unmerged", "-z").stdout.split("\0"):
        info, _, path = line.partition("\t")
        if path:
            out.setdefault(path, set()).add(int(info.split(" ")[2]))
    return out
