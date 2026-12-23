"""A flat brain: every page in one folder; structure comes from nodes and connections.

    vault/
      index.md          home page (the graph)
      brain/            every page, flat: what people write, what sources bring in, and
                        the node pages
        index.md        the Brain page: the head nodes
        <head node>.md  one page per head node in brain.yml
      raw/              every file that is not a page, flat: attachments pages use (images,
                        scripts, plots) and material to harvest (PDF, spreadsheets, slides)
      contents/         the contents page (`paths.contents` in brain.yml)
      database/         the Database page and AiiDA results (`paths.database`)
      private/          private notes: on this computer only, never committed or published

Nothing has to be filed. A page belongs to nodes through its front matter, never through
where it is stored, and can belong to several:

    nodes: [Alpha, methods]      # set by people or an AI assistant
    suggested_nodes: [theory]    # added by `brain update`: move it to `nodes` to confirm,
                                 # delete it to reject (it is not suggested again)

A node is a page. The head nodes are the ones in brain.yml (`vault/brain/<name>.md`); any
other page with `node: true` is a node below them, sitting under one or more nodes with
`nodes: [materials]`. People define the head nodes; nodes below them can be written by
hand, but mostly form as the brain grows: `brain update` lists groups of connected pages
that could become a node. A page in no node is normal: it appears in the brain with no
edges until it connects to something.

A page with `private: true` is moved to vault/private/, which git ignores: it shows in
this computer's brain (`brain site --serve`), linked to the rest, and nowhere else.
`brain share <note>` makes it a normal page, published by the next `brain sync`.

`brain flatten` converts a brain organised by folders (vault/nodes/<name>/...): folders
become nodes, the pages in them their members, and every link follows.
"""

from __future__ import annotations

import hashlib
import json
import posixpath
import re
from collections import Counter, defaultdict

from brain import relevance
from brain.links import find_targets, is_external, split_anchor
from brain.pages import GENERATED_RE, join_headers, read_page, set_block, set_front, split_front_matter
from brain.project import Brain, BrainError

BRAIN, FILES, PRIVATE = "brain", "raw", "private"
# Documents in raw/ that no page uses wait to be harvested: summarised in a note page.
DOCUMENTS = {".pdf", ".xlsx", ".xls", ".csv", ".tsv", ".pptx", ".ppt", ".docx", ".doc", ".odt", ".ods", ".odp"}
BRAIN_PAGE = f"{BRAIN}/index.md"
ATTACH_DIRS = {"files", "raw", "sources", "images", "image", "img", "uploads", "assets", "attachments", "figures"}
SUGGEST_MIN = 0.18    # a page is suggested for a node only above this similarity
CLUSTER_MIN = 0.25    # two pages are strongly connected above this similarity (or by a link)
CLUSTER_SIZE = 4      # smallest group of pages proposed as a possible node
RELATIONSHIPS = "knowledge/relationships.json"


def is_flat(brain: Brain) -> bool:
    return brain.config.get("layout") == "flat"


def as_list(value) -> list[str]:
    if value in (None, "", []):
        return []
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value if str(v).strip()]
    return [str(value)]


def stem(rel: str) -> str:
    return posixpath.basename(rel)[:-3] if rel.endswith(".md") else posixpath.basename(rel)


def node_path(name: str) -> str:
    return f"{BRAIN}/{name}.md"


# ------------------------------------------------------------------ names


def _safe_name(title: str) -> str:
    """A title as a file name: characters Windows, links or the site cannot take left out."""
    name = re.sub(r'[\\/:*?"<>|#^\[\]]', "", str(title))
    return re.sub(r"\s+", " ", name).strip(" .")


class Names:
    """Unique paths in the flat folders. Names are compared without case, because the
    brain is used on Windows and macOS too."""

    def __init__(self, taken=()):
        self.taken = {t.lower() for t in taken}

    def reserve(self, path: str) -> None:
        self.taken.add(path.lower())

    def free(self, path: str) -> bool:
        return path.lower() not in self.taken

    def claim(self, folder: str, name: str, ext: str, hints: list[str]) -> str:
        name = name.strip() or "page"
        cands = [name] + [f"{name}-{h}" for h in hints if h and h.lower() != name.lower()]
        for cand in cands:
            path = f"{folder}/{cand}{ext}"
            if self.free(path):
                self.reserve(path)
                return path
        i = 2
        while not self.free(f"{folder}/{name}-{i}{ext}"):
            i += 1
        path = f"{folder}/{name}-{i}{ext}"
        self.reserve(path)
        return path

    def page(self, rel: str, title: str | None = None, node: str | None = None) -> str:
        """vault/brain/<name>.md for a page now at `rel` (or planned there by an import), the
        first name that is free: its own file name (a folder page, index.md, its folder's
        name); else its title (Results-of-the-second-batch.md); else "<node> - <title>.md"
        (DFT - Convergence testing.md), the node being the one it goes in (else its folder)."""
        parts = rel.split("/")
        name = parts[-1][:-3] if parts[-1].lower().endswith(".md") else parts[-1]
        folders = [p for p in parts[:-1] if p not in ("nodes", BRAIN)]
        if name.lower() == "index":
            name = folders.pop() if folders else "home"
        label = _safe_name(title or "") or name
        cands = [name, label.replace(" ", "-")]
        prefix = node or (folders[-1] if folders else "")
        if prefix:
            cands.append(f"{prefix} - {label}")
        for cand in cands:
            path = f"{BRAIN}/{cand}.md"
            if self.free(path):
                self.reserve(path)
                return path
        return self.claim(BRAIN, cands[-1], ".md", [])

    def file(self, rel: str) -> str:
        """vault/raw/<name> for a file that is not a page; on a clash the folder above it is added
        in front (image.png -> Alpha-image.png)."""
        parts = rel.split("/")
        base, ext = posixpath.splitext(parts[-1])
        folders = [p for p in reversed(parts[:-1]) if p.lower() not in ATTACH_DIRS and p != "nodes"]
        for hint in [""] + folders:
            path = f"{FILES}/{hint + '-' if hint else ''}{base}{ext}"
            if self.free(path):
                self.reserve(path)
                return path
        return self.claim(FILES, base, ext, [])


# ------------------------------------------------------------------ reading the brain


def _read(brain: Brain, rel: str) -> str:
    return read_page(brain.vault / rel)


def _pages(brain: Brain, *, private: bool = True) -> dict[str, str]:
    out = {}
    for folder in (BRAIN, PRIVATE) if private else (BRAIN,):
        base = brain.vault / folder
        if base.is_dir():
            for p in sorted(base.rglob("*.md")):
                rel = p.relative_to(brain.vault).as_posix()
                if not any(part.startswith(".") for part in rel.split("/")):
                    out[rel] = read_page(p)
    return out


def _title(rel: str, text: str) -> str:
    front, _ = split_front_matter(text)
    return str(front.get("title") or stem(rel).replace("-", " "))


def nodes_of(brain: Brain, fronts: dict[str, dict], titles: dict[str, str]) -> dict[str, dict]:
    """name -> {path, title, description, part_of, head} for every node: the head nodes in
    brain.yml, then pages with `node: true` (named by their file name)."""
    from brain import structure
    out = {}
    for n in structure.head_nodes(brain):    # they sit at the top: their `nodes` are links (`links_of`)
        path = node_path(n["name"])
        out[n["name"]] = {"path": path, "title": titles.get(path) or n["title"],
                          "description": n["description"], "part_of": [], "head": True}
    for path, front in fronts.items():
        if front.get("node") is True and path.startswith(BRAIN + "/") and stem(path) not in out:
            out[stem(path)] = {"path": path, "title": titles[path],
                               "description": str(front.get("description") or ""),
                               "part_of": [p for p in as_list(front.get("part_of") or front.get("nodes")) if p != stem(path)],
                               "head": False}
    # Two nodes that name each other are of the same rank: linked, not put under each other. A
    # node that names a node and one below it sits under the nearest, as a page does (`deepest`).
    named = {n: [p for p in i["part_of"] if p in out] for n, i in out.items()}
    for n, info in out.items():
        info["beside"] = [p for p in named[n] if not out[p]["head"] and n in named[p]]
        info["part_of"] = [p for p in info["part_of"] if p not in info["beside"]]
    nearest = {n: deepest(info["part_of"], out) for n, info in out.items()}
    for n, info in out.items():
        info["part_of"] = nearest[n]
    return out


def links_of(fronts: dict[str, dict], nodes: dict[str, dict]) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """(page -> the pages it is linked to, name -> the pages using it that no page has): what
    `link:` names, a page or node by its file name, and what `nodes` names on a node of the
    same rank: another head node, or one that names it back (`nodes_of`). A shared page never names a private note."""
    named: dict[str, list[str]] = defaultdict(list)
    for p in sorted(fronts):
        named[stem(p).lower()].append(p)
    by_path = {i["path"]: i for i in nodes.values()}
    out, unknown = {}, defaultdict(list)
    for page, front in fronts.items():
        names = as_list(front.get("link"))
        if by_path.get(page, {}).get("head"):
            names = names + [n for n in as_list(front.get("nodes")) if n in nodes]
        elif page in by_path:
            names = names + by_path[page]["beside"]
        for name in names:
            if is_external(name):
                continue
            found = named.get(stem(name.strip().removesuffix(".md") + ".md").lower(), [])
            path = next((p for p in found if p in by_path), found[0] if found else None)
            if path is None:
                unknown[name].append(page)
            elif path != page and path not in out.get(page, []) \
                    and (page.startswith(PRIVATE + "/") or not path.startswith(PRIVATE + "/")):
                out.setdefault(page, []).append(path)
    return out, unknown


