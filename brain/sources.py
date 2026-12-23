"""Import pages from a source (a wiki or repository) into the brain.

A source is something pages come *from*; the brain does not stay tied to it.

- `brain add <url|path>` copies a source's pages into a new vault folder. It never
  touches pages that are already in the brain.
- `brain update [<id>]` brings in what changed in the source since the last import:
  new pages are added (placed by the source's `place` rules, next to the pages beside
  them, or in inbox/; see brain/moves.py); pages nobody edited in the brain are
  refreshed wherever they have been moved; pages edited in the brain are left alone
  and listed. Pages deleted in the brain stay deleted. `--new-only` adds new pages and
  refreshes nothing.

What an import changes in a page, and nothing else:
1. front matter: `title` (from the file name, as GitLab does), `source`, `source_path`;
2. internal links point at the imported copy, as paths from the vault root ending in
   `.md`, so they work in Obsidian and on the site;
3. GitLab's `[[_TOC_]]` marker is removed; `_sidebar.md` is not imported.
The wiki's Home becomes the folder's `index.md`, and a page with a same-named folder
(`Calculations.md` next to `Calculations/`) becomes `Calculations/index.md`, because the
site cannot serve a page and a folder at one address.
"""

from __future__ import annotations

import datetime as dt
import fnmatch
import hashlib
import json
import re
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from brain import moves, upstream
from brain.project import Brain, BrainError, git
from brain.links import find_targets, wiki_path
from brain.pages import content_sha, carry_keys, read_tree, split_front_matter, title_for, unedited

TOC_RE = re.compile(r"^[ \t]*\[\[_TOC_\]\][ \t]*\r?\n?", re.MULTILINE)
FOLDER_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)*")
HOME, README, INDEX, SIDEBAR = "home", "readme", "index", "_sidebar"
# Files other than pages taken from a repository or folder (a wiki keeps all its uploads):
# documents and images, not code.
ASSETS = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".bmp", ".pdf", ".csv", ".tsv",
          ".txt", ".docx", ".xlsx", ".pptx", ".mp4"}


# ------------------------------------------------------------------ fetching


@dataclass
class Snapshot:
    commit: str
    files: dict[str, bytes]


def wiki_urls_for(url: str) -> list[str]:
    """Web address prefixes of a GitLab wiki's pages, from its git URL."""
    m = re.match(r"^(?:git@|ssh://git@)([^:/]+)[:/](.+?)\.wiki(?:\.git)?/?$", url) \
        or re.match(r"^https?://([^/]+)/(.+?)\.wiki(?:\.git)?/?$", url)
    return [f"https://{m.group(1)}/{m.group(2)}/-/wikis/"] if m else []


def default_id(url: str) -> str:
    name = re.split(r"[/\\:]", url.rstrip("/\\"))[-1]
    name = re.sub(r"\.git$", "", name)
    name = re.sub(r"\.wiki$", "-wiki", name)
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "source"


def default_folder(url: str) -> str:
    name = re.split(r"[/\\:]", url.rstrip("/\\"))[-1]
    if Path(url).expanduser().is_file():
        name = Path(name).stem
    name = re.sub(r"(\.wiki)?(\.git)?$", "", name)
    return re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.") or "source"


def _cache(brain: Brain, source: dict) -> Path:
    return brain.cache / "sources" / source["id"]


def _is_repository(source: dict) -> bool:
    local = Path(str(source["url"])).expanduser()
    return not local.is_file() and (not local.is_dir() or _is_git(local))


def download(brain: Brain, source: dict) -> None:
    """Bring the copy of a source's repository in .brain/ up to date."""
    url, cache = str(source["url"]), _cache(brain, source)
    local = Path(url).expanduser()
    if not (cache / "HEAD").is_file():
        cache.parent.mkdir(parents=True, exist_ok=True)
        git(cache.parent, "clone", "--bare", "--quiet", str(local.resolve()) if local.is_dir() else url,
            cache.name, check=True)
    else:
        git(cache, "fetch", "--quiet", "--prune", "origin", "+refs/heads/*:refs/heads/*", check=True)


def _newest(brain: Brain, source: dict) -> str:
    return git(_cache(brain, source), "rev-parse", "-q", "--verify",
               f"{source.get('branch') or 'HEAD'}^{{commit}}").stdout.strip()


def download_all(brain: Brain, ids: list[str]) -> dict[str, BrainError | str]:
    """`download` for several sources at the same time: nearly all of it is waiting for the
    server. Source id -> its newest commit ("" without the branch asked for), or what went wrong."""
    wanted = {s["id"]: s for s in brain.sources() if s["id"] in ids and s.get("url") and _is_repository(s)}

    def one(source: dict) -> BrainError | str:
        try:
            download(brain, source)
        except BrainError as exc:
            return exc
        return _newest(brain, source)
    if not wanted:
        return {}
    with ThreadPoolExecutor(max_workers=min(8, len(wanted))) as pool:
        return dict(zip(wanted, pool.map(one, wanted.values())))


