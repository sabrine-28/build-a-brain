"""Move pages around the brain without losing their source or their links.

A brain is organised by topic, not by where pages came from. Each imported page keeps
its origin (`source` and `source_path` in its front matter, and its record in
brain.lock), so `brain update` finds it wherever it is.

- `brain move <path> <folder or new path>` moves a page, a file or a whole folder:
  links to it from every page are rewritten, its own relative links still work, its
  record in brain.lock follows it, and the old path is kept as a redirect in brain.lock.
- `placement()` decides where a page that is new in a source goes: a rule in the
  source's `place` setting, else where the pages next to it in the source were moved,
  else its usual place if the source's folder is still in use, else `inbox/`.
- `adopt_moved()` finds imported pages that were moved by hand (in Obsidian, or with
  `git mv`) by their front matter, so they keep receiving updates too.
"""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
from pathlib import Path
from urllib.parse import unquote

from brain.links import find_targets, is_external, split_anchor
from brain.pages import content_sha, split_front_matter, unedited
from brain.project import Brain, BrainError

INBOX = "inbox"
SVG_HREF_RE = re.compile(r'(<a\b[^>]*?\bhref=")([^"]+)(")')
RELATIONSHIPS = "knowledge/relationships.json"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _needs_brackets(dest: str) -> bool:
    return bool(re.search(r"[\s()<>]", dest))


# ------------------------------------------------------------------ link rewriting


def remap_links(text: str, mapping: dict[str, str]) -> str:
    """Point links (and links inside inlined SVG charts) given as vault-root paths in
    `mapping` at their new paths. Anchors are kept; nothing else changes."""
    if not mapping:
        return text
    replacements = []
    for t in find_targets(text):
        path, anchor = split_anchor(t.dest)
        new = mapping.get(unquote(path))
        if new is not None:
            replacements.append((t, new + anchor))
    text = _apply(text, replacements)

    def href(m):
        path, anchor = split_anchor(m.group(2))
        new = mapping.get(unquote(path))
        return m.group(1) + new + anchor + m.group(3) if new is not None else m.group(0)
    return SVG_HREF_RE.sub(href, text)


def _apply(text: str, replacements) -> str:
    for t, new in sorted(replacements, key=lambda r: r[0].start, reverse=True):
        start, end = t.start, t.end
        bracketed = start > 0 and text[start - 1] == "<" and end < len(text) and text[end] == ">"
        if not bracketed and _needs_brackets(new):
            new = f"<{new}>"
        text = text[:start] + new + text[end:]
    return text


def _resolve(dest_path: str, page_dir: str, files: set[str]) -> tuple[str, bool] | None:
    """The vault file a link points to, and whether the link is written from the vault
    root (the brain's own style) rather than relative to the page."""
    path = unquote(dest_path).strip()
    if not path:
        return None
    root = posixpath.normpath(path.lstrip("/"))
    for cand in (root, root + ".md", root + "/index.md"):
        if cand in files:
            return cand, True
    if path.startswith("/") or not page_dir:
        return None
    rel = posixpath.normpath(f"{page_dir}/{path}")
    for cand in (rel, rel + ".md", rel + "/index.md"):
        if cand in files and not cand.startswith("../"):
            return cand, False
    return None


def _rewrite_page(text: str, page_old: str, page_new: str, mapping: dict[str, str],
                  files: set[str]) -> str:
    """Links in one page after a move. Links to moved files get their new path. A moved
    page's links written relative to its old folder are rewritten from the vault root,
    so they still work from the new folder."""
    moved_page = page_old != page_new
    page_dir = posixpath.dirname(page_old)
    replacements = []
    for t in find_targets(text):
        if is_external(t.dest) or t.dest.startswith("#"):
            continue
        path, anchor = split_anchor(t.dest)
        found = _resolve(path, page_dir, files)
        if found is None:
            continue
        target, from_root = found
        new = mapping.get(target)
        if new is not None or (moved_page and not from_root):
            replacements.append((t, (new or target) + anchor))
    text = _apply(text, replacements)

    def href(m):  # links inside a page's inlined SVG charts follow too
        path, anchor = split_anchor(m.group(2))
        if is_external(m.group(2)) or m.group(2).startswith("#"):
            return m.group(0)
        found = _resolve(path, page_dir, files)
        if found is None:
            return m.group(0)
        target, from_root = found
        new = mapping.get(target)
        if new is None and not (moved_page and not from_root):
            return m.group(0)
        return m.group(1) + (new or target) + anchor + m.group(3)
    return SVG_HREF_RE.sub(href, text)