def one_line(brain: Brain) -> list[str]:
    """`part_of`, which older brains used for the nodes a node sits under, becomes `nodes`,
    as on any page. A `nodes` it had next to it was not followed, only drawn as a line: `link`."""
    texts = _pages(brain)
    fronts = {p: split_front_matter(t)[0] for p, t in texts.items()}
    nodes = nodes_of(brain, fronts, {p: "" for p in texts})
    paths = {i["path"]: i for i in nodes.values()}
    changed = 0
    for p, front in fronts.items():
        if "part_of" not in front:
            continue
        above, beside = as_list(front["part_of"]), as_list(front.get("nodes"))
        keys = {"part_of": None, "nodes": list(dict.fromkeys(above + beside))}
        if p in paths and above:
            keys["nodes"] = above
            keys["link"] = list(dict.fromkeys(as_list(front.get("link")) + [n for n in beside if n not in above]))
        (brain.vault / p).write_text(set_front(texts[p], **keys), encoding="utf-8", newline="\n")
        changed += 1
    out = [f"{changed} nodes: `part_of` is now written `nodes`, as on any page"] if changed else []
    if not brain.lock.get("nodes_nest"):      # once: what `nodes` on a node's page newly does
        brain.lock["nodes_nest"] = True
        moved = [f"{n} (under {', '.join(i['part_of'])})" for n, i in sorted(nodes.items())
                 if i["part_of"] and "part_of" not in fronts[i["path"]]]
        if moved:
            out.append("nodes that sit under the nodes in their `nodes`: " + ", ".join(moved))
    return out


def link(brain: Brain, name: str, targets: list[str], *, remove: bool = False) -> list[str]:
    """`brain link`: draw a line between a page and others (`link:` in its front matter), or
    take it away. The line is the same from both sides, so it is written on one."""
    (page, *more), others = find_pages(brain, [name]), find_pages(brain, targets)
    if more:
        raise BrainError(f"`{name}` is several pages: link one at a time")
    out = []
    for other in others:
        if other == page:
            raise BrainError(f"`{name}` cannot be linked to itself")
        fronts = {p: split_front_matter(_read(brain, p))[0] for p in (page, other)}
        have = {p: [n for n in as_list(fronts[p].get("link")) if stem(n.removesuffix(".md") + ".md").lower() == stem(o).lower()]
                for p, o in ((page, other), (other, page))}
        if remove:
            for p in (page, other):
                if have[p]:
                    keep = [n for n in as_list(fronts[p].get("link")) if n not in have[p]]
                    (brain.vault / p).write_text(set_front(_read(brain, p), link=keep), encoding="utf-8", newline="\n")
            out.append(f"{stem(page)} and {stem(other)}: " + ("no longer linked" if any(have.values()) else
                       "no `link:` between them (a link in the text, or `nodes:`, is changed in the page)"))
        elif any(have.values()):
            out.append(f"{stem(page)} and {stem(other)}: already linked")
        else:
            new = as_list(fronts[page].get("link")) + [stem(other)]
            (brain.vault / page).write_text(set_front(_read(brain, page), link=new), encoding="utf-8", newline="\n")
            out.append(f"{stem(page)} and {stem(other)}: linked")
    return out


def heads_of(name: str, nodes: dict[str, dict]) -> list[str]:
    """The head nodes a node sits under (itself, for a head node)."""
    seen, todo, out = set(), [name], []
    while todo:
        n = todo.pop(0)
        if n in seen or n not in nodes:
            continue
        seen.add(n)
        if nodes[n]["head"]:
            out.append(n)
        todo += nodes[n]["part_of"]
    return out


def _lower_ancestry(name: str, nodes: dict[str, dict]) -> set[str]:
    """A node and the nodes it sits under, head nodes left out."""
    seen, todo = set(), [name]
    while todo:
        n = todo.pop()
        if n in seen or n not in nodes or nodes[n]["head"]:
            continue
        seen.add(n)
        todo += nodes[n]["part_of"]
    return seen


def _above(name: str, nodes: dict[str, dict]) -> set[str]:
    """Every node a node sits under, up to its head nodes."""
    seen, todo = set(), list(nodes[name]["part_of"]) if name in nodes else []
    while todo:
        n = todo.pop()
        if n in nodes and n not in seen:
            seen.add(n)
            todo += nodes[n]["part_of"]
    return seen


def deepest(names: list[str], nodes: dict[str, dict]) -> list[str]:
    """The nodes a page is shown in. One it names that holds another it names is left out: with
    `nodes: [Iron, Iron-tests]`, Iron-tests under Iron, the page is in Iron through Iron-tests."""
    above = {n: _above(n, nodes) for n in names}
    return [n for n in names if not any(n in above[m] and m not in above[n] for m in names)]


def _is_navigation(front: dict) -> bool:
    return front.get("knowledge_role") == "navigation"


# ------------------------------------------------------------------ flatten


def flatten(brain: Brain, *, dry_run: bool = False) -> list[str]:
    """Convert a brain organised by folders into a flat one (see the module docstring)."""
    from brain import moves, structure
    if is_flat(brain):
        raise BrainError("this brain is already flat")
    heads = structure.head_nodes(brain)
    if not heads:
        raise BrainError("give the brain its head nodes first: `brain build --configure "
                         "--head-node \"name: what belongs there\"`")
    head_names = {n["name"] for n in heads}
    # vault/raw/ (files to harvest) stays as it is; attachments join it
    keep_tops = {structure.contents_dir(brain), structure.database_dir(brain), PRIVATE, FILES}
    files = sorted(moves._files(brain))
    # vault/sources/ (where brains kept files to harvest before vault/raw/) joins vault/raw/
    movable = [f for f in files if f != "index.md" and f.split("/", 1)[0] not in keep_tops
               and f != f"{structure.OLD_SOURCES}/.gitkeep"]
    if any(f.split("/", 1)[0] == BRAIN for f in movable):
        raise BrainError(f"vault/{BRAIN}/ already exists: move it aside first")

    names = Names(files)
    names.reserve(BRAIN_PAGE)
    for n in heads:
        names.reserve(node_path(n["name"]))

    # Folders that hold pages become nodes: nodes/<head> is the head node, folders below it
    # nodes below it. Pages outside vault/nodes/ (inbox/, a source's own folder) were not
    # placed yet: they become loose pages, in no node.
    md_dirs = set()
    for f in movable:
        if f.endswith(".md"):
            d = posixpath.dirname(f)
            while d:
                md_dirs.add(d)
                d = posixpath.dirname(d)
    folder_node: dict[str, str] = {}      # folder -> node name
    node_front: dict[str, dict] = {}      # node page path -> keys
    created: dict[str, str] = {}          # node page path -> title, for nodes without a page
    mapping: dict[str, str] = {}
    for d in sorted(md_dirs, key=lambda d: (d.count("/"), d.lower())):
        parts = d.split("/")
        if parts[0] != structure.NODES or len(parts) == 1 or any(p.lower() in ATTACH_DIRS for p in parts):
            continue
        if len(parts) == 2:
            if parts[1] in head_names:
                folder_node[d] = parts[1]
                path = node_path(parts[1])
                node_front[path] = {"node": True}
                if f"{d}/index.md" in files:
                    mapping[f"{d}/index.md"] = path
                else:
                    created[path] = next(n["title"] for n in heads if n["name"] == parts[1])
                continue
        parent = folder_node.get(posixpath.dirname(d))
        path = names.page(f"{d}/index.md", title=_file_title(brain, f"{d}/index.md"), node=parent)
        name = stem(path)
        folder_node[d] = name
        node_front[path] = {"node": True, "nodes": [parent] if parent else None}
        if f"{d}/index.md" in files:
            mapping[f"{d}/index.md"] = path
        else:
            created[path] = parts[-1].replace("-", " ").replace("_", " ")
    if "nodes/index.md" in files:
        mapping["nodes/index.md"] = BRAIN_PAGE

    member: dict[str, list[str]] = {}
    for f in movable:
        if f in mapping:
            continue
        if not f.endswith(".md"):
            mapping[f] = names.file(f)
            continue
        d = posixpath.dirname(f)
        while d and d not in folder_node:
            d = posixpath.dirname(d)
        dest = names.page(f, title=_file_title(brain, f), node=folder_node.get(d))
        mapping[f] = dest
        if d:
            member[dest] = [folder_node[d]]

    pages = sum(n.endswith(".md") for n in mapping.values())
    summary = [f"{pages} pages and {len(mapping) - pages} files {'would move' if dry_run else 'moved'} "
               f"into vault/{BRAIN}/ and vault/{FILES}/; {len(node_front)} nodes "
               f"({len(heads)} head nodes, {len(node_front) - len(heads)} below them)"]
    if dry_run:
        renamed = [f"  {o} -> {n}" for o, n in mapping.items()
                   if n.endswith(".md") and n != BRAIN_PAGE and stem(n) != (stem(o) if stem(o) != "index" else
                                                         posixpath.basename(posixpath.dirname(o)))]
        if renamed:
            summary.append(f"{len(renamed)} pages are named after their title, because another page has "
                           f"their name (\"<node> - <title>\" when the title is taken too):")
            summary += renamed[:40] + ([f"  ... {len(renamed) - 40} more"] if len(renamed) > 40 else [])
        return summary + ["(dry run, nothing changed)"]

    out = summary + moves.apply_moves(brain, mapping)
    for path, title in created.items():
        (brain.vault / path).parent.mkdir(parents=True, exist_ok=True)
        (brain.vault / path).write_text(f"---\ntitle: {json.dumps(title)}\n---\n", encoding="utf-8", newline="\n")
    for path, keys in {**{p: {"nodes": m} for p, m in member.items()}, **node_front}.items():
        text = _read(brain, path)
        new = set_front(text, **keys)
        if new != text:
            (brain.vault / path).write_text(new, encoding="utf-8", newline="\n")
    # notes on harvested files point at where the file is now (sources/x -> raw/x)
    for path in (p for p in mapping.values() if p.endswith(".md")):
        text = _read(brain, path)
        front, _ = split_front_matter(text)
        keys = {k: mapping[str(front[k]).lstrip("/")] for k in ("harvested_from", "source_file")
                if front.get(k) and str(front[k]).lstrip("/") in mapping}
        if keys:
            (brain.vault / path).write_text(set_front(text, **keys), encoding="utf-8", newline="\n")
    keep = brain.vault / structure.OLD_SOURCES / ".gitkeep"
    if keep.is_file():
        keep.unlink()
        _remove_empty(brain.vault / structure.OLD_SOURCES)

    # brain.yml: flat, and `place` rules that named a folder now name its node. Other rules
    # are kept as written ("projects/Alpha": Alpha, under projects; created by brain update).
    for source in brain.config.get("sources") or []:
        rules = source.get("place") or {}
        for pattern, to in list(rules.items()):
            target = str(to).strip("/")
            if target in folder_node:
                rules[pattern] = folder_node[target]
        # `node: software` put a source's pages in nodes/software/<its folder>/: that folder's node
        if source.get("node"):
            inner = f"{structure.NODES}/{source['node']}/{posixpath.basename(str(source.get('folder', '')).rstrip('/'))}"
            if inner in folder_node:
                source["node"] = folder_node[inner]
    brain.config["layout"] = "flat"
    structure._order_config(brain)
    brain.save_config()
    _ignore(brain, f"vault/{PRIVATE}/", "Private notes: on this computer only (`brain share` publishes one)")
    agents = brain.root / "AGENTS.md"
    if agents.is_file() and agents.read_text(encoding="utf-8") == structure.AGENTS:
        agents.write_text(AGENTS, encoding="utf-8", newline="\n")
        out.append("AGENTS.md rewritten for the flat brain")
    elif agents.is_file():
        out.append("AGENTS.md is the brain's own: update it for the flat brain (see build-a-brain's README)")
    leftover = [d for d in sorted({f.split("/", 1)[0] for f in movable}) if (brain.vault / d).exists()]
    for d in leftover:
        _remove_empty(brain.vault / d)
    out.append("brain.yml: layout: flat")
    return out