def fetch(brain: Brain, source: dict, *, downloaded: str | None = None, have: str | None = None) -> Snapshot:
    """The source's files at its newest commit (a git URL or folder), or as they are now
    (a folder that is not a git repository). `downloaded`: what `download_all` just found. At the
    commit `have`, the files are not read: the brain has them."""
    url = str(source["url"])
    local = Path(url).expanduser()
    if local.is_file():
        data = local.read_bytes()
        return Snapshot(f"file-{hashlib.sha1(data).hexdigest()[:12]}", {local.name: data})
    if local.is_dir() and not _is_git(local):
        started, listing = time.time_ns(), _listing(local, source)
        note = brain.cache / "folders" / f"{source['id']}.json"
        if have and have == _as_noted(note, listing):
            return Snapshot(have, {})
        files = {p.relative_to(local).as_posix(): p.read_bytes()
                 for p in sorted(local.rglob("*")) if p.is_file()}
        files = _subfolder(files, source)
        digest = hashlib.sha1(b"".join(k.encode() + v for k, v in files.items())).hexdigest()
        commit = f"folder-{digest[:12]}"
        # a file written this moment could change again without its time changing
        if all(started - when > 3_000_000_000 for _name, _size, when in listing[1:]):
            note.parent.mkdir(parents=True, exist_ok=True)
            note.write_text(json.dumps({"files": listing, "commit": commit}), encoding="utf-8")
        return Snapshot(commit, files)

    cache = _cache(brain, source)
    if downloaded is None:
        download(brain, source)
        downloaded = _newest(brain, source)
    ref, commit = source.get("branch") or "HEAD", downloaded
    if not commit:
        raise BrainError(f"{source['id']}: branch {ref} not found in {url}")
    if commit == have:
        return Snapshot(commit, {})
    files = read_tree(cache, commit)
    if files is None:
        raise BrainError(f"{source['id']}: could not read the files of {url}")
    return Snapshot(commit, _subfolder(files, source))


def _listing(folder: Path, source: dict) -> list:
    """What a folder holds, without opening a file: the source's `path`, then every file's
    name, size and time."""
    out = []
    for p in folder.rglob("*"):
        if p.is_file():
            st = p.stat()
            out.append([p.relative_to(folder).as_posix(), st.st_size, st.st_mtime_ns])
    return [[str(folder), str(source.get("path") or ""), 0], *sorted(out)]


def _as_noted(note: Path, listing: list) -> str | None:
    """The version noted when the folder last looked exactly like this, or None."""
    try:
        held = json.loads(note.read_text(encoding="utf-8"))
        return held["commit"] if held["files"] == listing else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _subfolder(files: dict[str, bytes], source: dict) -> dict[str, bytes]:
    """Only the files under the source's `path` (e.g. docs), relative to it."""
    sub = str(source.get("path") or "").strip("/")
    if sub in ("", "."):
        return files
    out = {k[len(sub) + 1:]: v for k, v in files.items() if k.startswith(sub + "/")}
    if not out:
        raise BrainError(f"{source['id']}: no files under `{sub}` in {source['url']}")
    return out


def _is_git(path: Path) -> bool:
    return (path / ".git").exists() or (path / "HEAD").is_file()


# ------------------------------------------------------------------ converting


@dataclass
class Plan:
    files: dict[str, bytes] = field(default_factory=dict)   # vault-relative path -> bytes
    origin: dict[str, str] = field(default_factory=dict)    # vault-relative path -> source path
    broken: list[str] = field(default_factory=list)


def web_url(source: dict, origin: str) -> str | None:
    """The address of a source's page on its website: a wiki page, or a file in a GitHub or
    GitLab repository (on the source's branch). None for a local folder."""
    urls = [str(u) for u in source.get("wiki_urls") or []]
    if urls:
        return urls[0].rstrip("/") + "/" + re.sub(r"\.md$", "", origin, flags=re.I)
    sub = str(source.get("path") or "").strip("/")
    return repo_url(source, f"{sub}/{origin}" if sub and sub != "." else origin)


def repo_url(source: dict, path: str, kind: str = "blob") -> str | None:
    """The address of a file (`blob`) or folder (`tree`) in a source's GitHub or GitLab
    repository. For a clone on this computer, the repository it was cloned from."""
    url = str(source.get("url") or "")
    local = Path(url).expanduser()
    if local.exists():
        url = git(local, "remote", "get-url", "origin").stdout.strip() if local.is_dir() and _is_git(local) else ""
    # a user name or token in the address is left out: the link is published
    m = re.match(r"^(?:https?://(?:[^/@]+@)?([^/:]+)(?::\d+)?/|ssh://(?:[^/@]+@)?([^/:]+)(?::\d+)?/|git@([^/:]+):)"
                 r"(.+?)(?:\.git)?/?$", url)
    if not m:
        return None
    host = m.group(1) or m.group(2) or m.group(3)
    kind = kind if "github" in host else f"-/{kind}"
    return f"https://{host}/{m.group(4)}/{kind}/{source.get('branch') or 'HEAD'}/{path}"


