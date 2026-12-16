"""A brain organised by head nodes.

    vault/
      index.md          home page
      nodes/<name>/     one folder per head node (materials, software, ...), from brain.yml
      guide/            a directory of the brain, its list written by `brain update`
      datasets/         the Database page (results from connected databases)
      sources/          files dropped in for an AI assistant to harvest (PDF, Excel, slides):
                        not a page or tab on the site; each harvested file gets a note in a
                        head node that links to it
      inbox/            pages not yet placed in a head node
    AGENTS.md           instructions for any AI assistant (CLAUDE.md etc. only point to it)
    knowledge/tasks.md  what needs judgement, written by `brain update` (not committed)

Head nodes are set in brain.yml, each with a description an AI assistant uses to decide
what belongs there:

    head_nodes:
      - name: materials
        description: Materials studied by the group, one folder each, with their results

`brain build --configure` adds head nodes to an existing brain (asking for them, or from
--head-node) and creates the folders, the guide and AGENTS.md. `brain update` then keeps
the guide, each head node's page list and each page's related pages up to date, and
writes the task list. Placing pages, harvesting sources and reorganising after a new head
node is added are tasks for an AI assistant following AGENTS.md (or a person), done with
`brain move`.
"""

from __future__ import annotations

import posixpath
import re
from collections import defaultdict
from pathlib import Path

from brain import relevance
from brain.links import find_targets, is_external, split_anchor
from brain.pages import GENERATED_RE, set_block, split_front_matter
from brain.project import Brain, BrainError

NODES, GUIDE, DATABASE, SOURCES, INBOX = "nodes", "guide", "datasets", "sources", "inbox"
TASKS = "knowledge/tasks.md"
NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]*")
TASK_LIMIT = 30


# ------------------------------------------------------------------ head nodes


def parse_node(item) -> dict:
    """A head node from brain.yml or the command line: {name, title, description}, or
    "name: description" / "name, description"."""
    if isinstance(item, dict):
        name, title, desc = item.get("name"), item.get("title"), item.get("description")
    else:
        text = str(item)
        if re.match(r"\s*[:,]", text):
            raise BrainError(f"head node {item!r} needs a name before the description")
        m = re.match(r"\s*([^:,]+?)\s*[:,]\s*(.*)$", text, re.S)
        name, desc = (m.group(1), m.group(2)) if m else (text, "")
        title = None
    raw = str(name or "").strip()
    slug = re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-")
    if not NAME_RE.fullmatch(slug):
        raise BrainError(f"head node {item!r} needs a name (letters, digits, -)")
    title = str(title or raw.replace("-", " ").replace("_", " ")).strip()
    title = title[:1].upper() + title[1:]
    return {"name": slug, "title": title, "description": str(desc or "").strip()}


def head_nodes(brain: Brain) -> list[dict]:
    return [parse_node(i) for i in brain.config.get("head_nodes") or []]


def node_dir(name: str) -> str:
    return f"{NODES}/{name}"


# ------------------------------------------------------------------ configure