def _remove_empty(path) -> None:
    if not path.is_dir():
        return
    for child in path.iterdir():
        _remove_empty(child)
    if not any(path.iterdir()):
        path.rmdir()


def old_sources_into_raw(brain: Brain) -> list[str]:
    """Files dropped into vault/sources/ (where brains kept them before vault/raw/) join raw/,
    in any brain; links follow."""
    from brain import moves, structure
    old = brain.vault / structure.OLD_SOURCES
    if not old.is_dir():
        return []
    names = Names(moves._files(brain))
    mapping = {f.relative_to(brain.vault).as_posix(): None for f in sorted(old.rglob("*"))
               if f.is_file() and f.name != ".gitkeep"}
    mapping = {f: names.file(f) for f in mapping}
    out = []
    if mapping:
        moves.apply_moves(brain, mapping)
        out.append(f"{len(mapping)} files moved from vault/{structure.OLD_SOURCES}/ to vault/{FILES}/")
    (old / ".gitkeep").unlink(missing_ok=True)
    _remove_empty(old)
    return out


def _ignore(brain: Brain, rel: str, why: str) -> None:
    path = brain.root / ".gitignore"
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    if rel not in text.split():
        path.write_text(text.rstrip("\n") + f"\n# {why}\n{rel}\n", encoding="utf-8", newline="\n")


# ------------------------------------------------------------------ importing


def rule_nodes(source: dict, origin: str) -> list[str]:
    """The nodes a source's `place` rules give a page from `origin`: rule values are node
    names (a path, as in folder brains, counts by its last part)."""
    from brain.moves import _matches
    for pattern, to in (source.get("place") or {}).items():
        if _matches(str(pattern), origin):
            return [str(t).strip("/").split("/")[-1] for t in as_list(to)]
    return []


def place_new(brain: Brain, source: dict, planned: str, origin: str, files: dict[str, dict],
              names: Names, data: bytes | None = None) -> tuple[str, str, list[str]]:
    """Where a page or file new in a source goes in a flat brain, why, and its nodes: a
    `place` rule, else the nodes of the pages beside it in the source, else the source's
    `node`, else none (a loose page, which is fine). `data`: the page, for its title."""
    if not planned.endswith(".md"):
        return names.file(planned), "file", []
    nodes, why = _new_nodes(brain, source, origin, files)
    title = str(split_front_matter(data.decode("utf-8", errors="replace"))[0].get("title") or "") if data else None
    return names.page(planned, title=title, node=nodes[0] if nodes else None), why, nodes


def _new_nodes(brain: Brain, source: dict, origin: str, files: dict[str, dict]) -> tuple[list[str], str]:
    nodes = rule_nodes(source, origin)
    if nodes:
        return nodes, "rule"
    odir = posixpath.dirname(origin)
    sibling = set()
    for rel, record in files.items():
        frm = record.get("from", "")
        if rel.endswith(".md") and posixpath.dirname(frm) == odir and (brain.vault / rel).exists():
            front, _ = split_front_matter(_read(brain, rel))
            sibling.add(tuple(as_list(front.get("nodes"))))
    if len(sibling) == 1 and next(iter(sibling)):
        return list(next(iter(sibling))), "next to the pages beside it"
    if source.get("node"):
        return [str(source["node"])], "the source's node"
    return [], "loose"


def _file_title(brain: Brain, rel: str) -> str | None:
    path = brain.vault / rel
    if not path.is_file():
        return None
    front, _ = split_front_matter(path.read_text(encoding="utf-8", errors="replace"))
    return str(front["title"]) if front.get("title") else None


def remember_placed(brain: Brain, placed: dict[str, list[str]]) -> None:
    """Nodes brain gave new pages (rules, the pages beside them): brain.yml rules may change
    them later, unless a person changes them first (see apply_rules)."""
    ruled = brain.lock.get("ruled") if isinstance(brain.lock.get("ruled"), dict) else {}
    ruled.update({p: n for p, n in placed.items() if n})
    brain.lock["ruled"] = ruled


def with_nodes(data: bytes, nodes: list[str]) -> bytes:
    if not nodes:
        return data
    return set_front(data.decode("utf-8", errors="replace"), nodes=list(nodes)).encode("utf-8")


# ------------------------------------------------------------------ brain move


def find_pages(brain: Brain, names: list[str]) -> list[str]:
    """Pages in vault/brain/ (or vault/private/) by name, file name, path or a `*` pattern
    (e.g. "Convergence-*"). Case does not matter."""
    import fnmatch
    pages = sorted(p.relative_to(brain.vault).as_posix() for folder in (BRAIN, PRIVATE)
                   if (brain.vault / folder).is_dir() for p in (brain.vault / folder).rglob("*.md"))
    out = []
    for name in names:
        n = name.replace("\\", "/").strip("/").removeprefix("vault/")
        n = n[:-3] if n.lower().endswith(".md") else n
        hits = [p for p in pages if fnmatch.fnmatchcase(p[:-3].lower(), n.lower())
                or fnmatch.fnmatchcase(stem(p).lower(), n.lower())]
        if not hits:
            raise BrainError(f"no page `{name}` in vault/{BRAIN}/")
        out += [h for h in hits if h not in out]
    return out


def move(brain: Brain, pages: list[str], targets: list[str], *, also: bool = False, none: bool = False,
         dry_run: bool = False) -> list[str]:
    """Put pages in nodes (their `nodes:`), replacing the ones they are in, or adding to
    them with `also`; `none` takes them out of every node. For a node's page: the nodes it
    sits under (also `nodes:`). Nothing moves on disk: a flat brain has no folders."""
    if not targets and not none:
        raise BrainError("say which node: `brain move <page>... --to <node>`, or --none")
    rels = find_pages(brain, pages)
    texts = _pages(brain)
    fronts = {p: split_front_matter(t)[0] for p, t in texts.items()}
    titles = {p: _title(p, t) for p, t in texts.items()}
    nodes = nodes_of(brain, fronts, titles)
    by_lower = {n.lower(): n for n in nodes}
    names = []
    for t in targets:
        t = stem(t) if t.endswith(".md") else t.split("/")[-1]
        if t.lower() not in by_lower:
            raise BrainError(f"no node `{t}`: a head node in brain.yml, or a page with `node: true` "
                             f"(known: {', '.join(sorted(nodes))})")
        names.append(by_lower[t.lower()])
    out, writes = [], {}
    for rel in rels:
        me = stem(rel) if nodes.get(stem(rel), {}).get("path") == rel else None   # a node's own page
        if me:
            if nodes[me]["head"]:
                raise BrainError(f"`{me}` is a head node: head nodes sit at the top of the brain "
                                 f"(`brain link {me} <node>` connects two)")
            for n in names:
                if n == me or me in _lower_ancestry(n, nodes):
                    raise BrainError(f"`{n}` is `{me}` or sits under it: a node cannot sit under itself")
        current = as_list(fronts[rel].get("part_of") or fronts[rel].get("nodes"))
        new = [] if none else (current + [n for n in names if n not in current] if also else names)
        keys = {"nodes": new or None, "part_of": None}
        if not me:
            keys["suggested_nodes"] = [n for n in as_list(fronts[rel].get("suggested_nodes"))
                                       if n not in new] or None
        writes[rel] = set_front(texts[rel], **keys)
        out.append(f"{titles[rel]} ({rel}): {'in no node' if not new else ('under ' if me else 'in ') + ', '.join(new)}"
                   + (f" (was {', '.join(current)})" if current and current != new else ""))
    if dry_run:
        return out + ["(dry run, nothing changed)"]
    for rel, text in writes.items():
        (brain.vault / rel).write_text(text, encoding="utf-8", newline="\n")
    return out