def plan_import(snapshot: Snapshot, source: dict) -> Plan:
    folder = source["folder"]
    label = source.get("label") or folder
    urls = [str(u) for u in source.get("wiki_urls") or []]
    keep_all = bool(urls)  # a wiki: keep every upload
    plan = Plan()
    pages: dict[str, str] = {}   # lower-case key -> key (without .md)
    assets: dict[str, str] = {}  # lower-case path -> path
    excluded = excluder(source.get("exclude"))
    left_out: dict[str, str] = {}  # pages not imported: links to them go to the source's website
    for rel in snapshot.files:
        if any(part.startswith(".") for part in rel.split("/")):
            continue
        if excluded(rel):
            if rel.lower().endswith(".md") and web_url(source, rel):
                left_out[rel[:-3].lower()] = web_url(source, rel)
            continue
        if rel.lower().endswith(".md"):
            pages[rel[:-3].lower()] = rel[:-3]
        elif keep_all or Path(rel).suffix.lower() in ASSETS:
            assets[rel.lower()] = rel
    keys = [k for k in pages.values() if k.lower() != SIDEBAR]
    lower = {k.lower() for k in keys}
    home = next((h for h in (HOME, README, INDEX) if h in lower), None)
    prefixes = {k.lower().rsplit("/", 1)[0] for k in keys if "/" in k}
    prefixes |= {p.rsplit("/", i)[0] for p in prefixes for i in range(1, p.count("/") + 1)}
    folder_pages = {k for k in keys if k.lower() in prefixes}

    def page_path(key: str) -> str:
        if key.lower() == home:
            return f"{folder}/index.md"
        if key in folder_pages:
            return f"{folder}/{key}/index.md"
        return f"{folder}/{key}.md"

    for rel in assets.values():
        plan.files[f"{folder}/{rel}"] = snapshot.files[rel]
        plan.origin[f"{folder}/{rel}"] = rel
    for key in sorted(keys):
        text = snapshot.files[f"{key}.md"].decode("utf-8-sig", errors="replace").replace("\r\n", "\n")
        existing, body = split_front_matter(text)
        body = TOC_RE.sub("", body)
        body = _rewrite_links(key, body, urls, pages, assets, page_path, folder, plan, left_out)
        body = _inline_linked_svgs(body, snapshot, urls, pages, assets, page_path, folder, plan)
        title = label if key.lower() == home else title_for(key, label)
        front = {**existing, "title": existing.get("title") or title,
                 "source": source["id"], "source_path": f"{key}.md"}
        head = yaml.safe_dump(front, sort_keys=False, allow_unicode=True, width=1000)
        out = page_path(key)
        plan.files[out] = f"---\n{head}---\n\n{body.lstrip(chr(10))}".encode("utf-8")
        plan.origin[out] = f"{key}.md"
    if home is None:
        plan.files[f"{folder}/index.md"] = _folder_page(source, label, keys, assets, page_path)
        plan.origin[f"{folder}/index.md"] = "(folder page written by brain)"
    return plan


def excluder(patterns):
    """A test for paths in the source (e.g. "Notes/Draft.md") that `exclude` leaves out.

    "Page" leaves out Page.md; "Folder/" leaves out everything in Folder (a page named like
    the folder, Folder.md, stays unless listed too); patterns with * ? [ ] match page
    names (without .md) and file paths. Case does not matter, and spaces and hyphens are
    the same, as in GitLab wikis."""
    pats = [str(p).strip().lower().replace(" ", "-") for p in patterns or [] if str(p).strip()]
    if not pats:
        return lambda rel: False

    def test(rel: str) -> bool:
        path = rel.lower().replace(" ", "-")
        name = path[:-3] if path.endswith(".md") else path
        for p in pats:
            if p.endswith("/"):
                if path.startswith(p):
                    return True
            elif fnmatch.fnmatchcase(name, p) or fnmatch.fnmatchcase(path, p):
                return True
        return False
    return test


IMAGE_LINE_RE = re.compile(r"^[ \t]*!\[([^\]]*)\]\(<?([^)<>\s]+\.svg)>?\)[ \t]*$", re.MULTILINE | re.IGNORECASE)
SVG_HREF_RE = re.compile(r'(<a\b[^>]*?\bhref=")([^"]+)(")')


def _inline_linked_svgs(body, snapshot, urls, pages, assets, page_path, folder, plan) -> str:
    """A page line showing an SVG image whose drawing has links (<a href>) gets the SVG
    itself, so its boxes can be clicked on the site (an <img> cannot be). Links in the SVG
    are relative to the SVG file, as when it is opened on its own, and are rewritten to the
    imported pages. The inlined <svg> gets data-brain-inline, so its CSS can leave colours
    to the site's theme (e.g. svg:not([data-brain-inline]) { --light: ... })."""
    by_vault = {f"{folder}/{rel}": rel for rel in assets.values()}

    def inline(m):
        rel = by_vault.get(m.group(2))
        data = snapshot.files.get(rel) if rel else None
        if not data or b"<a " not in data:
            return m.group(0)
        svg = data.decode("utf-8", errors="replace").replace("\r\n", "\n")
        svg = re.sub(r"<\?xml[^>]*\?>|<!DOCTYPE[^>]*>|<!--.*?-->", "", svg, flags=re.S).strip()
        svg_dir = rel.rsplit("/", 1)[0] if "/" in rel else ""

        def href(h):
            resolved = wiki_path(h.group(2), svg_dir, urls)
            if resolved is None:
                return h.group(0)
            candidates, anchor = resolved
            for cand in candidates:
                if cand.lower() in pages:
                    return h.group(1) + page_path(pages[cand.lower()]) + anchor + h.group(3)
                if cand.lower() in assets:
                    return h.group(1) + f"{folder}/{assets[cand.lower()]}" + anchor + h.group(3)
            plan.broken.append(f"{rel}: {h.group(2)}")
            return h.group(0)
        svg = SVG_HREF_RE.sub(href, svg)
        svg = re.sub(r"<svg\b", "<svg data-brain-inline", svg, count=1)
        # One HTML block: Markdown ends it at a blank line.
        return re.sub(r"\n[ \t]*\n+", "\n", svg)
    return IMAGE_LINE_RE.sub(inline, body)