def retarget_links(brain: Brain, mapping: dict[str, str]) -> int:
    """Point links to vault paths (removed pages) at other addresses, e.g. the page on its
    source's website. An imported page nobody edited stays "not edited". Returns how many
    pages changed."""
    if not mapping:
        return 0
    files = _files(brain) | set(mapping)
    records = _records_by_path(brain)
    changed = 0
    for page in sorted(f for f in _files(brain) if f.endswith(".md")):
        p = brain.vault / page
        raw = p.read_bytes()
        text = raw.decode("utf-8", errors="replace")
        reps = []
        for t in find_targets(text):
            if is_external(t.dest) or t.dest.startswith("#"):
                continue
            path, anchor = split_anchor(t.dest)
            found = _resolve(path, posixpath.dirname(page), files)
            if found and found[0] in mapping:
                reps.append((t, mapping[found[0]] + anchor))
        new = _apply(text, reps)
        if new != text:
            p.write_text(new, encoding="utf-8", newline="\n")
            changed += 1
            if page in records and unedited(raw, records[page][1].get("sha", "")):
                record = records[page][1]
                record.setdefault("src", record["sha"])
                record["sha"] = content_sha(p.read_bytes())
    return changed


def follow_redirects(brain: Brain) -> list[str]:
    """Links (and links in inlined SVG charts) that point at a page's old path, kept as a
    redirect in brain.lock when it moved, are pointed at where the page is now. Run by
    `brain update`, so links missed by an earlier move are repaired."""
    redirects = brain.lock.get("redirects") or {}
    if not redirects:
        return []
    files = _files(brain)

    def now(path: str) -> str | None:
        seen = set()
        while path in redirects and path not in seen:
            seen.add(path)
            path = redirects[path]
        return path if path in files else None

    fixed_pages, fixed = 0, 0
    records = _records_by_path(brain)
    for page in sorted(f for f in files if f.endswith(".md")):
        p = brain.vault / page
        raw = p.read_bytes()
        text = raw.decode("utf-8", errors="replace")
        page_dir = posixpath.dirname(page)
        reps = []
        for t in find_targets(text):
            if is_external(t.dest) or t.dest.startswith("#"):
                continue
            path, anchor = split_anchor(t.dest)
            key = posixpath.normpath(unquote(path).strip().lstrip("/")) if path.strip() else ""
            if key and _resolve(path, page_dir, files) is None and now(key):
                reps.append((t, now(key) + anchor))
        new = _apply(text, reps)
        count = len(reps)

        def href(m):
            nonlocal count
            path, anchor = split_anchor(m.group(2))
            key = posixpath.normpath(unquote(path).strip().lstrip("/")) if path.strip() else ""
            if not key or is_external(m.group(2)) or _resolve(path, page_dir, files) is not None or not now(key):
                return m.group(0)
            count += 1
            return m.group(1) + now(key) + anchor + m.group(3)
        new = SVG_HREF_RE.sub(href, new)
        if new != text:
            p.write_text(new, encoding="utf-8", newline="\n")
            fixed_pages += 1
            fixed += count
            if page in records and unedited(raw, records[page][1].get("sha", "")):
                # an imported page nobody edited stays "not edited": it keeps its updates
                record = records[page][1]
                record.setdefault("src", record["sha"])
                record["sha"] = content_sha(p.read_bytes())
    if fixed:
        brain.save_lock()
    return [f"{fixed} links to old paths repaired in {fixed_pages} pages (redirects in brain.lock)"] if fixed else []


# ------------------------------------------------------------------ brain move


def _vault_rel(brain: Brain, path: str) -> str:
    p = Path(path)
    if p.is_absolute():
        try:
            p = p.resolve().relative_to(brain.vault.resolve())
        except ValueError:
            raise BrainError(f"{path} is not in this brain's vault/") from None
    rel = p.as_posix().strip("/")
    if rel.startswith("vault/"):
        rel = rel[len("vault/"):]
    rel = posixpath.normpath(rel) if rel else ""
    if rel in ("", ".") or rel.startswith(".."):
        raise BrainError(f"{path}: give a path inside vault/, e.g. methods/dft.md")
    return rel