# ------------------------------------------------------------------ pages renamed by hand


def _fingerprint(text: str) -> str:
    """A page's own text: generated sections, front matter and spacing left out, so a
    page renamed by hand is still recognised."""
    import hashlib
    _front, body = split_front_matter(GENERATED_RE.sub("\n", text))
    return hashlib.sha256(re.sub(r"\s+", " ", body).strip().encode("utf-8")).hexdigest()[:16]


def follow_renames(brain: Brain, unsure: set[str] | None = None) -> list[str]:
    """Pages renamed by hand (in Obsidian or the file explorer): a page that is gone, whose
    text is now under another name, was renamed. Links to it, its record in brain.lock,
    reviewed connections and, for a node, every page's nodes and brain.yml follow, as with
    any move. brain.lock keeps each page's fingerprint from the last update. Pages with the
    same text (empty nodes) renamed together are told apart by a title that is still the old
    name; `unsure` gets the old paths of those that cannot be."""
    from brain import moves
    texts = _pages(brain)
    now = {p: _fingerprint(t) for p, t in texts.items()}
    before = brain.lock.get("pages") or {}
    gone = {p: f for p, f in before.items() if p not in now}
    new = {p: f for p, f in now.items() if p not in before}
    by_print: dict[str, list[str]] = defaultdict(list)
    for p, f in new.items():
        by_print[f].append(p)
    mapping = {}
    for old, f in gone.items():
        cands = [p for p in by_print.get(f, []) if p not in mapping.values()]
        if len(cands) == 1 and len([o for o, g in gone.items() if g == f]) == 1:
            mapping[old] = cands[0]
    for old, f in gone.items():
        if old in mapping:
            continue
        cands = [p for p in by_print.get(f, []) if p not in mapping.values()]
        named = [p for p in cands if _title(p, texts[p]).lower() == stem(old).lower()]
        if len(named) == 1:
            mapping[old] = named[0]
    if unsure is not None:
        left = {f for f, ps in by_print.items() if any(p not in mapping.values() for p in ps)}
        unsure |= {old for old, f in gone.items() if old not in mapping and f in left}
    out = []
    if mapping:
        out.append(f"{len(mapping)} pages renamed by hand: " + ", ".join(f"{stem(o)} -> {stem(n)}"
                                                                         for o, n in mapping.items()))
        out += moves.apply_moves(brain, mapping, moved=True)
        texts = _pages(brain)
    brain.lock["pages"] = {p: _fingerprint(t) for p, t in texts.items()}
    return out


# ------------------------------------------------------------------ private notes


def repair_headers(brain: Brain) -> list[str]:
    """Pages an earlier version gave a second front matter (on Windows), with one again."""
    fixed = []
    for p, text in _pages(brain).items():
        new = join_headers(text)
        if new != text:
            (brain.vault / p).write_text(new, encoding="utf-8", newline="\n")
            fixed.append(p)
    return [f"{len(fixed)} pages had two headers, joined into one: "
            + ", ".join(f"vault/{p}" for p in fixed)] if fixed else []


def secure_private(brain: Brain) -> list[str]:
    """Pages marked `private: true` outside vault/private/ are moved into it (git ignores
    it), so they are never committed. Run by `brain update` and `brain sync`."""
    from brain import moves
    if not brain.vault.is_dir():
        return []
    _ignore(brain, f"vault/{PRIVATE}/", "Private notes: on this computer only (`brain share` publishes one)")
    names = Names(moves._files(brain))
    mapping = {}
    for p in sorted(brain.vault.rglob("*.md")):
        rel = p.relative_to(brain.vault).as_posix()
        if rel.startswith(PRIVATE + "/") or any(part.startswith(".") for part in rel.split("/")):
            continue
        front, _ = split_front_matter(read_page(p))
        if front.get("private") is True:
            mapping[rel] = names.claim(PRIVATE, stem(rel), ".md", [])
    if not mapping:
        return []
    moves.apply_moves(brain, mapping)
    return [f"{len(mapping)} private notes moved to vault/{PRIVATE}/ (never committed): "
            + ", ".join(stem(n) for n in mapping.values())]


def share(brain: Brain, note: str, *, dry_run: bool = False) -> list[str]:
    """Make a private note a normal page: `private: true` is removed and it moves to
    vault/brain/, where the next `brain sync` publishes it."""
    from brain import moves
    cands = [note, f"{PRIVATE}/{note}", f"{PRIVATE}/{note}.md", note.removeprefix("vault/")]
    rel = next((c for c in cands if c.startswith(PRIVATE + "/") and (brain.vault / c).is_file()), None)
    if rel is None:
        raise BrainError(f"no private note `{note}` in vault/{PRIVATE}/")
    dest = Names(moves._files(brain)).claim(BRAIN, stem(rel), ".md", ["shared"])
    if dry_run:
        return [f"vault/{rel} -> vault/{dest} (dry run)"]
    text = _read(brain, rel)
    (brain.vault / rel).write_text(set_front(text, private=None), encoding="utf-8", newline="\n")
    out = [f"vault/{rel} -> vault/{dest}: shared; `brain sync` publishes it"]
    return out + moves.apply_moves(brain, {rel: dest})


# ------------------------------------------------------------------ brain update


def ensure_pages(brain: Brain) -> list[str]:
    """What a flat brain needs: the Brain page, a page per head node, the contents page,
    vault/raw/, AGENTS.md and the files pointing AI assistants to it."""
    from brain import structure
    out = []

    def write(rel: str, text: str) -> None:
        path = brain.vault / rel
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
            out.append(f"vault/{rel} written")
    write(BRAIN_PAGE, structure.BRAIN_PAGE)
    for n in structure.head_nodes(brain):
        write(node_path(n["name"]), set_front(f"{n['description']}\n", title=n["title"], node=True))
        path = brain.vault / node_path(n["name"])
        front, _ = split_front_matter(path.read_text(encoding="utf-8"))
        if front.get("node") is not True:
            path.write_text(set_front(path.read_text(encoding="utf-8"), node=True), encoding="utf-8", newline="\n")
    # Nodes named by `place` rules ("Guides/": workflows/guides) get a page, under the node
    # before them in the path, so a recipe can set out nodes below the head nodes.
    heads = {n["name"] for n in structure.head_nodes(brain)}
    for source in brain.sources():
        for to in (source.get("place") or {}).values():
            for target in as_list(to):
                chain = [p for p in str(target).strip("/").split("/") if p and p != structure.NODES]
                for parent, name in zip([None] + chain[:-1], chain):
                    if name in heads or (brain.vault / node_path(name)).exists():
                        continue
                    write(node_path(name), set_front("", title=name, node=True,
                                                     nodes=[parent] if parent else None))
    write(f"{structure.contents_dir(brain)}/index.md", structure.GUIDE_PAGE)
    keep = brain.vault / FILES / ".gitkeep"
    if not (brain.vault / FILES).is_dir():
        keep.parent.mkdir(parents=True, exist_ok=True)
        keep.write_text("", encoding="utf-8")
    out += old_sources_into_raw(brain)
    agents = brain.root / "AGENTS.md"
    if agents.is_file() and _sha16(agents.read_text(encoding="utf-8")) in OLD_AGENTS:
        agents.write_text(AGENTS, encoding="utf-8", newline="\n")   # as brain wrote it: nobody's own words
        out.append("AGENTS.md brought up to date")
    for rel, text in agent_files().items():
        path = brain.root / rel
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
            out.append(f"{rel} written")
    _ignore(brain, structure.TASKS, "Written by `brain update`")
    _ignore(brain, f"vault/{PRIVATE}/", "Private notes: on this computer only (`brain share` publishes one)")
    from brain import site
    out += site.ensure_site_files(brain)
    return out


def apply_rules(brain: Brain) -> list[str]:
    """Imported pages get the nodes brain.yml gives them (a source's `place` rules, else its
    `node`), on every update: change the rules and the pages follow. brain.lock remembers
    what the rules gave each page; a page whose nodes someone changed since (by hand,
    `brain move`, an AI assistant) keeps them."""
    ruled = brain.lock.get("ruled")
    ruled = ruled if isinstance(ruled, dict) else {}
    brain.lock["ruled"] = ruled
    changed = 0
    for source in brain.sources():
        state = (brain.lock.get("sources") or {}).get(source["id"]) or {}
        for rel, rec in (state.get("files") or {}).items():
            if not rel.endswith(".md") or not (brain.vault / rel).exists():
                continue
            text = _read(brain, rel)
            front, _ = split_front_matter(text)
            if front.get("node") is True:
                continue  # a node's own page: people say what it sits under
            rule = rule_nodes(source, rec.get("from", "")) or as_list(source.get("node"))
            if not rule:
                continue  # no rule for this page: it keeps the nodes it has
            cur = as_list(front.get("nodes"))
            prev = ruled.get(rel)
            if prev is not None and cur != prev:
                ruled.pop(rel)           # someone changed it: theirs from now on
                continue
            if prev is None and cur and cur != rule:
                continue                 # set by someone before any rule: leave it
            if cur != rule:
                sugg = [n for n in as_list(front.get("suggested_nodes")) if n not in rule] or None
                (brain.vault / rel).write_text(set_front(text, nodes=rule or None, suggested_nodes=sugg),
                                               encoding="utf-8", newline="\n")
                changed += 1
            if rule:
                ruled[rel] = rule
            else:
                ruled.pop(rel, None)
    return [f"{changed} pages given nodes by brain.yml (`place`, `node`)"] if changed else []