def _link_line(text: str, target: str) -> str:
    if re.search(r"[\s()<>]", target):
        target = f"<{target}>"
    return f"- [{text}]({target})"


def _folder_page(source, label, keys, assets, page_path) -> bytes:
    """A folder page for a source without a Home or README, listing what it holds, so
    attachments such as PDFs can be reached from the site."""
    where = f"`{source['url']}`" + (f" (`{source['path']}`)" if source.get("path") else "")
    lines = [f"Imported from {where}."]
    if keys:
        lines += ["", "## Pages", ""]
        lines += [_link_line(title_for(k, label), page_path(k)) for k in sorted(keys, key=str.lower)]
    if assets:
        lines += ["", "## Files", ""]
        lines += [_link_line(r, f"{source['folder']}/{r}") for r in sorted(assets.values(), key=str.lower)]
    head = yaml.safe_dump({"title": label, "source": source["id"]}, sort_keys=False, allow_unicode=True)
    return (f"---\n{head}---\n\n" + "\n".join(lines) + "\n").encode("utf-8")


def _rewrite_links(key, body, urls, pages, assets, page_path, folder, plan, left_out=None) -> str:
    page_dir = key.rsplit("/", 1)[0] if "/" in key else ""
    replacements = []
    for t in find_targets(body):
        resolved = wiki_path(t.dest, page_dir, urls)
        if resolved is None:
            continue
        candidates, anchor = resolved
        new = None
        for cand in candidates:
            if cand.lower() in pages:
                new = page_path(pages[cand.lower()])
                break
            if cand.lower() in assets:
                new = f"{folder}/{assets[cand.lower()]}"
                break
        if new is None:
            web = next((left_out[c.lower()] for c in candidates if c.lower() in (left_out or {})), None)
            if web:  # a page left out of the brain (`exclude`): its page on the source's website
                replacements.append((t, web + anchor))
                continue
            plan.broken.append(f"{key}: {t.dest}")
            continue
        new += anchor
        replacements.append((t, f"<{new}>" if re.search(r"[\s()<>]", new) else new))
    for t, new in reversed(replacements):
        start, end = t.start, t.end
        if start > 0 and body[start - 1] == "<" and end < len(body) and body[end] == ">":
            start, end = start - 1, end + 1  # the destination was already in <...>
        body = body[:start] + new + body[end:]
    return body


# ------------------------------------------------------------------ add / update


def short(version: str) -> str:
    """A version to show: a git commit's first 7 characters; a folder or file's whole id
    (folder-<hash>, file-<hash>), since its start is the same every time."""
    return version if version.startswith(("folder-", "file-")) else version[:7]


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _record(origin: str, written: bytes, planned: bytes) -> dict:
    """brain.lock's entry for an imported file: `sha` of what was written, as `unedited` compares
    it (the page's `nodes` left out), and `src`, the source's version, when that differs."""
    record = {"from": origin, "sha": content_sha(written)}
    if record["sha"] != sha(planned):
        record["src"] = sha(planned)
    return record