def _files(brain: Brain) -> set[str]:
    out, todo = set(), [("", str(brain.vault))]
    while todo:          # the folder's own listing says what is a file: none is asked one by one
        at, folder = todo.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for e in entries:
            if e.name.startswith("."):
                continue
            if e.is_dir():
                if not e.is_symlink():
                    todo.append((f"{at}{e.name}/", e.path))
            elif e.is_file():
                out.add(at + e.name)
    return out


def plan_move(brain: Brain, src: str, dest: str) -> dict[str, str]:
    """Old -> new vault paths for moving `src` (a file or folder) to `dest`: a folder
    (it goes inside, keeping its name) or a new path (a rename)."""
    old = _vault_rel(brain, src)
    target = _vault_rel(brain, dest)
    old_path = brain.vault / old
    if not old_path.exists():
        raise BrainError(f"vault/{old} does not exist")
    if old_path.is_dir():
        # Into an existing folder (keeping its name), else renamed to `target`.
        new_root = f"{target}/{posixpath.basename(old)}" if (brain.vault / target).is_dir() else target
        if new_root == old or new_root.startswith(old + "/"):
            raise BrainError(f"cannot move vault/{old} into itself")
        files = sorted(p.relative_to(brain.vault).as_posix() for p in old_path.rglob("*") if p.is_file())
        mapping = {f: new_root + f[len(old):] for f in files}
    else:
        is_folder = dest.endswith(("/", "\\")) or (brain.vault / target).is_dir() \
            or posixpath.splitext(target)[1].lower() != posixpath.splitext(old)[1].lower()
        mapping = {old: f"{target}/{posixpath.basename(old)}" if is_folder else target}
    for o, n in mapping.items():
        if n == o or n.startswith(o + "/"):
            raise BrainError(f"cannot move vault/{old} into itself")
        if (brain.vault / n).exists():
            raise BrainError(f"vault/{n} already exists; nothing was moved")
    return mapping


def move(brain: Brain, src: str, dest: str, *, dry_run: bool = False) -> list[str]:
    mapping = plan_move(brain, src, dest)
    if len(mapping) == 1:
        (o, n), = mapping.items()
        head = f"vault/{o} -> vault/{n}"
    else:
        pages = sum(n.endswith(".md") for n in mapping.values())
        head = f"{len(mapping)} files ({pages} pages) -> vault/{_common(mapping)}/"
    if dry_run:
        return [head + " (dry run, nothing moved)"]
    return [head] + apply_moves(brain, mapping)


def apply_moves(brain: Brain, mapping: dict[str, str], *, moved: bool = False) -> list[str]:
    """Move files (old -> new vault paths) and make everything follow: links in every
    page, records in brain.lock, redirects, knowledge/relationships.json. `moved`: the
    files were already moved (renamed by hand); only what points at them follows."""
    if not mapping:
        return []
    renamed_nodes = _node_renames(brain, mapping, moved=moved)
    files_before = _files(brain)
    if moved:
        files_before = (files_before - set(mapping.values())) | set(mapping)
    records = _records_by_path(brain)
    before = {}  # page -> its bytes before links were rewritten
    if not moved:
        for o, n in mapping.items():
            dst = brain.vault / n
            dst.parent.mkdir(parents=True, exist_ok=True)
            (brain.vault / o).replace(dst)
        _prune_empty(brain, mapping)

    rewritten = []
    reverse = {n: o for o, n in mapping.items()}
    for page in sorted(_files(brain)):
        if not page.endswith(".md"):
            continue
        path = brain.vault / page
        raw = path.read_bytes()
        text = raw.decode("utf-8", errors="replace")
        new_text = _rewrite_page(text, reverse.get(page, page), page, mapping, files_before)
        if new_text != text:
            data = new_text.encode("utf-8")
            path.write_bytes(data)
            rewritten.append(page)
            before[page] = raw

    _move_records(brain, mapping, records, before)
    redirects = brain.lock.setdefault("redirects", {})
    for o, n in mapping.items():
        if o.endswith(".md"):
            for k, v in list(redirects.items()):
                if v == o:
                    redirects[k] = n
            redirects[o] = n
            redirects.pop(n, None)
    # What `brain update` remembers per page in a flat brain (its suggestions, the ones
    # people rejected, pages brain.yml already gave nodes) follows the page.
    for key in ("suggested", "rejected"):
        table = brain.lock.get(key)
        if isinstance(table, dict):
            for o, n in mapping.items():
                if o in table:
                    table[n] = table.pop(o)
    for key in ("ruled", "pages", "harvested"):
        table = brain.lock.get(key)
        if isinstance(table, dict):
            for o, n in mapping.items():
                if o in table:
                    table[n] = table.pop(o)
    brain.save_lock()
    rel_note = _move_relationships(brain, mapping)
    out = []
    others = [p for p in rewritten if p not in reverse]
    if others:
        out.append(f"  links rewritten in {len(others)} other pages")
    if rel_note:
        out.append(f"  {rel_note}")
    _rename_links(brain, mapping)
    if renamed_nodes:
        out += _rename_nodes(brain, renamed_nodes)
    return out