def match_case(brain: Brain) -> list[str]:
    """Node names written with other capitals than the node's page (`hdd-reader` for
    HDD-Reader.md), in pages' front matter and the sources' rules, are written as the page's."""
    texts = _pages(brain)
    fronts = {p: split_front_matter(t)[0] for p, t in texts.items()}
    nodes = nodes_of(brain, fronts, {p: _title(p, t) for p, t in texts.items()})
    lower: dict[str, list[str]] = defaultdict(list)
    for n in nodes:
        lower[n.lower()].append(n)

    def right(name: str) -> str:
        same = lower.get(name.lower(), [])
        return same[0] if name not in nodes and len(same) == 1 else name

    def rights(names) -> list[str]:
        return list(dict.fromkeys(right(n) for n in as_list(names)))
    changed = 0
    for p, front in fronts.items():
        keys = {k: rights(front[k]) for k in ("nodes", "suggested_nodes", "link")
                if k in front and rights(front[k]) != as_list(front[k])}
        if keys:
            (brain.vault / p).write_text(set_front(texts[p], **keys), encoding="utf-8", newline="\n")
            changed += 1
    before = json.dumps(brain.config.get("sources"), default=str)
    for source in brain.config.get("sources") or []:
        if source.get("node"):
            source["node"] = right(str(source["node"]))
        for pattern, to in (source.get("place") or {}).items():
            new = ["/".join(right(p) for p in str(t).split("/")) for t in as_list(to)]
            source["place"][pattern] = new if isinstance(to, list) else new[0] if new else to
    if json.dumps(brain.config.get("sources"), default=str) != before:
        brain.save_config()
    for key in ("ruled", "suggested", "rejected"):
        for p, names in (brain.lock.get(key) or {}).items():
            brain.lock[key][p] = rights(names)
    if isinstance(brain.lock.get("nodes"), list):
        brain.lock["nodes"] = sorted(set(rights(brain.lock["nodes"])))
    return [f"{changed} pages name a node with other capitals than its page: corrected"] if changed else []


def drop_deleted_rules(brain: Brain, unsure: set[str] = frozenset()) -> list[str]:
    """A node whose page was deleted is also taken out of the sources' `place` and `node` in
    brain.yml, which would make its page again: what they filed there goes to the node above
    it in the rule, if any. A node under `head_nodes` is only removed there, by hand; one
    whose page may have been renamed (`unsure`, see `follow_renames`) stays."""
    from brain import structure
    heads = {n["name"] for n in structure.head_nodes(brain)}
    gone = {n for n in brain.lock.get("nodes") or [] if not (brain.vault / node_path(n)).exists()}
    out = [f"node {n}: its page was deleted, but it is still under `head_nodes` in brain.yml, so the page is "
           f"written again: take it out there too" for n in sorted(gone & heads)]
    gone -= heads
    changed = set()

    def without(target) -> str:
        parts = [p for p in str(target).strip("/").split("/") if p]
        changed.update(gone & set(parts))
        return "/".join(p for p in parts if p not in gone)
    named = {p for s in brain.sources() for to in [*(s.get("place") or {}).values(), s.get("node")]
             for t in as_list(to) for p in str(t).strip("/").split("/")}
    maybe = sorted(n for n in gone & named if node_path(n) in unsure)
    if maybe:
        out.append(f"node{'s' if len(maybe) > 1 else ''} {', '.join(maybe)}: renamed or deleted? Several pages with "
                   f"the same text changed name, so the old page is written again: rename or delete one at a "
                   f"time, with a `brain update` after each")
        gone -= set(maybe)
    if not gone & named:
        return out
    for source in brain.config.get("sources") or []:
        place = source.get("place") or {}
        for pattern, to in list(place.items()):
            left = list(dict.fromkeys(t for t in map(without, as_list(to)) if t and t != structure.NODES))
            if left == [str(t).strip("/") for t in as_list(to)]:
                continue
            if left:
                place[pattern] = left if isinstance(to, list) else left[0]
            else:
                place.pop(pattern)
        if "place" in source and not place:
            source.pop("place")
        if source.get("node") in gone:
            changed.add(source.pop("node"))
    brain.save_config()
    return out + [f"node{'s' if len(changed) > 1 else ''} {', '.join(sorted(changed))} deleted: taken out of the "
                  f"sources' `place` and `node` in brain.yml"]


def drop_deleted_nodes(brain: Brain) -> list[str]:
    """A node whose page was deleted (by hand, `brain prune`, or its source with `mirror`)
    is taken out of every page's `nodes`, `suggested_nodes` and `link`: its pages stay,
    in their other nodes or in none, and get suggestions like any page in no node.
    brain.lock remembers the nodes of the last update, so a name that was never a node
    (a typo) is listed as an unknown node instead of being removed."""
    texts = _pages(brain)
    fronts = {p: split_front_matter(t)[0] for p, t in texts.items()}
    titles = {p: _title(p, t) for p, t in texts.items()}
    current = set(nodes_of(brain, fronts, titles))
    known = brain.lock.get("nodes")
    brain.lock["nodes"] = sorted(current)
    deleted = set(known or []) - current
    if not deleted:
        return []
    changed = 0
    for p, front in fronts.items():
        keys = {k: [n for n in as_list(front[k]) if n not in deleted]
                for k in ("nodes", "suggested_nodes", "link") if k in front}
        keys = {k: v for k, v in keys.items() if v != as_list(fronts[p][k])}
        if keys:
            (brain.vault / p).write_text(set_front(texts[p], **keys), encoding="utf-8", newline="\n")
            changed += 1
    return [f"node{'s' if len(deleted) > 1 else ''} {', '.join(sorted(deleted))} deleted: taken out of "
            f"{changed} pages (they keep their other nodes, or get suggestions)"]