def add(brain: Brain, url: str, *, sid: str | None = None, folder: str | None = None,
        label: str | None = None, branch: str | None = None, wiki_urls: list[str] | None = None,
        path: str | None = None, docs_first: bool = False, exclude: list[str] | None = None,
        link: bool = True, dry_run: bool = False, node: str | None = None, mirror: bool = False,
        place: dict | None = None) -> str:
    """Import a source into a new vault folder. With docs_first (applications), a
    repository that has a docs/ folder is imported from there unless `path` is given;
    path "." imports the whole repository. With link, the new folder is linked from its
    parent folder's page, or from the home page for a top-level folder."""
    sid = sid or default_id(url)
    from brain import flat
    if flat.is_flat(brain):
        return _add_flat(brain, url, sid=sid, folder=folder, label=label, branch=branch,
                         wiki_urls=wiki_urls, path=path, docs_first=docs_first, exclude=exclude,
                         dry_run=dry_run, node=node, mirror=mirror, place=place)
    if node:
        from brain import structure
        if node not in {n["name"] for n in structure.head_nodes(brain)}:
            raise BrainError(f"no head node `{node}` in brain.yml (add it with `brain build --configure "
                             f"--head-node \"{node}: description\"`)")
        folder, link = folder or f"nodes/{node}/{default_folder(url)}", False
    if not folder and brain.config.get("head_nodes"):
        # A brain with head nodes: new pages wait in the inbox to be placed in them.
        folder, link = f"inbox/{default_folder(url)}", False
    folder = folder or default_folder(url)
    if brain.source(sid):
        raise BrainError(f"a source with id `{sid}` is already in the brain; "
                         f"use `brain update {sid}` to bring in its changes")
    if not FOLDER_RE.fullmatch(folder):
        raise BrainError(f"folder `{folder}` must be folder names (letters, digits, . _ -) "
                         f"separated by /")
    target = brain.vault / folder
    if target.exists() and any(target.iterdir()):
        raise BrainError(f"vault/{folder}/ already exists, and `brain add` never changes existing "
                         f"pages; choose another folder with --folder")
    local = Path(url).expanduser()
    if local.is_file():
        url_saved, remote = str(local.resolve()), ""
    elif local.is_dir():
        url_saved = str(local.resolve())
        remote = git(local, "remote", "get-url", "origin").stdout.strip() if _is_git(local) else ""
    else:
        url_saved, remote = url, url
    source = {"id": sid, "url": url_saved, "folder": folder, "label": label or folder}
    if branch:
        source["branch"] = branch
    if path:
        source["path"] = path.strip("/")
    if exclude:
        source["exclude"] = list(exclude)
    if node:
        source["node"] = node
    if mirror:
        source["mirror"] = True
    urls = wiki_urls or wiki_urls_for(remote) or wiki_urls_for(url)
    if urls:
        source["wiki_urls"] = urls
    snapshot = fetch(brain, source)
    if docs_first and not path and any(k.startswith("docs/") and k.endswith(".md") for k in snapshot.files):
        source["path"] = "docs"  # software: its documentation, not the whole repository
        snapshot = Snapshot(snapshot.commit, _subfolder(snapshot.files, source))
    plan = plan_import(snapshot, source)
    pages = sum(p.endswith(".md") for p in plan.files)
    summary = (f"{sid}: {pages} pages and {len(plan.files) - pages} files from {url} "
               f"@ {short(snapshot.commit)} into vault/{folder}/")
    if dry_run:
        return summary + " (dry run, nothing written)"
    for rel, data in plan.files.items():
        _write(brain.vault / rel, data)
    brain.config.setdefault("sources", []).append(source)
    brain.lock.setdefault("sources", {})[sid] = {
        "commit": snapshot.commit, "imported": dt.date.today().isoformat(),
        "files": {rel: _record(plan.origin[rel], data, data) for rel, data in plan.files.items()},
    }
    brain.save_config()
    brain.save_lock()
    note = f"; {len(plan.broken)} links in the source point nowhere" if plan.broken else ""
    linked = link_from_parent(brain, folder, source["label"]) if link else None
    if folder.startswith("inbox/"):
        note += ("; its pages wait in the inbox: ask your AI assistant to update the brain "
                 "(AGENTS.md), or place them with `brain move`")
    return summary + note + (f"; linked from {linked}" if linked else "")


def _source_record(brain: Brain, url: str, sid: str, folder: str, label, branch, path, exclude, node,
                   mirror, wiki_urls) -> tuple[dict, str]:
    local = Path(url).expanduser()
    if local.is_file():
        url_saved, remote = str(local.resolve()), ""
    elif local.is_dir():
        url_saved = str(local.resolve())
        remote = git(local, "remote", "get-url", "origin").stdout.strip() if _is_git(local) else ""
    else:
        url_saved, remote = url, url
    source = {"id": sid, "url": url_saved, "folder": folder, "label": label or folder}
    if branch:
        source["branch"] = branch
    if path:
        source["path"] = path.strip("/")
    if exclude:
        source["exclude"] = list(exclude)
    if node:
        source["node"] = node
    if mirror:
        source["mirror"] = True
    urls = wiki_urls or wiki_urls_for(remote) or wiki_urls_for(url)
    if urls:
        source["wiki_urls"] = urls
    return source, remote