def configure(brain: Brain, new: list) -> list[str]:
    """Add or update head nodes in brain.yml and create what a head-node brain needs.
    Never removes a head node or changes an existing page's text."""
    nodes = {n["name"]: n for n in head_nodes(brain)}
    out = []
    for item in new:
        n = parse_node(item)
        old = nodes.get(n["name"])
        if old:
            old["description"] = n["description"] or old["description"]
            if isinstance(item, dict) and item.get("title"):
                old["title"] = n["title"]
        else:
            nodes[n["name"]] = n
            out.append(f"head node added: {n['title']} (vault/{node_dir(n['name'])}/)")
    if not nodes:
        raise BrainError("give at least one head node, e.g. --head-node \"materials: materials we study\"")
    brain.config["head_nodes"] = list(nodes.values())
    _order_config(brain)
    brain.save_config()

    for n in nodes.values():
        page = brain.vault / node_dir(n["name"]) / "index.md"
        if not page.exists():
            _write(page, f"---\ntitle: {n['title']}\nknowledge_role: navigation\n---\n\n{n['description']}\n")
    guide = brain.vault / GUIDE / "index.md"
    if not guide.exists():
        _write(guide, GUIDE_PAGE)
        out.append("guide written: vault/guide/index.md")
    # The folder holding the head nodes is shown on the site as "Brain", not "nodes".
    brain_page = brain.vault / NODES / "index.md"
    if not brain_page.exists():
        _write(brain_page, BRAIN_PAGE)
    keep = brain.vault / SOURCES / ".gitkeep"
    if not keep.exists():
        _write(keep, "")
        out.append("vault/sources/ created: drop in PDFs, spreadsheets or slides to harvest")
    for rel, text in agent_files().items():
        path = brain.root / rel
        if not path.exists():
            _write(path, text)
            out.append(f"{rel} written")
    _ignore(brain, TASKS)
    out.append("Next: `brain update` (or ask your AI assistant to update the brain) to place pages "
               "in the head nodes.")
    return out


def _order_config(brain: Brain) -> None:
    """Keep brain.yml readable: title, base_url, head_nodes, then the rest."""
    first = ["title", "base_url", "head_nodes"]
    cfg = brain.config
    brain.config = {**{k: cfg[k] for k in first if k in cfg}, **{k: v for k, v in cfg.items() if k not in first}}


def _ignore(brain: Brain, rel: str) -> None:
    path = brain.root / ".gitignore"
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    if rel not in text.split():
        path.write_text(text.rstrip("\n") + f"\n# Written by `brain update`\n{rel}\n", encoding="utf-8", newline="\n")


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


# ------------------------------------------------------------------ refresh (brain update)


def _pages(brain: Brain) -> dict[str, str]:
    out = {}
    for p in sorted(brain.vault.rglob("*.md")):
        rel = p.relative_to(brain.vault)
        if any(part.startswith(".") for part in rel.parts) or rel.parts[0] == SOURCES:
            continue
        out[rel.as_posix()] = p.read_text(encoding="utf-8", errors="replace")
    return out


def _title(path: str, text: str) -> str:
    front, _ = split_front_matter(text)
    if front.get("title"):
        return str(front["title"])
    stem = posixpath.basename(posixpath.dirname(path)) if path.endswith("/index.md") else posixpath.basename(path)[:-3]
    return stem.replace("-", " ")


def _link(title: str, path: str) -> str:
    dest = f"<{path}>" if re.search(r"[\s()<>]", path) else path
    return f"[{title}]({dest})"


def _links_from(text: str, pages: set[str]) -> set[str]:
    """Pages a page links to itself (generated sections, such as its related list, left out)."""
    out = set()
    for t in find_targets(GENERATED_RE.sub("\n", text)):
        if is_external(t.dest) or t.dest.startswith("#"):
            continue
        path = split_anchor(t.dest)[0].strip().lstrip("/")
        for cand in (path, path + ".md", path + "/index.md"):
            if cand in pages:
                out.add(cand)
    return out


def is_structural(path: str, front: dict) -> bool:
    """Pages that organise rather than say something: home, guide, Database, head node
    index pages, navigation pages. They get no related pages and are not suggested."""
    top = path.split("/", 1)[0]
    return (path in ("index.md", f"{NODES}/index.md") or top in (GUIDE, DATABASE)
            or re.fullmatch(rf"{NODES}/[^/]+/index\.md", path) is not None
            or front.get("knowledge_role") == "navigation")