def _node_renames(brain: Brain, mapping: dict[str, str], *, moved: bool = False) -> dict[str, str]:
    """Node pages a move renames in a flat brain (old name -> new): a node is named by its
    page, so renaming the page renames the node, head nodes included."""
    from brain import flat, structure
    if not flat.is_flat(brain):
        return {}
    heads = {n["name"] for n in structure.head_nodes(brain)}
    out = {}
    for o, n in mapping.items():
        if not (o.endswith(".md") and n.endswith(".md")) or flat.stem(o) == flat.stem(n):
            continue
        front, _ = split_front_matter((brain.vault / (n if moved else o)).read_text(encoding="utf-8", errors="replace"))
        if front.get("node") is True or flat.stem(o) in heads:
            out[flat.stem(o)] = flat.stem(n)
    return out


def _rename_links(brain: Brain, mapping: dict[str, str]) -> None:
    """`link:` names pages by their file name: it follows a renamed page."""
    from brain import flat
    from brain.pages import set_front
    names = {flat.stem(o).lower(): flat.stem(n) for o, n in mapping.items()
             if o.endswith(".md") and flat.stem(o) != flat.stem(n)}
    if not names or not flat.is_flat(brain):
        return
    for page in sorted(f for f in _files(brain) if f.endswith(".md")):
        path = brain.vault / page
        text = path.read_text(encoding="utf-8", errors="replace")
        have = flat.as_list(split_front_matter(text)[0].get("link"))
        new = [names.get(flat.stem(n.removesuffix(".md") + ".md").lower(), n) for n in have]
        if new != have:
            path.write_text(set_front(text, link=new), encoding="utf-8", newline="\n")


def _rename_nodes(brain: Brain, renamed: dict[str, str]) -> list[str]:
    """After a node page is renamed: every page's `nodes`, `suggested_nodes`,
    the head node's name and the sources' `node` and `place` in brain.yml, and brain.lock's
    suggestions follow."""
    from brain import flat, structure
    from brain.pages import set_front
    heads = []
    for item in brain.config.get("head_nodes") or []:
        n = structure.parse_node(item)
        name = next((o for o in renamed if o.lower() == n["name"]), None)
        if name:
            n["name"] = renamed[name]
            heads.append(n)
        else:
            heads.append(item)
    if heads:
        brain.config["head_nodes"] = heads
    if isinstance(brain.lock.get("nodes"), list):
        brain.lock["nodes"] = [renamed.get(n, n) for n in brain.lock["nodes"]]

    def swap(names):
        return [renamed.get(n, n) for n in flat.as_list(names)]
    pages = 0
    for page in sorted(_files(brain)):
        if not page.endswith(".md"):
            continue
        path = brain.vault / page
        text = path.read_text(encoding="utf-8", errors="replace")
        front, _ = split_front_matter(text)
        keys = {k: swap(front[k]) for k in ("nodes", "suggested_nodes")
                if k in front and swap(front[k]) != flat.as_list(front[k])}
        if keys:
            path.write_text(set_front(text, **keys), encoding="utf-8", newline="\n")
            pages += 1
    for source in brain.config.get("sources") or []:
        if source.get("node") in renamed:
            source["node"] = renamed[source["node"]]
        for pattern, to in list((source.get("place") or {}).items()):
            new = ["/".join(renamed.get(p, p) for p in str(t).strip("/").split("/")) for t in flat.as_list(to)]
            source["place"][pattern] = new if isinstance(to, list) else "/".join(new)
    brain.save_config()
    for key in ("suggested", "rejected"):
        for page, names in (brain.lock.get(key) or {}).items():
            brain.lock[key][page] = swap(names)
    brain.save_lock()
    names = ", ".join(f"{o} -> {n}" for o, n in renamed.items())
    return [f"  node renamed ({names}): {pages} pages and brain.yml follow"]