def _add_flat(brain: Brain, url: str, *, sid, folder, label, branch, wiki_urls, path, docs_first,
              exclude, dry_run, node, mirror, place=None) -> str:
    """`brain add` in a flat brain: pages go into vault/brain/, files into vault/raw/,
    with the nodes the source's `node` gives them (or none: loose pages are fine).
    `folder` only names the source (its pages' place before they were flattened)."""
    from brain import flat
    if node:
        from brain import structure
        known = {n["name"] for n in structure.head_nodes(brain)}
        if node not in known and not (brain.vault / flat.node_path(node)).is_file():
            raise BrainError(f"no node `{node}`: a head node in brain.yml, or a page vault/brain/{node}.md "
                             f"with `node: true`")
    folder = folder or default_folder(url)
    if not FOLDER_RE.fullmatch(folder):
        raise BrainError(f"folder `{folder}` must be folder names (letters, digits, . _ -) separated by /")
    if brain.source(sid):
        raise BrainError(f"a source with id `{sid}` is already in the brain; "
                         f"use `brain update {sid}` to bring in its changes")
    source, _remote = _source_record(brain, url, sid, folder, label, branch, path, exclude, node, mirror, wiki_urls)
    if place:
        source["place"] = dict(place)
    snapshot = fetch(brain, source)
    if docs_first and not path and any(k.startswith("docs/") and k.endswith(".md") for k in snapshot.files):
        source["path"] = "docs"
        snapshot = Snapshot(snapshot.commit, _subfolder(snapshot.files, source))
    plan = plan_import(snapshot, source)
    names = flat.Names(moves._files(brain))
    dest, nodes_for = {}, {}
    for planned in sorted(plan.files, key=lambda p: (not p.endswith(".md"), p)):
        d, _why, nodes = flat.place_new(brain, source, planned, plan.origin[planned], {}, names,
                                         plan.files[planned])
        dest[planned], nodes_for[planned] = d, nodes
    pages = sum(p.endswith(".md") for p in plan.files)
    summary = (f"{sid}: {pages} pages and {len(plan.files) - pages} files from {url} "
               f"@ {short(snapshot.commit)} into vault/{flat.BRAIN}/ and vault/{flat.FILES}/")
    if dry_run:
        return summary + " (dry run, nothing written)"
    records = {}
    for planned, data in plan.files.items():
        out = flat.with_nodes(_remapped(data, planned, dest), nodes_for[planned])
        _write(brain.vault / dest[planned], out)
        records[dest[planned]] = _record(plan.origin[planned], out, data)
    brain.config.setdefault("sources", []).append(source)
    brain.lock.setdefault("sources", {})[sid] = {
        "commit": snapshot.commit, "imported": dt.date.today().isoformat(), "files": records}
    flat.remember_placed(brain, {dest[p]: nodes_for[p] for p in plan.files if p.endswith(".md")})
    brain.save_config()
    brain.save_lock()
    loose = sum(1 for p in plan.files if p.endswith(".md") and not nodes_for[p])
    note = f"; {len(plan.broken)} links in the source point nowhere" if plan.broken else ""
    if loose:
        note += (f"; {loose} pages are in no node yet: `brain update` suggests nodes, or ask your AI "
                 "assistant to update the brain")
    return summary + note


HOME_ROW_RE = re.compile(r"^\| \[(?:Datasets|Database)\]\([\w.-]+/index\.md\) \|.*$", re.MULTILINE)


def link_from_parent(brain: Brain, folder: str, label: str) -> str | None:
    """Link vault/<folder>/ from its parent folder's page (created if missing), or, for a
    top-level folder, from the home page: a row in its "What is here" table, else a list
    line. Adds only; a page that already links there is left alone. Returns the page."""
    target = f"{folder}/index.md"
    if not (brain.vault / target).exists():
        return None
    parent = folder.rsplit("/", 1)[0] if "/" in folder else ""
    page = brain.vault / (f"{parent}/index.md" if parent else "index.md")
    if not page.exists():
        page.parent.mkdir(parents=True, exist_ok=True)
        title = parent.rsplit("/", 1)[-1].replace("-", " ").replace("_", " ").capitalize()
        page.write_text(f"---\ntitle: {title}\n---\n", encoding="utf-8", newline="\n")
    text = page.read_text(encoding="utf-8")
    if f"]({target})" in text or f"](<{target}>)" in text:
        return None
    dest = f"<{target}>" if re.search(r"[\s()<>]", target) else target
    row = HOME_ROW_RE.search(text) if not parent else None
    if row:
        text = text[:row.start()] + f"| [{label}]({dest}) | Imported with `brain add` |\n" + text[row.start():]
    else:
        last = text.rstrip("\n").rsplit("\n", 1)[-1]
        gap = "\n" if last.startswith("- ") or last.startswith("---") else "\n\n"
        text = text.rstrip("\n") + gap + f"- [{label}]({dest})\n"
    page.write_text(text, encoding="utf-8", newline="\n")
    return page.relative_to(brain.root).as_posix()


@dataclass
class UpdateReport:
    sid: str
    old: str = ""
    new: str = ""
    added: list[str] = field(default_factory=list)
    refreshed: list[str] = field(default_factory=list)
    kept_edited: list[str] = field(default_factory=list)    # changed in both: brain's copy kept
    skipped_removed: list[str] = field(default_factory=list)  # deleted in the brain
    skipped_exists: list[str] = field(default_factory=list)   # a brain page already has that path
    gone_upstream: list[str] = field(default_factory=list)    # deleted in the source; kept here
    placed: list[str] = field(default_factory=list)   # new pages not in their usual place, and why
    inbox: list[str] = field(default_factory=list)    # new pages waiting in inbox/ to be placed
    found_moved: list[str] = field(default_factory=list)  # pages moved by hand, found again
    renamed: list[str] = field(default_factory=list)      # renamed in the source, followed
    removed: list[str] = field(default_factory=list)      # mirror: deleted in the source, removed
    excluded: list[str] = field(default_factory=list)     # now under `exclude`: removed from the brain
    kept_excluded: list[str] = field(default_factory=list)  # now under `exclude`, but edited here: kept
    kept_node: list[str] = field(default_factory=list)    # a node's page: never overwritten by its source

    def lines(self) -> list[str]:
        if self.old == self.new and not (self.added or self.refreshed or self.found_moved or self.renamed or self.removed
                                         or self.excluded or self.kept_excluded):
            return [f"{self.sid}: up to date ({short(self.new)})"]
        out = [f"{self.sid}: {short(self.old)} -> {short(self.new)}"]
        for title, items in (("added", self.added), ("refreshed", self.refreshed),
                             ("placed by rule or next to the pages beside them", self.placed),
                             ("new pages in inbox/, to place with `brain move`", self.inbox),
                             ("moved in the brain by hand, found by their front matter", self.found_moved),
                             ("renamed in the source: the brain's copy follows", self.renamed),
                             ("deleted in the source and removed (mirror)", self.removed),
                             ("now under `exclude`: removed (links to them go to the source's website)",
                              self.excluded),
                             ("now under `exclude` but edited in the brain: kept", self.kept_excluded),
                             ("changed in the source but a node's page here: kept as the brain's own",
                              self.kept_node),
                             ("changed in the source but edited in the brain (brain's copy kept)",
                              self.kept_edited),
                             ("changed in the source but deleted in the brain (not restored)",
                              self.skipped_removed),
                             ("new in the source but the path is taken in the brain (not written)",
                              self.skipped_exists),
                             ("deleted in the source: kept, listed in the task list (`brain prune` removes the "
                              "unedited, unlinked ones)", [] if self.removed else self.gone_upstream)):
            if items:
                out.append(f"  {title}: {len(items)}")
                out += [f"    {i}" for i in items[:20]] + ([f"    ... {len(items) - 20} more"]
                                                           if len(items) > 20 else [])
        return out