def refresh(brain: Brain, *, dry_run: bool = False) -> list[str]:
    nodes = head_nodes(brain)
    if not nodes:
        return []
    texts = _pages(brain)
    fronts = {p: split_front_matter(t)[0] for p, t in texts.items()}
    titles = {p: _title(p, t) for p, t in texts.items()}
    content = {p: t for p, t in texts.items() if not is_structural(p, fronts[p])}
    index = relevance.build(content, titles)
    in_node = {n["name"]: [p for p in content if p.startswith(node_dir(n["name"]) + "/")] for n in nodes}
    vectors = relevance.node_vectors(index, content, {n["name"]: (n["description"], in_node[n["name"]]) for n in nodes})
    all_pages = set(texts)

    writes: dict[str, str] = {}
    related_count = 0
    for p, text in content.items():
        linked = _links_from(text, all_pages)
        rel = index.related(p, exclude=linked)
        body = ""
        if rel:
            related_count += 1
            body = "## Related\n\nSuggested from shared words, not reviewed:\n\n" + "\n".join(
                f"- {_link(titles[o], o)}" for o, _ in rel)
        new = set_block(text, "related", body)
        if new != text:
            writes[p] = new

    for n in nodes:
        path = f"{node_dir(n['name'])}/index.md"
        text = writes.get(path, texts.get(path))
        if text is None:
            continue
        new = set_block(text, "pages", _node_listing(n, in_node[n["name"]], titles, index, vectors, content))
        if new != text:
            writes[path] = new

    sections = "\n".join(f"- {_link(n['title'], node_dir(n['name']) + '/index.md')}"
                         + (f": {n['description']}" if n["description"] else "") for n in nodes)
    brain_path = f"{NODES}/index.md"
    if brain_path in texts:
        new = set_block(texts[brain_path], "sections", sections)
        if new != texts[brain_path]:
            writes[brain_path] = new

    guide_path = f"{GUIDE}/index.md"
    if guide_path in texts:
        text = writes.get(guide_path, texts[guide_path])
        new = set_block(text, "directory", _directory(brain, nodes, in_node, content, titles))
        if new != text:
            writes[guide_path] = new

    tasks = _tasks(brain, nodes, content, fronts, titles, index, vectors)
    counts = {k: len(v) for k, v in tasks.items()}
    if not dry_run:
        for p, text in writes.items():
            (brain.vault / p).write_text(text, encoding="utf-8", newline="\n")
        _write(brain.root / TASKS, _tasks_page(tasks))
    summary = (f"head nodes: {len(nodes)}; related pages on {related_count} pages; "
               f"{len(writes)} pages {'would be ' if dry_run else ''}updated")
    todo = ", ".join(f"{v} {k}" for k, v in counts.items() if v)
    return [summary, (f"tasks in {TASKS}: {todo}" if todo else "no tasks waiting")
            + (" (dry run)" if dry_run else "")]


def _node_listing(n, pages, titles, index, vectors, content) -> str:
    base = node_dir(n["name"]) + "/"
    groups = defaultdict(list)
    for p in sorted(pages, key=lambda p: titles[p].lower()):
        sub = posixpath.dirname(p[len(base):])
        groups[sub].append(p)
    lines = ["## Pages", ""]
    if not pages:
        lines.append("No pages yet.")
    for sub in sorted(groups, key=str.lower):
        if sub:
            idx = f"{base}{sub}/index.md"
            label = titles.get(idx) or sub.replace("-", " ")
            lines += ["", f"### {label}", ""]
        lines += [f"- {_link(titles[p], p)}" for p in groups[sub]]
    vec = vectors.get(n["name"], {})
    elsewhere = sorted(((p, index.score(index.vectors.get(p, {}), vec)) for p in content if p not in pages),
                       key=lambda s: (-s[1], s[0]))
    elsewhere = [s for s in elsewhere if s[1] >= relevance.RELATED_MIN][:8]
    if elsewhere:
        lines += ["", "## Related pages elsewhere", "", "Suggested from shared words, not reviewed:", ""]
        lines += [f"- {_link(titles[p], p)}" for p, _ in elsewhere]
    return "\n".join(lines)