def _common(mapping: dict[str, str]) -> str:
    return posixpath.commonpath(list(mapping.values())) or "."


def _prune_empty(brain: Brain, mapping: dict[str, str]) -> None:
    dirs = sorted({posixpath.dirname(o) for o in mapping}, key=len, reverse=True)
    for d in dirs:
        p = brain.vault / d
        while d and p.is_dir() and not any(p.iterdir()):
            p.rmdir()
            d = posixpath.dirname(d)
            p = brain.vault / d


def _records_by_path(brain: Brain) -> dict[str, tuple[str, dict]]:
    out = {}
    for sid, state in (brain.lock.get("sources") or {}).items():
        for rel, record in (state.get("files") or {}).items():
            out[rel] = (sid, record)
    return out


def _move_records(brain: Brain, mapping, records, before) -> None:
    """Re-key moved files in brain.lock. A tracked page that was not edited in the brain
    and only had its links rewritten stays "not edited", so it keeps being refreshed."""
    for o, n in mapping.items():
        if o in records:
            sid, record = records[o]
            files = brain.lock["sources"][sid]["files"]
            files.pop(o, None)
            files[n] = record
            records[n] = records.pop(o)
    for page, raw in before.items():
        if page in records:
            _sid, record = records[page]
            if unedited(raw, record.get("sha", "")):
                # Remember the source's version, so the next update doesn't take the
                # rewritten links for a change in the source.
                record.setdefault("src", record["sha"])
                record["sha"] = content_sha((brain.vault / page).read_bytes())