def update(brain: Brain, sid: str, *, new_only: bool = False, dry_run: bool = False,
           downloaded: str | None = None) -> UpdateReport:
    """Pages are found by where they came from (their record in brain.lock, or their
    front matter), not by where the import first put them, so pages moved in the brain
    keep receiving the source's changes. A record holds the page's origin (`from`), the
    hash of what was written (`sha`, to tell if it was edited here) and, once the page
    has been moved, the hash of the source's version (`src`, to tell if the source
    changed). Renames in the source are followed; deletions are marked `gone` (or, with
    `mirror: true`, removed). See brain/upstream.py."""
    source = brain.source(sid)
    if source is None:
        raise BrainError(f"no source `{sid}` in brain.yml (see `brain status`)")
    mirror = bool(source.get("mirror"))
    state = brain.lock.setdefault("sources", {}).setdefault(sid, {"commit": "", "files": {}})
    files = state.setdefault("files", {})
    report = UpdateReport(sid, state.get("commit", ""))
    if dry_run:
        files = {k: dict(v) for k, v in files.items()}  # adoptions below are not saved
    report.found_moved = moves.adopt_moved(brain, sid, files)
    exclude_now = sorted(str(e) for e in source.get("exclude") or [])
    # `mirror` turned on since: what was kept because it was edited here follows the source now
    same_rules = state.get("exclude") == exclude_now and (not mirror or state.get("mirror"))
    snapshot = fetch(brain, source, downloaded=downloaded, have=state.get("commit") if same_rules else None)
    report.new = snapshot.commit
    if snapshot.commit == state.get("commit") and same_rules:
        if report.found_moved and not dry_run:
            brain.save_lock()
        return report
    plan = plan_import(snapshot, source)
    where = {rec.get("from"): rel for rel, rec in files.items()}  # origin -> current path
    excluded = excluder(source.get("exclude"))
    planned_origins = set(plan.origin.values())

    # Renamed in the source: the brain's copy becomes the renamed page (no duplicate).
    new_by_origin = {o: p for p, o in plan.origin.items() if o not in where}
    renames = {a: b for a, b in upstream.git_renames(brain, source, state.get("commit", ""), snapshot.commit).items()
               if a in where and b in new_by_origin}
    leftover = [rel for rel, rec in files.items()
                if rec.get("from") not in planned_origins and rec.get("from") not in renames]
    for a, b in upstream.content_renames(brain, files, leftover, {p: plan.files[p] for p in new_by_origin.values()},
                                         plan.origin).items():
        if b not in renames.values():
            renames[a] = b
    rename_moves: dict[str, str] = {}
    for old, new in renames.items():
        rel = where.pop(old)
        files[rel]["from"] = new
        files[rel].pop("gone", None)
        where[new] = rel
        report.renamed.append(f"{rel}: {old} -> {new}")
        planned_new = new_by_origin[new]
        # Still where it was imported: it takes the new name too.
        if rel.startswith(source["folder"] + "/") and rel != planned_new and not (brain.vault / planned_new).exists():
            rename_moves[rel] = planned_new

    # Where every planned file is (or will be) in the brain; links are pointed there.
    from brain import flat
    flat_brain = flat.is_flat(brain)
    names = flat.Names(moves._files(brain)) if flat_brain else None
    new_nodes: dict[str, list[str]] = {}
    current: dict[str, str] = {}
    new_files: list[tuple[str, str]] = []  # (planned, destination)
    for planned, origin in sorted(plan.origin.items(), key=lambda po: (not po[0].endswith(".md"), po[0])):
        if origin in where:
            current[planned] = where[origin]
        elif flat_brain:
            dest, why, nodes = flat.place_new(brain, source, planned, origin, files, names, plan.files[planned])
            current[planned], new_nodes[planned] = dest, nodes
            new_files.append((planned, dest))
            if why not in ("file", "loose"):
                report.placed.append(f"{dest} ({why}: {', '.join(nodes)})")
        else:
            dest, why = moves.placement(brain, source, planned, origin, plan.origin, files)
            current[planned] = dest
            new_files.append((planned, dest))
            if why == "inbox":
                report.inbox.append(dest)
            elif dest != planned:
                report.placed.append(f"{dest} ({why})")
    remap = {p: c for p, c in current.items() if p != c}

    writes: dict[str, tuple[bytes, str]] = {}  # destination -> (bytes, planned)
    for planned, dest in new_files:
        if (brain.vault / dest).exists():
            report.skipped_exists.append(dest)
        else:
            data = _remapped(plan.files[planned], planned, remap)
            writes[dest] = (flat.with_nodes(data, new_nodes.get(planned, [])), planned)
            report.added.append(dest)
    for planned, data in plan.files.items():
        origin = plan.origin[planned]
        if origin not in where:
            continue
        rel = where[origin]
        record = files[rel]
        if sha(data) == record.get("src", record["sha"]):
            continue  # unchanged in the source
        if new_only:
            continue
        path = brain.vault / rel
        if not path.exists():
            report.skipped_removed.append(rel)
        elif rel.endswith(".md") and split_front_matter(path.read_text(encoding="utf-8", errors="replace"))[0].get("node") is True:
            report.kept_node.append(rel)   # a node's page is the brain's: its description stays
        elif not unedited(path.read_bytes(), record["sha"]) and not mirror:
            report.kept_edited.append(rel)
        else:
            new = _remapped(data, planned, remap)
            if rel.endswith(".md"):
                new = carry_keys(path.read_bytes(), new)  # the page's nodes stay
            writes[rel] = (new, planned)
            report.refreshed.append(rel)
    report.gone_upstream = sorted(rel for rel, rec in files.items()
                                  if rec.get("from") not in planned_origins
                                  and not excluded(rec.get("from", "")))
    if mirror:
        report.removed = [rel for rel in report.gone_upstream if (brain.vault / rel).exists()]
    # Pages now under `exclude`: removed unless edited here (then kept, as the brain's own).
    for rel, rec in sorted(files.items()):
        if excluded(rec.get("from", "")) and (brain.vault / rel).exists():
            if unedited((brain.vault / rel).read_bytes(), rec.get("sha", "")) or not rel.endswith(".md"):
                report.excluded.append(rel)
            else:
                report.kept_excluded.append(rel)
    if dry_run:
        return report
    if flat_brain:
        flat.remember_placed(brain, {current[p]: n for p, n in new_nodes.items()
                                     if current[p] in writes and p.endswith(".md")})
    for rel, (data, planned) in writes.items():
        _write(brain.vault / rel, data)
        files[rel] = _record(plan.origin[planned], data, plan.files[planned])
    gone = set(report.gone_upstream)
    for rel, rec in list(files.items()):
        if rel in gone:
            if mirror and rel in report.removed:
                (brain.vault / rel).unlink(missing_ok=True)
                files.pop(rel)
            else:
                rec["gone"] = True
        else:
            rec.pop("gone", None)
    if report.excluded:
        _remove_excluded(brain, source, files, report.excluded)
    for rel in report.kept_excluded:
        files.pop(rel, None)   # the brain's own page now: no longer updated from the source
    if not new_only:
        state["commit"] = snapshot.commit
        state["imported"] = dt.date.today().isoformat()
        state["exclude"] = exclude_now
        if mirror:
            state["mirror"] = True
        else:
            state.pop("mirror", None)
    brain.save_lock()
    if rename_moves:
        moves.apply_moves(brain, rename_moves)
    return report