def refresh(brain: Brain, *, dry_run: bool = False, silent: bool = False) -> list[str]:
    """`brain update` for a flat brain: suggest nodes for loose pages, related pages,
    each node's page list, the Brain and contents pages, and the task list."""
    from brain import structure, upstream
    pre = []
    if not dry_run:
        pre += structure.apply_paths(brain)
        pre += repair_headers(brain)
        pre += one_line(brain)
        pre += secure_private(brain)
        from brain import licences
        kept, unreadable = licences.keep_private(brain)   # published, not open access: private
        pre += [] if silent else kept
        unsure: set[str] = set()
        pre += follow_renames(brain, unsure)
        from brain import deadlinks, moves
        pre += deadlinks.follow_edited_renames(brain)
        pre += match_case(brain)
        pre += moves.follow_redirects(brain)
        pre += drop_deleted_rules(brain, unsure)
        pre += ensure_pages(brain)
        pre += apply_rules(brain)
        pre += drop_deleted_nodes(brain)
        pre += deadlinks.match_case(brain)
        pre += deadlinks.link_repository_files(brain)
        pre += deadlinks.unlink_mirrored(brain)
    texts = _pages(brain)
    fronts = {p: split_front_matter(t)[0] for p, t in texts.items()}
    titles = {p: _title(p, t) for p, t in texts.items()}
    nodes = nodes_of(brain, fronts, titles)
    node_paths = {n["path"] for n in nodes.values()}
    content = {p: t for p, t in texts.items()
               if p not in node_paths and p != BRAIN_PAGE and not _is_navigation(fronts[p])}
    private = {p for p in texts if p.startswith(PRIVATE + "/")}
    index = relevance.build(content, titles)

    members, suggested = defaultdict(list), defaultdict(list)
    shown = defaultdict(list)        # node -> the pages listed in it, each in its deepest nodes
    unknown = defaultdict(list)
    for p in content:
        for n in as_list(fronts[p].get("nodes")):
            (members if n in nodes else unknown)[n].append(p)
        mine = [n for n in as_list(fronts[p].get("nodes")) if n in nodes]
        for n in deepest(mine, nodes):
            shown[n].append(p)
        held = set(mine).union(*(_above(n, nodes) for n in mine))
        for n in as_list(fronts[p].get("suggested_nodes")):
            if n in nodes and n not in held:
                suggested[n].append(p)
    circular = []
    for name, info in nodes.items():
        for parent in info["part_of"]:
            if parent not in nodes:
                unknown[parent].append(info["path"])
        if name in {a for p in info["part_of"] for a in _lower_ancestry(p, nodes)}:
            circular.append(name)
    if circular:
        pre.append(f"{', '.join(sorted(circular))}: nodes under each other in a circle, so none has a place. Take "
                   f"one out of another's `nodes`, or use `link` to only connect them")
    tops = sorted(n for n, i in nodes.items() if i["head"] and i["path"] in fronts
                  and any(m in nodes and m != n for m in as_list(fronts[i["path"]].get("nodes"))))
    if tops:
        pre.append(f"{', '.join(tops)}: a main node (`head_nodes` in brain.yml) stays at the top, so its `nodes` "
                   f"are drawn as links")
    linked, no_page = links_of(fronts, nodes)
    for name, users in no_page.items():
        unknown[name] += [p for p in users if p not in unknown[name]]
    vectors = relevance.node_vectors(
        index, content, {n: (f"{i['title']} {i['description']}", members[n]) for n, i in nodes.items()})

    writes: dict[str, str] = {}
    # Suggest a node for pages in none. A suggestion someone removed is not made again.
    tool = brain.lock.setdefault("suggested", {})
    rejected = brain.lock.setdefault("rejected", {})
    new_suggestions = 0
    for p in sorted(content):
        front = fronts[p]
        mine = set(as_list(front.get("nodes"))) | set(as_list(front.get("suggested_nodes")))
        for n in tool.get(p, []):
            if n not in mine and n not in rejected.setdefault(p, []):
                rejected[p].append(n)
        tool[p] = [n for n in tool.get(p, []) if n in as_list(front.get("suggested_nodes"))]
        if mine or front.get("node"):
            continue
        no = set(rejected.get(p, []))
        best = [(n, s) for n, s in relevance.best_nodes(index, p, vectors, limit=3) if n not in no]
        if best and best[0][1] >= SUGGEST_MIN:
            writes[p] = set_front(texts[p], suggested_nodes=[best[0][0]])
            tool[p] = [best[0][0]]
            suggested[best[0][0]].append(p)
            new_suggestions += 1
    for d in (tool, rejected):
        for k in [k for k, v in d.items() if not v]:
            d.pop(k)

    # Related pages: suggested connections, never shown on a shared page if private.
    related_count = 0
    related_of: dict[str, list[str]] = {}
    shared = set(texts) - private
    for p in content:
        text = writes.get(p, texts[p])
        exclude = _links_from(text, set(texts)) | set(linked.get(p, [])) | (set() if p in private else private)
        rel = index.related(p, exclude=exclude)
        related_of[p] = [o for o, _ in rel]
        body = ""
        if rel:
            related_count += 1
            body = "## Related\n\nSuggested from shared words, not reviewed:\n\n" + "\n".join(
                f"- {_link(titles[o], o)}" for o, _ in rel)
        new = set_block(text, "related", body)
        if new != texts[p]:
            writes[p] = new

    # Reviewed connections (knowledge/relationships.json): each page's "Knowledge connections"
    from brain import check
    connected = check.write_connections(brain, texts, titles, writes)

    # `link:`: the line is shown on both pages
    both: dict[str, set[str]] = defaultdict(set)
    for p, others in linked.items():
        for o in others:
            both[p].add(o)
            if p not in private or o in private:
                both[o].add(p)
    for p, text in texts.items():
        now = writes.get(p, text)
        new = set_block(now, "links", "## Linked to\n\n" + "\n".join(
            f"- {_link(titles[o], o)}" for o in sorted(both[p], key=lambda o: titles[o].lower())) if p in both else "")
        if new != now:
            writes[p] = new

    def tree_count(name: str) -> int:
        return len(_tree_pages(name, nodes, members, suggested, shared, set()))

    for name, info in nodes.items():
        path = info["path"]
        text = writes.get(path, texts.get(path))
        if text is None:
            continue
        listing = _listing(name, nodes, shown, suggested, shared, titles, index, vectors, content, tree_count)
        new = set_block(text, "pages", listing)
        if new != text:
            writes[path] = new

    heads = [n for n in nodes.values() if n["head"]]
    if BRAIN_PAGE in texts:
        sections = "\n".join(f"- {_link(h['title'], h['path'])}" + (f": {h['description']}" if h["description"] else "")
                             for h in heads)
        new = set_block(writes.get(BRAIN_PAGE, texts[BRAIN_PAGE]), "sections", sections)
        if new != texts[BRAIN_PAGE]:
            writes[BRAIN_PAGE] = new

    loose = sorted(p for p in content if p in shared and not as_list(fronts[p].get("nodes"))
                   and p not in {q for v in suggested.values() for q in v})
    guide = f"{structure.contents_dir(brain)}/index.md"
    guide_writes = {}
    if (brain.vault / guide).exists():
        text = _read(brain, guide)
        lines = ["## Brain", ""]
        for h in heads:
            name = next(n for n, i in nodes.items() if i is h)
            desc = f": {h['description']}" if h["description"] else ""
            lines.append(f"- **{_link(h['title'], h['path'])}** ({tree_count(name)} pages){desc}")
        db = structure.database_dir(brain)
        if (brain.vault / db / "index.md").exists():
            lines += ["", "## Database", "", f"- {_link(structure._db_title(brain), db + '/index.md')}: results "
                      "from the databases this brain is connected to"]
        if loose:
            lines += ["", "## In no node yet", "",
                      f"{len(loose)} pages are not in a node yet. They are in the brain all the same, and "
                      "join nodes as they connect to other pages."]
        new = set_block(text, "directory", "\n".join(lines))
        if new != text:
            guide_writes[guide] = new

    limit = int(brain.config.get("task_limit") or structure.TASK_LIMIT)
    harvest, unused_files = _raw_tasks(brain)
    if dry_run:
        unreadable = []
    again = [] if dry_run else harvest_changes(brain, texts)
    tasks = {
        "possible nodes": _possible_nodes(content, fronts, titles, index, nodes, shared, texts)[:limit],
        "to harvest": harvest[:limit],
        "harvest again": again[:limit],
        "licence unknown": [f"- `{f}`" for f in unreadable][:limit],
        "unknown nodes": [f"- `{n}`, used by {', '.join(f'`{p}`' for p in sorted(ps)[:5])}"
                          for n, ps in sorted(unknown.items())],
        "deleted upstream": upstream.describe_gone(brain)[:limit],
        "unused files": unused_files[:limit],
    }
    counts = {k: len(v) for k, v in tasks.items()}
    if not dry_run:
        for p, text in {**writes, **guide_writes}.items():
            (brain.vault / p).write_text(text, encoding="utf-8", newline="\n")
        brain.save_lock()
        path = brain.root / structure.TASKS
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_tasks_page(tasks), encoding="utf-8", newline="\n")
    would = "would be " if dry_run else ""
    summary = (f"nodes: {len(heads)} head nodes, {len(nodes) - len(heads)} below them; "
               f"{len(loose)} pages in no node yet; {new_suggestions} nodes {would}suggested; "
               f"related pages on {related_count} pages; reviewed connections on {connected} pages; "
               f"{len(writes) + len(guide_writes)} pages {would}updated"
               + (f"; {len(private)} private notes (this computer only)" if private else ""))
    todo = ", ".join(f"{v} {k}" for k, v in counts.items() if v)
    return pre + [summary, (f"tasks in {structure.TASKS}: {todo}" if todo else "no tasks waiting")
                  + (" (dry run)" if dry_run else "")]


def _tree_pages(name, nodes, members, suggested, shared, seen) -> set[str]:
    if name in seen:
        return set()
    seen.add(name)
    own = {p for p in members[name] + suggested[name] if p in shared}
    for child, info in nodes.items():
        if name in info["part_of"]:
            own |= _tree_pages(child, nodes, members, suggested, shared, seen)
    return own


def _link(title: str, path: str) -> str:
    dest = f"<{path}>" if re.search(r"[\s()<>]", path) else path
    return f"[{title}]({dest})"


def _links_from(text: str, pages: set[str]) -> set[str]:
    out = set()
    for t in find_targets(GENERATED_RE.sub("\n", text)):
        if is_external(t.dest) or t.dest.startswith("#"):
            continue
        path = split_anchor(t.dest)[0].strip().lstrip("/")
        for cand in (path, path + ".md", path + "/index.md"):
            if cand in pages:
                out.add(cand)
    return out


def _listing(name, nodes, members, suggested, shared, titles, index, vectors, content, tree_count) -> str:
    children = sorted(((c, i) for c, i in nodes.items() if name in i["part_of"]), key=lambda c: c[1]["title"].lower())
    own = sorted({p for p in members[name] if p in shared}, key=lambda p: titles[p].lower())
    sugg = sorted({p for p in suggested[name] if p in shared and p not in own}, key=lambda p: titles[p].lower())
    blocks = []
    if children:
        blocks.append("\n".join(f"- **{_link(i['title'], i['path'])}** ({tree_count(c)} pages)" for c, i in children))
    if own:
        blocks.append("\n".join(f"- {_link(titles[p], p)}" for p in own))
    if sugg:
        blocks.append("Suggested by `brain update`, not confirmed yet:\n\n"
                      + "\n".join(f"- {_link(titles[p], p)}" for p in sugg))
    lines = ["## Pages", "", "\n\n".join(blocks) or "No pages yet."]
    vec = vectors.get(name, {})
    inside = _tree_pages(name, nodes, members, suggested, shared, set())
    elsewhere = sorted(((p, index.score(index.vectors.get(p, {}), vec)) for p in content
                        if p not in inside and p in shared), key=lambda s: (-s[1], s[0]))
    elsewhere = [s for s in elsewhere if s[1] >= relevance.RELATED_MIN][:8]
    if elsewhere:
        lines += ["", "## Related pages elsewhere", "", "Suggested from shared words, not reviewed:", ""]
        lines += [f"- {_link(titles[p], p)}" for p, _ in elsewhere]
    return "\n".join(lines).strip("\n")