def _move_relationships(brain: Brain, mapping: dict[str, str]) -> str:
    """Keep knowledge/relationships.json (typed connections between pages) pointing at
    the moved pages, if the brain has one."""
    path = brain.root / RELATIONSHIPS
    if not path.is_file():
        return ""
    try:
        rel = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return f"{RELATIONSHIPS} could not be read; not changed"
    changed = 0
    for entry in rel if isinstance(rel, list) else []:
        for key in ("source", "target"):
            if isinstance(entry, dict) and entry.get(key) in mapping:
                entry[key] = mapping[entry[key]]
                changed += 1
    if changed:
        path.write_text(json.dumps(rel, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        return f"{changed} connections in {RELATIONSHIPS} updated"
    return ""


# ------------------------------------------------------------------ during brain update


def adopt_moved(brain: Brain, sid: str, files: dict[str, dict]) -> list[str]:
    """Imported pages moved by hand: a record whose page is gone is re-keyed to the page
    whose front matter says it came from the same place. Returns 'old -> new' lines."""
    missing = {rec.get("from"): rel for rel, rec in files.items()
               if rel.endswith(".md") and not (brain.vault / rel).exists()}
    if not missing:
        return []
    found = []
    tracked = set(files)
    for page in brain.vault.rglob("*.md"):
        rel = page.relative_to(brain.vault).as_posix()
        if rel in tracked or any(part.startswith(".") for part in page.relative_to(brain.vault).parts):
            continue
        front, _ = split_front_matter(page.read_text(encoding="utf-8", errors="replace"))
        if front.get("source") == sid and front.get("source_path") in missing:
            old = missing.pop(front["source_path"])
            files[rel] = files.pop(old)
            found.append(f"{old} -> {rel}")
            if not missing:
                break
    return found


def _base(planned: str, origin: str, folder: str) -> str:
    """Where the source folder holding `origin` is imported to, e.g. team-wiki/Guides for
    Guides/Install.md. The page's own name below it is planned[len(base)+1:]."""
    odir = posixpath.dirname(origin) if "/" in origin else ""
    return f"{folder}/{odir}" if odir else folder


def _matches(pattern: str, origin: str) -> bool:
    import fnmatch
    p = pattern.strip().lower().replace(" ", "-")
    path = origin.lower().replace(" ", "-")
    name = path[:-3] if path.endswith(".md") else path
    if p.endswith("/"):
        return path.startswith(p)
    return fnmatch.fnmatchcase(name, p) or fnmatch.fnmatchcase(path, p)


def _source_folder_name(source: dict) -> str:
    """The folder a source's pages go in, inside its head node: its own folder's name."""
    return posixpath.basename(str(source["folder"]).rstrip("/")) or source["id"]


def config_moves(brain: Brain) -> dict[str, str]:
    """Imported pages and files not yet in a head node that brain.yml says where to put:
    a `place` rule matching where they came from, else the source's `node`. old -> new."""
    mapping: dict[str, str] = {}
    taken = _files(brain)
    for source in brain.sources():
        rules, node = source.get("place") or {}, source.get("node")
        if not rules and not node:
            continue
        folder = str(source["folder"]).rstrip("/")
        state = (brain.lock.get("sources") or {}).get(source["id"]) or {}
        for rel, rec in sorted((state.get("files") or {}).items()):
            origin = rec.get("from", "")
            if rel.startswith("nodes/") or not (brain.vault / rel).exists() or origin.startswith("("):
                continue
            dest = None
            base = _base(rel, origin, folder)
            name = rel[len(base) + 1:] if rel.startswith(base + "/") else posixpath.basename(rel)
            for pattern, to in rules.items():
                if _matches(str(pattern), origin):
                    dest = f"{str(to).strip('/')}/{name}"
                    break
            if dest is None and node:
                inside = rel[len(folder) + 1:] if rel.startswith(folder + "/") else posixpath.basename(rel)
                dest = f"nodes/{node}/{_source_folder_name(source)}/{inside}"
            if dest and dest != rel and dest not in taken and dest not in mapping.values():
                mapping[rel] = dest
    return mapping


def placement(brain: Brain, source: dict, planned: str, origin: str, plan_origin: dict[str, str],
              files: dict[str, dict]) -> tuple[str, str]:
    """Where a page or file that is new in the source goes, and why ('rule', 'next to the
    pages beside it', 'usual place', 'inbox')."""
    folder = source["folder"]
    base = _base(planned, origin, folder)
    name = planned[len(base) + 1:] if planned.startswith(base + "/") else posixpath.basename(planned)

    for pattern, to in (source.get("place") or {}).items():
        if _matches(str(pattern), origin):
            return f"{str(to).strip('/')}/{name}", "rule"

    planned_by_origin = {o: p for p, o in plan_origin.items()}
    odir = posixpath.dirname(origin)
    bases = set()
    for rel, record in files.items():
        frm = record.get("from", "")
        if posixpath.dirname(frm) != odir or not (brain.vault / rel).exists():
            continue
        sib_planned = planned_by_origin.get(frm)
        if not sib_planned or not sib_planned.startswith(base + "/"):
            continue
        sib_name = sib_planned[len(base) + 1:]
        if rel == sib_planned:
            bases.add(base)
        elif rel.endswith("/" + sib_name):
            bases.add(rel[:-len(sib_name) - 1])
        else:
            bases.add(None)  # renamed: no clear place
    if len(bases) == 1 and None not in bases:
        where = bases.pop()
        return f"{where}/{name}", ("usual place" if where == base else "next to the pages beside it")

    # Pages only: images and uploads usually stay where they were imported.
    node = source.get("node")
    if node:
        inside = planned[len(folder) + 1:] if planned.startswith(folder + "/") else posixpath.basename(planned)
        return f"nodes/{node}/{_source_folder_name(source)}/{inside}", "the source's head node"

    in_use = any(rel.startswith(folder + "/") and rel.endswith(".md") and (brain.vault / rel).exists()
                 for rel in files)
    if in_use or not planned.endswith(".md"):
        return planned, "usual place"
    return f"{INBOX}/{planned}", "inbox"