def _remove_excluded(brain: Brain, source: dict, files: dict, removed: list[str]) -> None:
    """Delete pages now under `exclude`; links to them in other pages go to their page on
    the source's website (or stay as they are, for a local source), and reviewed
    connections to them are dropped."""
    import json
    urls = {rel: web_url(source, files[rel].get("from", "")) for rel in removed}
    for rel in removed:
        (brain.vault / rel).unlink(missing_ok=True)
        files.pop(rel, None)
    moves.retarget_links(brain, {rel: u for rel, u in urls.items() if u})
    path = brain.root / "knowledge" / "relationships.json"
    if path.is_file():
        rel_data = json.loads(path.read_text(encoding="utf-8"))
        kept = [r for r in rel_data if r.get("source") not in urls and r.get("target") not in urls]
        if len(kept) != len(rel_data):
            path.write_text(json.dumps(kept, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def _remapped(data: bytes, planned: str, remap: dict[str, str]) -> bytes:
    """A page's links pointed at where the pages it links to are now in the brain."""
    if not remap or not planned.endswith(".md"):
        return data
    text = data.decode("utf-8")
    new = moves.remap_links(text, remap)
    return new.encode("utf-8") if new != text else data


def remove(brain: Brain, sid: str) -> str:
    """Forget a source. Its pages stay in the brain: they are the brain's now."""
    if brain.source(sid) is None:
        raise BrainError(f"no source `{sid}` in brain.yml")
    brain.config["sources"] = [s for s in brain.sources() if s.get("id") != sid]
    brain.lock.get("sources", {}).pop(sid, None)
    brain.save_config()
    brain.save_lock()
    shutil.rmtree(brain.cache / "sources" / sid, ignore_errors=True)
    return f"{sid} removed from the sources; its pages stay in the vault"


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