def _groups(content, fronts, index, nodes, shared, texts) -> list[dict]:
    """Groups of strongly connected pages (links, or many shared words) that no node holds
    yet: {pages, centre, words (the ones they share most), heads (head nodes they are in)}."""
    pages = [p for p in content if p in shared]
    strong: dict[str, set[str]] = defaultdict(set)
    page_set = set(texts)
    for p in pages:
        for q in _links_from(texts[p], page_set):
            if q in content and q in shared and q != p:
                strong[p].add(q)
                strong[q].add(p)
        for q, s in index.related(p, limit=12, minimum=CLUSTER_MIN):
            if q in shared:
                strong[p].add(q)
                strong[q].add(p)
    groups: list[set[str]] = []
    for p in sorted(pages, key=lambda p: (-len(strong[p]), p)):
        group = {p} | strong[p]
        if len(group) < CLUSTER_SIZE:
            continue
        # mostly inside one node below the head nodes (counting the nodes below it): held already
        lower = Counter(n for q in group
                        for n in {a for m in as_list(fronts[q].get("nodes")) for a in _lower_ancestry(m, nodes)})
        if lower and lower.most_common(1)[0][1] >= 0.6 * len(group):
            continue
        if any(len(group & g) > 0.5 * min(len(group), len(g)) for g in groups):
            continue
        groups.append(group)
    out = []
    for group in groups:
        centre = max(group, key=lambda q: (len(strong[q] & group), q))
        weights = Counter()
        for q in group:
            weights.update(index.vectors.get(q, {}))
        out.append({"pages": group, "centre": centre, "words": [w for w, _ in weights.most_common(3)],
                    "heads": sorted({h for q in group for n in as_list(fronts[q].get("nodes"))
                                     for h in heads_of(n, nodes)})})
    return out


def groups(brain: Brain) -> tuple[list[dict], dict[str, str]]:
    """(groups of pages that could become a node, every page's title), as the brain is now."""
    texts = _pages(brain)
    fronts = {p: split_front_matter(t)[0] for p, t in texts.items()}
    titles = {p: _title(p, t) for p, t in texts.items()}
    nodes = nodes_of(brain, fronts, titles)
    paths = {n["path"] for n in nodes.values()}
    content = {p: t for p, t in texts.items() if p not in paths and p != BRAIN_PAGE and not _is_navigation(fronts[p])}
    shared = {p for p in texts if not p.startswith(PRIVATE + "/")}
    return _groups(content, fronts, relevance.build(content, titles), nodes, shared, texts), titles


def _possible_nodes(content, fronts, titles, index, nodes, shared, texts) -> list[str]:
    """Those groups, as lines for an AI assistant or a person to decide on."""
    out = []
    for g in _groups(content, fronts, index, nodes, shared, texts):
        group, centre, words, spans = g["pages"], g["centre"], g["words"], g["heads"]
        where = f", across {', '.join(nodes[h]['title'] for h in spans)}" if spans else ""
        listed = ", ".join(_link(titles[q], q) for q in sorted(group, key=lambda q: titles[q].lower())[:10])
        more = f" and {len(group) - 10} more" if len(group) > 10 else ""
        out.append(f"- **Around {_link(titles[centre], centre)}** ({len(group)} pages{where}; shared words: "
                   f"{', '.join(words)}): {listed}{more}")
    return out


def harvest_changes(brain: Brain, texts: dict[str, str]) -> list[str]:
    """Harvested files that changed since their note was written. brain.lock keeps, per file
    named in a note's `harvested_from`, a fingerprint of the file and of the note's text: a
    file that changed while its note did not is listed; once the note changes too, the new
    pair is recorded and it is no longer listed."""
    import hashlib
    table = brain.lock.get("harvested") if isinstance(brain.lock.get("harvested"), dict) else {}
    out, seen = [], set()
    for page, text in sorted(texts.items()):
        front, _ = split_front_matter(text)
        rel = str(front.get("harvested_from") or front.get("source_file") or "").strip().lstrip("/")
        path = brain.vault / rel
        if not rel or not path.is_file():
            continue
        seen.add(rel)
        now = {"file": hashlib.sha256(path.read_bytes()).hexdigest()[:16], "note": _fingerprint(text)}
        before = table.get(rel)
        if before and before["file"] != now["file"] and before["note"] == now["note"]:
            out.append(f"- `{rel}` changed: update {_link(_title(page, text), page)}")
            continue
        table[rel] = now
    brain.lock["harvested"] = {k: v for k, v in table.items() if k in seen}
    return out


def note_path(file: str, taken: set[str]) -> str:
    """Where a harvested file's note goes: the same tree, under vault/brain/ for vault/raw/
    (raw/project_1/report.pdf -> brain/project_1/report.md), or beside it in vault/private/.
    Folders under vault/brain/ are only for finding files: nodes come from front matter."""
    top, _, rest = file.partition("/")
    base = posixpath.splitext(rest)[0]
    folder = BRAIN if top == FILES else top
    path = f"{folder}/{base}.md"
    if path in taken:
        path = f"{folder}/{base}-notes.md"
    return path


def _raw_tasks(brain: Brain) -> tuple[list[str], list[str]]:
    """Files in vault/raw/ that no page uses (no link, no `harvested_from`): documents (PDF,
    spreadsheets, slides) to harvest, and other files (images, scripts) no page uses.
    Documents dropped into vault/private/ are listed too, marked private: their notes stay
    in vault/private/."""
    from brain import moves
    if not (brain.vault / FILES).is_dir() and not (brain.vault / PRIVATE).is_dir():
        return [], []
    all_files = moves._files(brain)
    used = set()
    for page in (f for f in all_files if f.endswith(".md")):
        text = read_page(brain.vault / page)
        front, _ = split_front_matter(text)
        for key in ("harvested_from", "source_file"):
            if front.get(key):
                used.add(str(front[key]).lstrip("/"))
        dests = [t.dest for t in find_targets(text)] + [m.group(2) for m in moves.SVG_HREF_RE.finditer(text)] \
            + re.findall(r'<img\b[^>]*?\bsrc="([^"]+)"', text)
        for dest in dests:
            if is_external(dest) or dest.startswith("#"):
                continue
            found = moves._resolve(split_anchor(dest)[0], posixpath.dirname(page), all_files)
            if found:
                used.add(found[0])
    unused = sorted(f for f in all_files if f.startswith(FILES + "/") and f not in used
                    and not posixpath.basename(f).startswith("."))
    docs = [f"- `{f}` -> `{note_path(f, all_files)}`" for f in unused
            if posixpath.splitext(f)[1].lower() in DOCUMENTS]
    docs += [f"- `{f}` -> `{note_path(f, all_files)}` **(private: `private: true`)**"
             for f in sorted(all_files) if f.startswith(PRIVATE + "/") and f not in used
             and posixpath.splitext(f)[1].lower() in DOCUMENTS]
    other = [f"- `{f}`" for f in unused if posixpath.splitext(f)[1].lower() not in DOCUMENTS]
    return docs, other


def _tasks_page(tasks: dict[str, list[str]]) -> str:
    parts = ["# Tasks", "",
             "Written by `brain update`; rewritten every run. Follow AGENTS.md. Nothing here is "
             "required: the brain works without it.", ""]
    heads = {
        "possible nodes": ("Possible nodes", "Groups of pages that link to each other or share many words, "
                           "and that no node holds yet. If a group is one topic, make it a node: a page "
                           "with `node: true` and `nodes: [<node>]`, and add its name to the pages' "
                           "`nodes`. Leave a group that is not one topic."),
        "licence unknown": ("PDFs whose licence could not be read", "They are published as usual. If one "
                            "is a paper that is not open access, move it to the same folders under vault/private/."),
        "harvest again": ("Files to harvest again", "Files that changed since their note was written. Update "
                          "each note (summary, key values) from the new file; `brain update` then stops listing it."),
        "to harvest": ("Files to harvest", f"Documents in vault/{FILES}/ that no page uses yet. For each, "
                       "write a note page at the path after `->` (it follows the file's folders), with "
                       "`harvested_from: <path>` and `nodes` in its front matter, a link to the file, a "
                       "summary and key values with page references. Folders under vault/brain/ are only "
                       "for finding files: nodes come from front matter."),
        "unknown nodes": ("Unknown nodes", "Names used in `nodes` that no node page has, or in `link` that no page has. Fix the "
                          "name, or make the node: a page in vault/brain/ with that name and `node: true`."),
        "deleted upstream": ("Deleted in the source", "Pages their wiki or repository deleted. Decide with the "
                             "person whether each is wrong (remove it) or still useful (keep it; it stays the "
                             "brain's own page). `brain prune` removes, in one go, those not edited, not "
                             "linked and without typed connections."),
        "unused files": ("Files no page uses", f"Other files in vault/{FILES}/ (images, scripts) that no page "
                         "links to. Link them from the page they belong to, or ask the person whether they "
                         "can be removed."),
    }
    for key, items in tasks.items():
        title, how = heads[key]
        parts += [f"## {title}", "", how, ""] + (items or ["None."]) + [""]
    return "\n".join(parts)


# ------------------------------------------------------------------ the site


def sluggify(path: str) -> str:
    """A vault path's address on the site, as Quartz makes it."""
    s = path[:-3] if path.endswith(".md") else path
    s = re.sub(r"\s", "-", s).replace("&", "-and-").replace("%", "-percent").replace("?", "").replace("#", "")
    return s