def _directory(brain, nodes, in_node, content, titles) -> str:
    lines = ["## Brain", ""]
    for n in nodes:
        count = len(in_node[n["name"]])
        desc = f": {n['description']}" if n["description"] else ""
        lines.append(f"- **{_link(n['title'], node_dir(n['name']) + '/index.md')}** ({count} pages){desc}")
    if (brain.vault / DATABASE / "index.md").exists():
        lines += ["", "## Database", "", f"- {_link(_db_title(brain), DATABASE + '/index.md')}: results from the "
                  "databases this brain is connected to"]
    loose = [p for p in content if not p.startswith(NODES + "/")]
    if loose:
        lines += ["", "## Not yet placed", "",
                  f"{len(loose)} pages are not yet in one of the sections above."]
    return "\n".join(lines)


def page_title(brain: Brain, rel: str, default: str) -> str:
    """A page's title (its front matter), e.g. for the tab that opens it."""
    page = brain.vault / rel
    front, _ = split_front_matter(page.read_text(encoding="utf-8")) if page.exists() else ({}, "")
    return str(front.get("title") or default)


def _db_title(brain: Brain) -> str:
    return page_title(brain, f"{DATABASE}/index.md", "Database")


def _person_only_sources(brain: Brain) -> set[str]:
    return {s["id"] for s in brain.sources() if s.get("llm_approval") is False}


def _tasks(brain, nodes, content, fronts, titles, index, vectors) -> dict[str, list[str]]:
    limit = int(brain.config.get("task_limit") or TASK_LIMIT)
    person_only = _person_only_sources(brain)

    def fit(p):
        best = relevance.best_nodes(index, p, vectors)
        return ", ".join(f"{n} ({s:.2f})" for n, s in best) or "no clear match"

    def mark(p):
        return " **(person only)**" if fronts[p].get("source") in person_only else ""

    place = [f"- `{p}`: {titles[p]}. Best fit: {fit(p)}{mark(p)}"
             for p in sorted(content) if not p.startswith(NODES + "/")]

    referenced = set()
    for text in content.values():
        for t in find_targets(text):
            path = split_anchor(t.dest)[0].lstrip("/")
            if path.startswith(SOURCES + "/"):
                referenced.add(path)
    for f in fronts.values():
        for key in ("harvested_from", "source_file"):
            if f.get(key):
                referenced.add(str(f[key]).lstrip("/"))
    harvest = []
    src = brain.vault / SOURCES
    if src.is_dir():
        for f in sorted(src.rglob("*")):
            rel = f.relative_to(brain.vault).as_posix()
            if f.is_file() and not f.name.startswith(".") and rel not in referenced:
                harvest.append(f"- `{rel}`")

    review = []
    for n in nodes:
        if any(p.startswith(node_dir(n["name"]) + "/") for p in content):
            continue
        cands = sorted(((p, index.score(index.vectors.get(p, {}), vectors[n["name"]])) for p in content),
                       key=lambda s: (-s[1], s[0]))[:10]
        cands = [f"`{p}` ({s:.2f})" for p, s in cands if s > 0]
        review.append(f"- **{n['title']}** (`{node_dir(n['name'])}/`) has no pages yet. "
                      f"Pages that may belong there: {', '.join(cands) or 'none found'}")
    return {"to place": place[:limit] + ([f"- ... {len(place) - limit} more"] if len(place) > limit else []),
            "to harvest": harvest[:limit],
            "new head nodes to fill": review}


def _tasks_page(tasks: dict[str, list[str]]) -> str:
    parts = ["# Tasks", "",
             "Written by `brain update`; rewritten every run. Follow AGENTS.md. Pages marked "
             "**(person only)** come from a source without LLM approval: leave them to a person.", ""]
    heads = {
        "to place": ("Pages to place", "Move each into the head node it belongs to: `brain move <page> nodes/<node>/...`. "
                     "\"Best fit\" is a suggestion from shared words."),
        "to harvest": ("Files to harvest", "For each file, write a source note in the head node it belongs to, "
                       "with `harvested_from: <path>` in its front matter, a link to the file, a summary and "
                       "key values with page references."),
        "new head nodes to fill": ("New head nodes", "Move pages that belong in these head nodes into them."),
    }
    for key, items in tasks.items():
        title, how = heads[key]
        parts += [f"## {title}", "", how, ""] + (items or ["None."]) + [""]
    return "\n".join(parts)