def site_data(brain: Brain) -> dict:
    """What the site needs to draw a flat brain as if it had folders: per page (by its
    address), its nodes, whether it is a node and under which nodes, its head node, its
    links (written in it), its related pages (suggested) and reviewed connections."""
    texts = _pages(brain)
    fronts = {p: split_front_matter(t)[0] for p, t in texts.items()}
    titles = {p: _title(p, t) for p, t in texts.items()}
    nodes = nodes_of(brain, fronts, titles)
    by_path = {i["path"]: n for n, i in nodes.items()}
    page_set = set(texts)
    relations = defaultdict(list)
    path = brain.root / RELATIONSHIPS
    if path.is_file():
        try:
            for r in json.loads(path.read_text(encoding="utf-8")):
                if isinstance(r, dict) and r.get("source") in page_set and r.get("target") in page_set:
                    relations[r["source"]].append({"target": sluggify(r["target"]), "type": str(r.get("type") or ""),
                                                   "reason": str(r.get("reason") or "")})
        except ValueError:
            pass
    linked, _unknown = links_of(fronts, nodes)
    pages = {}
    for p, text in texts.items():
        front = fronts[p]
        name = by_path.get(p)
        mine = [n for n in as_list(front.get("nodes")) if n in nodes and not name]   # a node's: `partOf`, or a link
        held = set(mine).union(*(_above(n, nodes) for n in mine))
        sugg = [n for n in as_list(front.get("suggested_nodes")) if n in nodes and n not in held]
        mine = deepest(mine, nodes)
        near = set(nodes[name]["part_of"] if name else mine)
        far = {a for n in near for a in _above(n, nodes)} | held
        if name:
            parents = nodes[name]["part_of"]
            cluster = (heads_of(name, nodes) or [""])[0]
        else:
            parents = []
            cluster = next((h for n in mine + sugg for h in heads_of(n, nodes)), "")
        related = []
        m = re.search(r"<!-- brain:related start -->(.*?)<!-- brain:related end -->", text, re.S)
        if m:
            related = [sluggify(q) for q in _links_from(m.group(1), page_set)]
        pages[sluggify(p)] = {
            "node": name or "",
            "head": bool(name and nodes[name]["head"]),
            "nodes": mine,
            "suggested": sugg,
            "partOf": [n for n in parents if n in nodes],
            "above": sorted(sluggify(nodes[n]["path"]) for n in far - near),
            "cluster": cluster,
            "links": sorted(sluggify(q) for q in _links_from(text, page_set) if q != p),
            "related": related,
            "relations": relations.get(p, []) + [{"target": sluggify(q), "type": "linked", "reason": ""}
                                                 for q in linked.get(p, [])],
            "private": p.startswith(PRIVATE + "/"),
        }
    node_slugs = {n: sluggify(i["path"]) for n, i in nodes.items()}
    return {"pages": pages, "nodes": node_slugs,
            "heads": [n for n, i in nodes.items() if i["head"]]}


# ------------------------------------------------------------------ AI assistant files


def _sha16(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


# Earlier versions of AGENTS below and of structure.AGENTS (for folders). A brain that still
# has one gets the new text at `brain update`; a file people changed is left alone. When you
# change AGENTS, add the hash of the text it replaces.
OLD_AGENTS = {
    "c7fd86e347dee804", "a1e448dae370ee73", "79b5a6d75bb7b62b", "f367b692abb70e6b", "374182ea4cf38cd1",
    "ad8e5e040ac291dd", "7a5036fb78bbd1e5", "83246a95ec555d1c", "4881cb6d089ca23f", "153c43dc4c50e7ea",
    "b72c3fdc51082283", "252093d05ded8b90", "5acb29f8a4713b74", "8c1c4e10abeb98b6", "3d01682cd0f8710b",
}

AGENTS = """\
# Instructions for AI assistants

This folder is a shared brain built with build-a-brain (`brain`). These instructions
apply to any AI assistant (Claude, Copilot, Codex, Gemini, ...). Pages are Markdown in
`vault/`; the brain's settings are in `brain.yml`.

## How the brain is organised

- `vault/brain/`: every page, in one folder. Nothing is filed into folders: a page
  belongs to **nodes** through its front matter, and can belong to several:
  `nodes: [Alpha, methods]`.
- Nodes are pages. The **head nodes** are listed under `head_nodes` in `brain.yml`, with a
  description of what belongs in each (`vault/brain/<name>.md`). Any other page with
  `node: true` is a node below them, with `nodes: [<node>, ...]` saying what it sits under. People define the head
  nodes; nodes below them form as the brain grows.
- How pages nest and connect is under "Nesting and links" below.
- A page in no node is normal. It appears in the brain with no edges until it connects.
- `suggested_nodes:` is added by `brain update` from shared words. Move a suggestion into
  `nodes` to confirm it, or delete it to reject it (it is not suggested again).
- `vault/raw/`: every file that is not a page, in one folder: attachments pages use
  (images, scripts, plots) and material people drop in to be harvested (PDF, Excel,
  slides). A document no page uses yet gets a note page that summarises it.
- The contents page (`vault/contents/` by default; `paths.contents` in `brain.yml`) and the
  Database page (`vault/database/`; `paths.database`) are written by `brain`. Leave them.
- `vault/private/`: the person's private notes. Git ignores it: never copy its content into
  shared pages, and never link to it from them.
- Pages imported from a wiki or repository keep `source` and `source_path` in their front
  matter. `brain update` uses them to keep the page updated: never change or remove them.
  Their `nodes` are kept when the page is refreshed from its source.
- `brain.yml` can give imported pages nodes without you: a source's `node:` and `place:`
  rules (source folder -> node). Suggest a rule when you see a pattern.

## Nesting and links

Everything is set in a page's front matter. Names are file names without `.md`
(`Alpha-tests.md` is `Alpha-tests`), never titles; capitals do not matter.

| Front matter | What it does |
|---|---|
| `node: true` | this page is a node: others can go under it |
| `nodes: [Alpha]` | this page, or node, goes under Alpha |
| `link: [Beta]` | a line between this page and Beta: neither moves |

To nest Projects > Alpha > Alpha tests > Test 3, each names the one directly above it:

    Alpha.md         node: true    nodes: [projects]        (projects is a head node)
    Alpha-tests.md   node: true    nodes: [Alpha]
    Test-3.md                      nodes: [Alpha-tests]

- **Only a node can hold pages.** A name in `nodes` that is an ordinary page, or no page, is
  listed under "Unknown nodes" in `knowledge/tasks.md`. Add `node: true` to that page, or use `link`.
- **Several names in one branch**: `nodes: [Alpha, Alpha-tests]` is allowed. The page is shown
  under the deepest one only, in the sidebar, the page lists and the graph. Do not "clean up"
  the other names: people keep them on purpose.
- **Several names in separate branches**: `nodes: [Alpha, methods]` shows the page in both.
- **Two nodes that name each other** are linked, not nested. If only one names the other, it
  goes under it.
- **A head node stays at the top**: names in its own `nodes` are drawn as links.
- **No circles**: if A is under B, B under C and C under A, none has a place. `brain update`
  says so; take one name out.
- **`link` goes on one page only.** `brain update` lists the other under "Linked to" on both.
  To remove it, delete the name from the page that has the `link`.
- Use `nodes` for "belongs to" and `link` for "has to do with". When unsure, use `link`.

In the graph, solid lines are nodes, `link`, links in the text and reviewed connections
(`knowledge/relationships.json`). Dashed lines are suggestions from shared words that nobody
has confirmed. A link in the text or a reviewed connection to a node further up the page's
own branch gets no line of its own.

After changing any of these, run `brain update`.

## Updating the brain

When asked to update the brain:

1. Run `brain update`. It brings in changes from the sources, suggests nodes for pages in
   none, refreshes related pages, the contents page and each node's page list, and writes
   `knowledge/tasks.md`.
2. Give pages their nodes: for a page in no node, or with `suggested_nodes`, decide from
   the node descriptions and the page itself, and set `nodes:` (or `brain move <page>...
   --to <node>`); leave it in none if nothing fits yet. A page can be in several nodes.
3. Work through `knowledge/tasks.md`:
   - **Possible nodes**: groups of connected pages no node holds. If a group is one topic,
     make it a node: a page in `vault/brain/` with `node: true`, `nodes: [<the node(s) it
     sits under>]` and a short description, and add its name to its pages' `nodes`.
   - **Files to harvest again**: the file changed since its note was written: update the
     note's summary and key values from the new file.
   - **Papers kept private**: `brain update` moves a published PDF that is not open access
     to the same folders under `vault/private/`. Its note can be a shared page, but it cites
     the paper (title, authors, journal, DOI) with `harvested_from: private/<file>` and never
     links the file. If the PDF reserves text and data mining or AI-training rights, write
     the citation only and leave the summary and key values to a person.
   - **Files to harvest**: for each document, write a note page at the path given after
     `->` (it follows the file's folders: `raw/project_1/report.pdf` ->
     `brain/project_1/report.md`). Folders under `vault/brain/` only help people find
     files; the note's place in the brain comes from its `nodes`. Front matter: `title`,
     `harvested_from: raw/<file>`, `nodes`. For a document in `vault/private/`, the note
     goes in `vault/private/` too, with `private: true` and `harvested_from:
     private/<file>`: it stays on the person's computer. Body: a link to the file,
     a short summary, and key values, each with the page it is on. Quote numbers exactly.
   - **Unknown nodes**: fix the name or make the node.
   - **Deleted in the source**: ask the person whether each page was wrong (remove it with
     `brain prune`, which only removes unedited, unlinked pages, or by hand) or is still
     useful (keep it). Never delete a page the person has not agreed to remove.
   - **Files no page uses**: link each from the page it belongs to, or ask the person.
4. Run `brain update` again, so the lists and related pages follow.
5. Tell the person what you changed and anything you were unsure of. Put questions in
   your reply, never in files left in the brain. Never run `brain sync`: the person
   reviews the changes and shares them.

Pages from a source not approved for AI assistants (`llm_approval: false` in `brain.yml`)
are for a person only: leave them.

## Rules

- Never edit between `<!-- brain:... start -->` and `<!-- brain:... end -->`: those
  sections are rewritten by `brain update`.
- Never edit `brain.lock`, or the files in `vault/raw/`.
- Links are written from the vault root, e.g. `[Server setup](brain/Server-setup.md)`. A page renamed
  by hand is recognised by `brain update`, which makes links, connections and nodes follow.
- "Related" lists are suggestions from shared words, not facts. When answering
  questions from the brain, cite the page you read and quote numbers from it.
"""


def agent_files() -> dict[str, str]:
    from brain import structure
    return {**structure.agent_files(), "AGENTS.md": AGENTS}