# ------------------------------------------------------------------ AI assistant files


GUIDE_PAGE = """\
---
title: Contents
knowledge_role: navigation
---

What is in the brain: its sections, what each holds, and the Database.
"""

BRAIN_PAGE = """\
---
title: Brain
knowledge_role: navigation
---

The brain's sections.
"""

AGENTS = """\
# Instructions for AI assistants

This folder is a shared brain built with build-a-brain (`brain`). These instructions
apply to any AI assistant (Claude, Copilot, Codex, Gemini, ...). Pages are Markdown in
`vault/`; the brain's settings are in `brain.yml`.

## How the brain is organised

- `vault/nodes/<name>/`: one folder per **head node**. The head nodes and what belongs
  in each are listed under `head_nodes` in `brain.yml`, with a description. Every page
  belongs in one head node, in a sub-folder if that helps.
- `vault/guide/`: a directory of the brain. Its list is written by `brain update`.
- `vault/datasets/`: the Database page (results from connected databases). Leave it.
- `vault/sources/`: files people drop in to be harvested (PDF, Excel, slides). They are
  not pages; each one gets a source note in a head node.
- `vault/inbox/`: pages not yet placed.
- Pages imported from a wiki or repository keep `source` and `source_path` in their front
  matter. `brain update` uses them to keep the page updated wherever it is moved: never
  change or remove them.

## Updating the brain

When asked to update the brain:

1. Run `brain update`. It brings in changes from the sources, refreshes related pages,
   the guide and each head node's page list, and writes `knowledge/tasks.md`.
2. Work through `knowledge/tasks.md`:
   - **Pages to place**: decide which head node each page belongs in, from the head
     nodes' descriptions in `brain.yml` and the page itself ("Best fit" is only a hint),
     and move it with `brain move <page> nodes/<node>/<sub-folder>/`. Never move files
     by hand: `brain move` keeps links and updates working.
   - **Files to harvest**: for each file in `vault/sources/`, write a source note in the
     head node it belongs to. Front matter: `title`, `harvested_from: sources/<file>`.
     Body: a link to the file, a short summary, and key values, each with the page it is
     on. Quote numbers exactly as the file gives them.
   - **New head nodes**: move the pages that belong in a new head node into it.
3. If several pages from the same wiki folder went to the same place, suggest a `place`
   rule for that source in `brain.yml` (for example `place: {"FePt/": nodes/materials/FePt}`)
   so the next new pages there are placed without asking.
4. Run `brain update` again, so the lists and related pages follow the moves.
5. Tell the person what you moved, what you wrote and anything you were unsure of.
   Never run `brain sync`: the person reviews the changes and shares them.

Pages marked **(person only)** in the task list come from a source that is not approved
for AI assistants: leave them for a person.

## Rules

- Never edit between `<!-- brain:... start -->` and `<!-- brain:... end -->`: those
  sections are rewritten by `brain update`.
- Never edit `brain.lock`, or anything in `vault/sources/`.
- Links are written from the vault root, e.g. `[Cormorant](nodes/infrastructure/Cormorant.md)`.
- "Related" lists are suggestions from shared words, not facts. When answering
  questions from the brain, cite the page you read and quote numbers from it.
- When a new wiki or folder is added (`brain add`), its pages arrive in `vault/inbox/`:
  place them into the existing head nodes, or tell the person if they would fit better in
  a new head node (`brain build --configure --head-node "name: description"`).
"""

POINTER = "Follow the instructions in AGENTS.md in this brain's root folder.\n"


def agent_files() -> dict[str, str]:
    return {
        "AGENTS.md": AGENTS,
        "CLAUDE.md": "@AGENTS.md\n",
        ".github/copilot-instructions.md": POINTER,
        "GEMINI.md": POINTER,
    }
