"""`brain merge`: join two brains into one.

    brain merge brain-1 brain-2 brain-1        brain 2 goes into brain 1
    brain merge brain-1 brain-2 new-brain      both go into a new brain (made here)
    brain merge brain-1 brain-2 new-brain.yml  the same, with its settings in a recipe

A brain is a folder or a git URL. A URL is cloned to a temporary folder and only read,
unless it is the host: then it is cloned here, and `brain sync` in that clone shares the
merge. The host is one of the two brains, or a new one. A new host is made as `brain build` makes
one: its name (or a recipe with name, title, site, gitlab_group, head_nodes, paths), and a
new repository if `brain config` has a GitLab address and group. A brain that is not the
host is only read, never changed. Both must be flat (`brain flatten`).

What goes where:
- vault/brain/   Pages keep their names. The same page in both is kept once, in the nodes of
                 both. Two different pages with one name are both kept: the incoming one
                 becomes <name>-<its brain>, and the links to it follow.
- nodes          Nodes with the same name become one, holding the pages of both.
- vault/raw/     The same file is kept once; different files with one name are both kept.
                 vault/sources/ (its old name) goes to vault/raw/ too.
- vault/private/ Stays private: on this computer only, never committed.
- brain.yml      Sources, connections, head nodes and the PDFs to publish are added to the host's.
                 Its title, theme, tabs, sidebar and other settings stay, as does site/.
- database/      Results of one person from one AiiDA profile are joined, run by run; from two
                 profiles, both files are kept. The page keeps the host's text, or gets the
                 other's if the host's says nothing of its own.
- knowledge/     Reviewed connections and other files are added.

Afterwards, groups of related pages from both brains that no node holds are offered as new
nodes: asked for at a terminal, made with --new-nodes, else only listed. What needs a
decision is written to knowledge/merged-<brain>-<date>.md. `brain undo` takes a merge into an
existing brain back.
"""

from __future__ import annotations

import datetime as dt
import filecmp
import json
import posixpath
import re
import shutil
import tempfile
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from brain import build, check, connections, flat, gitsync, history, moves, project, structure
from brain.init import DATASETS, init
from brain.links import _inside, code_mask
from brain.pages import BRAIN_KEYS, GENERATED_RE, content_sha, plain, set_front, split_front_matter, unedited
from brain.project import CONFIG, Brain, BrainError, git

RAW, OLD_RAW = flat.FILES, structure.OLD_SOURCES
WIKI_RE = re.compile(r"\[\[([^\]|#]+)(#[^\]|]*)?(\|[^\]]*)?\]\]")
ASK_MAX = 10    # possible nodes asked about at the terminal; the rest are listed


@dataclass
class Plan:
    """What merging `other` into a host does. Paths are from the vault's root."""
    other: Brain
    name: str                                                 # added to a name that is taken
    files: dict[str, str] = field(default_factory=dict)       # its file -> where links to it go
    copy: dict[str, str] = field(default_factory=dict)        # its file -> where it is written
    same: dict[str, str] = field(default_factory=dict)        # its page -> the host's page it is
    clashes: list[tuple[str, str, str]] = field(default_factory=list)   # its page, new path, host's page
    nodes: dict[str, str] = field(default_factory=dict)       # its node -> the node's name in the host
    joined: list[str] = field(default_factory=list)           # nodes both brains have (host's names)
    as_page: dict[str, str] = field(default_factory=dict)     # a node's page kept as a page in that node
    sources: dict[str, str] = field(default_factory=dict)     # its source id -> id in the host
    untracked: set[str] = field(default_factory=set)          # edited copies of a page the host imports too
    results: dict[str, dict] = field(default_factory=dict)    # the host's results file -> it, joined
    deleted: list[str] = field(default_factory=list)          # its pages the host deleted: they stay out
    left_out: int = 0                                         # files its git ignores

    @property
    def changed(self) -> dict[str, str]:
        return {o: n for o, n in self.files.items() if o != n}

    def summary(self) -> list[str]:
        pages = sum(not d.startswith(RAW + "/") and d.endswith(".md") for d in self.copy.values())
        out = [f"from {self.other.title}: {pages} pages and {len(self.copy) - pages} other files; "
               f"{len(self.files) - len(self.copy)} already there"]
        if self.joined:
            out.append(f"  nodes in both, joined: {', '.join(sorted(self.joined))}")
        if self.clashes:
            out.append(f"  {len(self.clashes)} pages have the name of a different page; both are kept:")
            out += [f"    {o} -> {n}" for o, n, _ in self.clashes[:20]]
            out += [f"    ... {len(self.clashes) - 20} more"] if len(self.clashes) > 20 else []
        if self.deleted:
            out.append(f"  {len(self.deleted)} pages were deleted in the host and are unchanged in {self.other.title}: "
                       "left out (copy one over to have it back):")
            out += [f"    {f}" for f in self.deleted[:20]]
            out += [f"    ... {len(self.deleted) - 20} more"] if len(self.deleted) > 20 else []
        if self.left_out:
            out.append(f"  {self.left_out} files that {self.other.title}'s git ignores were left out")
        return out


def slug(text: str, limit: int = 60) -> str:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")[:limit].strip("-")


# ------------------------------------------------------------------ the command


def merge(one: str, two: str, host: str, *, title: str | None = None, site: str | None = None,
          group: str | None = None, folder: Path | None = None, head_nodes: list = (), push: bool = True,
          dry_run: bool = False, new_nodes: bool = False, ask=None) -> list[str]:
    """`one`, `two` and `host` are folders or git URLs (the host's: one of the two again).
    `ask(group, titles)` gives a new node's "name: description", or None for no node."""
    options = dict(title=title, site=site, group=group, folder=folder, head_nodes=head_nodes, push=push,
                   dry_run=dry_run, new_nodes=new_nodes, ask=ask)
    urls = [_url_key(x) if _is_url(x) else None for x in (one, two)]
    if urls[0] and urls[0] == urls[1]:
        raise BrainError("give two different brains to merge")
    at = None
    if _is_url(host):
        if _url_key(host) not in urls:
            raise BrainError(f"{_shown(host)}: a host given as a git URL is one of the two brains, with the same URL. "
                             "For a new brain give its name")
        if title or site or group or head_nodes:
            raise BrainError("--title, --site, --group and --head-node are for a new host brain")
        at = urls.index(_url_key(host))
    with tempfile.TemporaryDirectory(prefix="brain-merge-", ignore_cleanup_errors=True) as tmp:
        given, made = [one, two], None
        if at is not None and not dry_run:
            made = (folder or Path.cwd() / _repo_name(host)).expanduser().resolve()
            if made.exists() and (not made.is_dir() or any(made.iterdir())):
                raise BrainError(f"{made} already exists: if it is your clone of this brain, give the folder instead "
                                 "of the URL; else choose another with --dir")
        existed = made is not None and made.exists()
        try:
            paths = [str(_clone(x, made if made and i == at else Path(tmp) / str(i) / _repo_name(x), whole=i == at))
                     if urls[i] else x for i, x in enumerate(given)]
            shown = {str(Path(p).expanduser().resolve()): _shown(x) for p, x, u in zip(paths, given, urls) if u}
            if at is None:
                return _merge(*paths, host, shown, **options)
            out = _merge(*paths, paths[at], shown, **{**options, "folder": None})
        except BaseException:
            if made and made.exists():
                build._remove(made)
                if existed:
                    made.mkdir()
            raise
    if made:
        out.append(f"The merge is in {made}, a clone of {_shown(host)}: run these there. Nothing was pushed.")
    return out


def _is_url(text: str) -> bool:
    return "://" in text or bool(re.match(r"^[\w.-]+@[\w.-]+:", text))


def _shown(url: str) -> str:
    """A URL without the name or token it may hold."""
    return re.sub(r"(://)[^@/\s]+@", r"\1", url)


def _url_key(url: str) -> str:
    """The same for the https and ssh addresses of one repository."""
    return _address(url).lower()


def _address(url: str) -> str:
    url = _shown(url.strip())
    url = re.sub(r"^\w[\w+.-]*://", "", url) if "://" in url else url.split("@", 1)[1].replace(":", "/", 1)
    return url.rstrip("/").removesuffix(".git").rstrip("/")


def _repo_name(url: str) -> str:
    return re.sub(r"[^\w.-]+", "-", _address(url).rsplit("/", 1)[-1]).strip("-.") or "brain"


def _clone(url: str, dest: Path, *, whole: bool) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    done = git(dest.parent, "clone", "--quiet", *([] if whole else ["--depth", "1"]), "--", url, str(dest))
    if done.returncode:
        raise BrainError(f"could not clone {_shown(url)}:\n{_shown((done.stderr or done.stdout).strip())}")
    return dest


def _merge(one, two, host, shown, *, title, site, group, folder, head_nodes, push, dry_run, new_nodes, ask) -> list[str]:
    """merge(), once both brains are folders. `shown`: the URL of each one that was cloned."""
    brains = [_open(one, shown), _open(two, shown)]
    if brains[0].root == brains[1].root:
        raise BrainError("give two different brains to merge")
    root = Path(host).expanduser().resolve()
    if (root / CONFIG).is_file():
        target = next((b for b in brains if b.root == root), None)
        if target is None:
            raise BrainError(f"{host} is another brain: the host is one of the two brains, or a new one")
        if title or site or group or folder or head_nodes:
            raise BrainError("--title, --site, --group, --dir and --head-node are for a new host brain")
        other = next(b for b in brains if b is not target)
        if dry_run:
            return [f"Into {target.title} ({shown.get(str(target.root), target.root)})", *plan(target, other).summary(),
                    "(dry run: nothing changed)"]

        def perform(record):
            return _merge_in(target.root, [other], new_nodes, ask)
        out = history.run(target, "merge", perform)
        return out + ["Look it over, then `brain sync` to save it; `brain undo` takes the merge back."]
    return _into_new(brains, host, dict(title=title, site=site, group=group), folder, list(head_nodes), push,
                     dry_run, new_nodes, ask)


def _open(path: str, shown: dict[str, str]) -> Brain:
    root = Path(path).expanduser().resolve()
    url = shown.get(str(root))
    if not (root / CONFIG).is_file():
        raise BrainError(f"{url or path} is not a brain (no {CONFIG} in it)")
    brain = project.load(root)
    if brain.config.get("private") is True:
        # This version would commit and push it like any other brain
        raise BrainError(f"{brain.title} is private (`private: true` in brain.yml): it cannot be merged, "
                         "because the result would be shared")
    if not flat.is_flat(brain):
        raise BrainError(f"{brain.title} is organised by folders: convert it first with `brain flatten` in "
                         f"{f'a clone of {url}, then `brain sync`' if url else root} "
                         "(it needs head nodes: `brain build --configure`)")
    return brain


def _into_new(brains, host, options, folder, head_nodes, push, dry_run, new_nodes, ask) -> list[str]:
    path = Path(host).expanduser()
    if path.suffix in (".yml", ".yaml") or path.is_file():
        recipe, _base = build.load_recipe(host)
        extra = [k for k in ("sources", "applications", "connections") if recipe.get(k)]
        if extra:
            raise BrainError(f"`{extra[0]}:` is not used by brain merge: merge first, then `brain add` in the new brain")
    else:
        recipe, folder = {"name": path.resolve().name}, folder or path
    recipe = build.merge(recipe, **options)
    recipe["head_nodes"] = list(recipe.get("head_nodes") or []) + head_nodes
    recipe = build.resolve(recipe, Path.cwd())
    folder = (folder or Path.cwd() / recipe["name"]).expanduser().resolve()
    for b in brains:
        if b.root == folder or b.root in folder.parents:
            raise BrainError(f"{folder} is inside {b.title}: put the new brain somewhere else")
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        raise BrainError(f"{folder} already exists and is not an empty folder")
    remote = build.remote_for(recipe) if push else None

    out = build.describe({**recipe, "head_nodes": []}, folder, remote)
    if dry_run:
        # the new brain is the first one with the second merged into it
        first = sum(1 for _ in flat._pages(brains[0]))
        return out + [f"from {brains[0].title}: all of it ({first} pages)", *plan(*brains).summary(),
                      "(dry run: nothing created)"]
    if remote:
        build._check_new(remote)
    created = not folder.exists()
    try:
        init(folder, recipe["title"], remote)
        brain = project.load(folder)
        brain.config["layout"] = "flat"
        brain.config["head_nodes"] = [structure.parse_node(n) for n in recipe["head_nodes"]]
        if recipe.get("site"):
            brain.config["base_url"] = re.sub(r"^https?://", "", str(recipe["site"])).rstrip("/")
        structure.set_paths(brain, **{k: v for k, v in (recipe.get("paths") or {}).items()
                                      if k in structure.NEW_PATHS})
        structure._order_config(brain)
        brain.save_config()
        structure.apply_paths(brain)
        out += _merge_in(folder, brains, new_nodes, ask)
        if recipe.get("site"):
            from brain import settings
            out.append(build._write_ci(project.load(folder), settings.load().get("runner_tag")))
    except BaseException:
        if created and folder.exists():
            build._remove(folder)
        raise
    brain, message = project.load(folder), f"Merge {brains[0].title} and {brains[1].title}"
    if remote:
        out += gitsync.sync(brain, message)
        out.append(f"Created {remote.removesuffix('.git')}")
    else:
        git(folder, "add", "-A", check=True)
        git(folder, "commit", "--quiet", "-m", message, check=True)
        out.append("Local only: no GitLab repository (`git remote add origin <url>`, then `brain sync`).")
    out.append(f"The two brains are unchanged. Next: cd {folder} and `brain site --serve` to see it.")
    out.append("Its home page, AGENTS.md and site/ are new: copy over what you had written in the old ones.")
    return out


def _merge_in(root: Path, others: list[Brain], new_nodes: bool, ask) -> list[str]:
    out, plans = [], []
    host = project.load(root)
    out += flat.old_sources_into_raw(host)
    sides = [] if len(others) > 1 else [set(flat._pages(host))]     # the pages of each brain
    for other in others:
        host = project.load(root)
        p = plan(host, other, again=len(others) == 1)
        _apply(host, p)
        plans.append(p)
        out += p.summary()
        sides.append({d for d in [*p.copy.values(), *p.same.values()]})
    out += structure.refresh(project.load(root), silent=True)

    host = project.load(root)
    offers, titles = flat.groups(host)
    # Related pages one brain already had together are not news: each must bring some of its own
    own = [side - set().union(*(s for s in sides if s is not side)) for side in sides]
    offers = [g for g in offers if all(g["pages"] & side for side in own)]
    made, left = [], []
    for i, g in enumerate(offers):
        g["name"] = "-".join(slug(w) for w in g["words"][:2])
        item = (ask(g, titles) if i < ASK_MAX else None) if ask else (g["name"] if new_nodes else None)
        (made if item else left).append((g, item))
    for g, item in made:
        try:
            out.append(_make_node(host, g, item))
        except BrainError as exc:
            out.append(f"no node made for {g['name']}: {exc}")
    if made:
        out += structure.refresh(project.load(root), silent=True)
    if left:
        out.append(f"{len(left)} groups of pages from both brains could become nodes: "
                   + "; ".join(f"{g['name']} ({len(g['pages'])} pages)" for g, _ in left))
    for p in plans:
        report = _report(host, p, [g for g, _ in left] if p is plans[-1] else [])
        if report:
            out.append(f"To decide: {report}")
    problems, _counts = check.check(project.load(root))
    out.append("All links and connections resolve." if not problems else
               f"`brain check` finds {len(problems)} problems (a problem either brain already had comes along):")
    out += [f"  {e}" for e in problems[:10]]
    return out


# ------------------------------------------------------------------ planning


def plan(host: Brain, other: Brain, *, again: bool = True) -> Plan:
    """Where everything in `other` goes. Reads both brains and changes neither. `again`:
    pages an earlier merge brought in are left as they are here now."""
    p = Plan(other, slug(other.title) or slug(other.root.name) or "other")
    here = moves._files(host)
    lower = {f.lower(): f for f in here}
    names = flat.Names(here)
    merged = (host.lock.get("merged") or {}) if again else {}
    theirs = _their_files(other, p)
    places = {f: _place(host, other, f) for f in theirs}
    texts = {f: t for f, t in flat._pages(other).items() if f in places}
    db_page = f"{structure.database_dir(other)}/index.md"

    def claim(f: str, want: str) -> str:
        stem, ext = posixpath.splitext(posixpath.basename(want))
        folder = posixpath.dirname(want)
        if f not in texts:
            again = lower.get(f"{folder}/{stem}-{p.name}{ext}".lower())
            if again and _same_file(other.vault / f, host.vault / again):
                return again                       # brought in by an earlier merge
        new = names.claim(folder, stem, ext, [p.name])
        p.copy[f] = new
        return new

    def beside(f: str, want: str, at: str | None) -> None:
        """Its page or file, kept next to a different one with its name."""
        p.files[f] = claim(f, want)
        if at and f in texts:
            p.clashes.append((f, p.files[f], at))

    def before(f: str) -> bool:
        """Merged by an earlier `brain merge` and not changed there since: what was done with
        it here (edited, joined by hand, deleted) stands."""
        if f not in texts and f != db_page or content_sha((other.vault / f).read_bytes()) not in (merged.get(f) or {}):
            return False
        to = merged[f][content_sha((other.vault / f).read_bytes())]
        to = _now(host, to, here) or to
        p.files[f] = to if to in here else lower.get(places[f].lower(), to)
        return True

    was = _deleted(host)

    def put(f: str) -> None:
        want = places[f]
        if want not in here and f in texts:
            to = _now(host, want, here)
            if to and flat._fingerprint(flat._read(host, to)) == flat._fingerprint(texts[f]):
                p.files[f] = p.same[f] = to            # renamed here
                return
        at = lower.get(want.lower())
        if at is None and f in texts and was(want, texts[f]):
            p.files[f] = want
            p.deleted.append(want)
            return
        if at is None and names.free(want):
            names.reserve(want)
            p.files[f] = p.copy[f] = want
        elif at and (_same_page(host, at, texts[f]) if f in texts else _same_file(other.vault / f, host.vault / at)):
            p.files[f] = at
            if f in texts:
                p.same[f] = at
        else:
            beside(f, want, at)

    # Pages every brain has: the host keeps its own
    for f in ("index.md", flat.BRAIN_PAGE, f"{structure.contents_dir(other)}/index.md"):
        if places.get(f) in here:
            p.files[f] = places[f]
    if places.get(db_page) in here and not before(db_page):
        at = places[db_page]
        text, own, blank = _plain(flat._read(other, db_page)), _plain(flat._read(host, at)), ("", _plain(DATASETS))
        if text == own or text in blank:
            p.files[db_page] = at
        elif own in blank:
            p.files[db_page] = p.copy[db_page] = at
        else:
            beside(db_page, at, None)
            p.clashes.append((db_page, p.files[db_page], at))
    _plan_results(host, p, places, here, names)

    _plan_sources(host, p, places, texts, put, beside, before)
    _plan_nodes(host, p, places, texts, put, claim, before)
    for f in theirs:
        if f not in p.files and not before(f):
            put(f)
    return p


def _plan_results(host, p, places, here, names) -> None:
    """What people share from AiiDA: one .json (and the same as an .md) per person."""
    folder = connections.results_dir(p.other)
    listed = f"{folder}/index.json"
    if listed in places:
        p.files[listed] = places[listed]       # `brain site` writes it for each build
    for f in [f for f in places if f.startswith(folder + "/") and f.endswith(".json") and f != listed]:
        page, at = f.removesuffix(".json") + ".md", places[f]
        if at not in here:
            continue
        pair = [x for x in (f, page) if x in places]
        try:
            mine, theirs = (json.loads((b.vault / x).read_text(encoding="utf-8")) for b, x in ((host, at), (p.other, f)))
            joined = connections.join_results(mine, theirs)
        except (ValueError, AttributeError, TypeError):
            joined = None                      # not an export as `brain` knows it: keep both
        for x in pair:
            if joined is not None:
                p.files[x] = places[x]
                continue
            stem, ext = posixpath.splitext(places[x])
            p.files[x] = p.copy[x] = f"{stem}-{p.name}{ext}"
            names.reserve(p.copy[x])
        if joined is not None and joined != mine:
            p.results[at] = joined


def _now(host: Brain, path: str, here: set[str]) -> str | None:
    """Where a page the host moved or renamed is now."""
    redirects, seen = host.lock.get("redirects") or {}, set()
    while path not in here and path in redirects and path not in seen:
        seen.add(path)
        path = redirects[path]
    return path if path in here else None


def _deleted(host: Brain):
    """(path, text) -> whether the host had this very page and deleted it, by its git history."""
    log = git(host.root, "log", "--no-renames", "--diff-filter=D", "--format=%x01%H", "--name-only", "-z", "--", "vault")
    commits: dict[str, list[str]] = {}
    commit = ""
    for part in log.stdout.replace("\x01", "\0\x01").split("\0") if log.returncode == 0 else []:
        part = part.strip("\n")
        if part.startswith("\x01"):
            commit = part[1:].strip()
        elif part:
            commits.setdefault(part, []).append(f"{commit}^")

    def was(path: str, text: str) -> bool:
        name = f"vault/{path}"
        for at in ["HEAD", *commits.get(name, [])]:      # HEAD: deleted, not committed yet
            old = git(host.root, "show", f"{at}:{name}")
            if old.returncode == 0 and flat._fingerprint(plain(old.stdout)) == flat._fingerprint(text):
                return True
        return False
    return was


def _their_files(other: Brain, p: Plan) -> list[str]:
    files = moves._files(other)
    # The host's git may not ignore what this one keeps out of its repository
    listed = git(other.root, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--", "vault")
    ignored = {f.removeprefix("vault/") for f in listed.stdout.split("\0")} if listed.returncode == 0 else set()
    ignored = {f for f in ignored & files if not f.startswith(flat.PRIVATE + "/")}
    p.left_out = len(ignored)
    files -= ignored
    return sorted(files)


def _place(host: Brain, other: Brain, f: str) -> str:
    """The path a file has in the host when nothing is in the way."""
    top, _, rest = f.partition("/")
    if rest:
        for folder in (structure.contents_dir, structure.database_dir):
            if top == folder(other):
                return f"{folder(host)}/{rest}"
        if top == OLD_RAW:
            return f"{RAW}/{rest}"
    return f


def _same_file(a: Path, b: Path) -> bool:
    return a.is_file() and b.is_file() and a.stat().st_size == b.stat().st_size and filecmp.cmp(a, b, shallow=False)


def _joined_front(mine: dict, theirs: dict) -> dict | None:
    """What `theirs` adds to the front matter of the same page: keys it lacks, longer lists.
    None if they contradict each other (then they are two pages)."""
    add = {}
    for key, value in theirs.items():
        if key in BRAIN_KEYS or value in (None, "", []) or value == mine.get(key):
            continue
        if mine.get(key) in (None, "", []):
            add[key] = value
        elif isinstance(value, list) and isinstance(mine[key], list):
            more = [v for v in value if v not in mine[key]]
            if more:
                add[key] = mine[key] + more
        else:
            return None
    return add


def _same_page(host: Brain, at: str, text: str) -> bool:
    mine = flat._read(host, at)
    return flat._fingerprint(mine) == flat._fingerprint(text) \
        and _joined_front(split_front_matter(mine)[0], split_front_matter(text)[0]) is not None


def _source_key(source: dict) -> tuple:
    url = str(source.get("url") or "").rstrip("/").removesuffix(".git").lower()
    return url, str(source.get("path") or "").strip("/"), str(source.get("branch") or "")


def _records(brain: Brain, sid: str) -> dict[str, dict]:
    return ((brain.lock.get("sources") or {}).get(sid) or {}).get("files") or {}


def _plan_sources(host, p, places, texts, put, beside, before) -> None:
    """A wiki or repository both brains import is one source: its pages are the same pages,
    whatever they are called now. An edited copy is kept beside the host's."""
    mine = {_source_key(s): s["id"] for s in host.sources()}
    ids = {s["id"] for s in host.sources()} | {c["id"] for c in host.connections()}
    for s in p.other.sources():
        sid = mine.get(_source_key(s))
        if sid is None:
            p.sources[s["id"]] = build._unique(f"{s['id']}-{p.name}" if s["id"] in ids else s["id"], ids)
            continue
        p.sources[s["id"]] = sid
        imported = {r.get("from"): f for f, r in _records(host, sid).items() if (host.vault / f).is_file()}
        missing = {r.get("from"): f for f, r in _records(host, sid).items() if r.get("from") not in imported}
        if missing:      # renamed by hand (`brain update` has not seen it yet), or deleted here
            for at, text in flat._pages(host).items():
                front = split_front_matter(text)[0]
                if front.get("source") == sid and front.get("source_path") in missing:
                    imported[front["source_path"]] = at
                    missing.pop(front["source_path"])
        for f, record in _records(p.other, s["id"]).items():
            at = imported.get(record.get("from"))
            if f in texts and f in places and f not in p.files and record.get("from") in missing \
                    and unedited((p.other.vault / f).read_bytes(), record.get("sha", "")):
                p.files[f] = missing[record["from"]]
                p.deleted.append(p.files[f])
                continue
            if f not in places or f in p.files or at is None or before(f):
                continue
            if unedited((p.other.vault / f).read_bytes(), record.get("sha", "")) \
                    or (_same_page(host, at, texts[f]) if f in texts else
                        _same_file(p.other.vault / f, host.vault / at)):
                p.files[f] = at
                if f in texts:
                    p.same[f] = at
            else:
                p.untracked.add(f)
                beside(f, places[f], at)


def _nodes(brain: Brain) -> dict[str, dict]:
    texts = flat._pages(brain)
    return flat.nodes_of(brain, {f: split_front_matter(t)[0] for f, t in texts.items()},
                         {f: flat._title(f, t) for f, t in texts.items()})


def _plain(text: str) -> str:
    return " ".join(split_front_matter(GENERATED_RE.sub("\n", text))[1].split())


def _plan_nodes(host, p, places, texts, put, claim, before) -> None:
    mine = _nodes(host)
    by_lower = {n.lower(): n for n in mine}
    for name, info in _nodes(p.other).items():
        f, to = info["path"], by_lower.get(name.lower())
        if to is None:
            if f in places and f not in p.files and not before(f):
                put(f)
            p.nodes[name] = flat.stem(p.files.get(f, f))   # renamed if the host has a page with its name
            continue
        p.nodes[name] = to
        p.joined.append(to)
        at = mine[to]["path"]
        if f not in places or p.same.get(f) == at:
            continue
        if f in p.copy:                                    # an edited copy of an imported node page
            p.as_page[f], p.files[f] = to, at
            continue
        if f in p.files or before(f):
            p.files[f] = at
            continue
        p.files[f] = at
        text = _plain(texts[f])
        own = _plain(flat._read(host, at)) if (host.vault / at).is_file() else ""
        if text == own or text in ("", " ".join(info["description"].split())):
            p.same[f] = at                                 # says nothing of its own
        elif own in ("", " ".join(mine[to]["description"].split())):
            p.copy[f] = at                                 # the host's says nothing yet
        else:
            p.as_page[f] = to
            p.clashes.append((f, claim(f, places[f]), at))


# ------------------------------------------------------------------ writing


def _apply(host: Brain, p: Plan) -> None:
    other, changed = p.other, p.changed
    theirs = set(p.files)
    db_page = f"{structure.database_dir(other)}/index.md"

    def ready(rel: str) -> Path:
        path = host.vault / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def write(rel: str, text: str) -> None:
        ready(rel).write_text(text, encoding="utf-8", newline="\n")

    beside = {f: at for f, _new, at in p.clashes}
    fingerprints = host.lock.setdefault("merged", {})
    for f, dest in p.copy.items():
        src = other.vault / f
        if not f.endswith(".md"):
            shutil.copy2(src, ready(dest))
            continue
        text = plain(src.read_bytes().decode("utf-8", errors="replace"))
        new = moves._rewrite_page(text, f, dest, changed, theirs)
        if not dest.startswith(RAW + "/"):
            new = _page(p, f, _wiki(new, changed), flat._read(host, beside[f]) if f in beside else None)
        if f == db_page and (host.vault / dest).is_file():
            new = set_front(new, title=flat._title(dest, flat._read(host, dest)))      # the name of the host's tab
        if new == text:
            shutil.copy2(src, ready(dest))
        else:
            write(dest, new)
    for f in p.files:
        if f == db_page or f.split("/", 1)[0] in (flat.BRAIN, flat.PRIVATE) and f.endswith(".md") \
                and f != flat.BRAIN_PAGE:
            fingerprints.setdefault(f, {})[content_sha((other.vault / f).read_bytes())] = p.copy.get(f, p.files[f])

    for at, data in p.results.items():
        connections.write_files((host.vault / at).parent, posixpath.basename(at).removesuffix(".json"), data)
    for f, at in p.same.items():
        _join_page(host, p, f, at, changed)

    _config(host, p)
    _lock(host, p)
    _under(host, p)
    host.save_config()
    host.save_lock()
    _knowledge(host, p)


def _wiki(text: str, changed: dict[str, str]) -> str:
    """[[links]] to pages and files that got another path, by path or by name alone."""
    to: dict[str, str] = {}
    for old, new in changed.items():
        old, new = old.removesuffix(".md"), new.removesuffix(".md")
        to[old] = new
        if posixpath.basename(old) != posixpath.basename(new):
            to.setdefault(posixpath.basename(old), posixpath.basename(new))
    code = code_mask(text)

    def follow(m):
        target = m.group(1).strip().removesuffix(".md")
        if target not in to or _inside(m.start(), code):
            return m.group(0)
        label = m.group(3) or ("" if text[m.start() - 1:m.start()] == "!" else "|" + posixpath.basename(target))
        return f"[[{to[target]}{m.group(2) or ''}{label}]]"
    return WIKI_RE.sub(follow, text)


def _page(p: Plan, f: str, text: str, clash: str | None) -> str:
    """Its page as it is written in the host: nodes, source and title follow."""
    front, _ = split_front_matter(text)
    if "part_of" in front:      # an older brain's way to say what a node sits under
        text = set_front(text, part_of=None, nodes=front["part_of"] or front.get("nodes"))
        front, _ = split_front_matter(text)
    keys = {k: _names(p, front[k]) for k in ("nodes", "suggested_nodes", "link")
            if k in front and _names(p, front[k]) != flat.as_list(front[k])}
    if f in p.as_page:
        keys.update(node=None, nodes=[p.as_page[f]])
    elif f in p.copy and p.copy[f] == flat.node_path(p.nodes.get(flat.stem(f), "")) and flat.stem(f) in p.nodes \
            and front.get("node") is not True:
        keys["node"] = True
    for k in ("harvested_from", "source_file"):
        old = str(front.get(k) or "").lstrip("/")
        if old in p.changed:
            keys[k] = p.changed[old]
    if f in p.untracked:
        keys.update(source=None, source_path=None)      # the host's own page: no update replaces it
    elif front.get("source_path") and p.sources.get(front.get("source"), front.get("source")) != front.get("source"):
        keys["source"] = p.sources[front["source"]]
    if clash is not None and flat._title(f, text) == flat._title(f, clash):
        keys["title"] = f"{flat._title(f, text)} ({p.other.title})"
    return set_front(text, **keys) if keys else text


def _names(p: Plan, value) -> list[str]:
    return list(dict.fromkeys(p.nodes.get(n, n) for n in flat.as_list(value)))


def _join_page(host: Brain, p: Plan, f: str, at: str, changed: dict[str, str]) -> None:
    """The same page in both: the host's, in the nodes of both."""
    path = host.vault / at
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8", errors="replace")
    front = split_front_matter(text)[0]
    theirs = split_front_matter(_wiki(flat._read(p.other, f), changed))[0]
    imported = any(at in _records(host, s["id"]) for s in host.sources())
    node = at in {flat.node_path(n) for n in p.joined}
    keys = {} if imported or node else _joined_front(front, theirs) or {}
    nodes = flat.as_list(front.get("nodes"))
    more = [n for n in _names(p, theirs.get("nodes")) if n not in nodes]
    if more and not node:
        keys["nodes"] = nodes + more
        keys["suggested_nodes"] = [n for n in flat.as_list(front.get("suggested_nodes")) if n not in keys["nodes"]]
    if keys:
        path.write_text(set_front(text, **keys), encoding="utf-8", newline="\n")


def _config(host: Brain, p: Plan) -> None:
    config, theirs = host.config, p.other.config
    heads = {n["name"]: n for n in structure.head_nodes(host)}
    below = set(_nodes(host)) - set(heads)
    # Nodes the host deleted: the refresh after the merge takes them out of what comes in
    here = _nodes(host)
    dropped = {p.nodes[name] for name, info in _nodes(p.other).items() if p.nodes.get(name) not in here
               and info["path"] in p.files and info["path"] not in p.copy}
    host.lock["nodes"] = sorted({*(host.lock.get("nodes") or []), *dropped})
    for n in structure.head_nodes(p.other):
        n["name"] = p.nodes.get(n["name"], n["name"])
        if n["name"] in dropped:
            continue
        if n["name"] in heads:
            mine = heads[n["name"]]
            if n["description"].lower() not in mine["description"].lower():
                both = mine["description"].rstrip(". ")
                mine["description"] = f"{both}; {n['description']}" if both else n["description"]
        elif n["name"] not in below or n["name"] not in p.joined:
            heads[n["name"]] = n
    config["head_nodes"] = list(heads.values())

    known = {s["id"] for s in host.sources()}
    for s in p.other.sources():
        sid = p.sources[s["id"]]
        if sid in known:
            continue
        s = {**s, "id": sid}
        if s.get("node"):
            s["node"] = p.nodes.get(s["node"], s["node"])
        if s.get("place"):
            s["place"] = {k: "/".join(p.nodes.get(x, x) for x in str(v).strip("/").split("/"))
                          if not isinstance(v, list) else _names(p, v) for k, v in s["place"].items()}
        config.setdefault("sources", []).append(s)
    ids = {c["id"] for c in host.connections()} | {s["id"] for s in host.sources()}
    same = {(c.get("kind"), c.get("profile"), c.get("user"), c.get("machine")): c for c in host.connections()}
    for c in p.other.connections():
        mine = same.get((c.get("kind"), c.get("profile"), c.get("user"), c.get("machine")))
        if mine:         # what both share, or the next update would leave out the other's runs
            mine["share"] = list(dict.fromkeys([*(mine.get("share") or []), *(c.get("share") or [])]))
        else:
            config.setdefault("connections", []).append(
                {**c, "id": build._unique(f"{c['id']}-{p.name}" if c["id"] in ids else c["id"], ids)})
    # Its other settings (theme, sidebar, tabs, graph ...) are how its own site looks: the host's stay
    publish = [p.files.get(str(v).strip("/").removeprefix("vault/"), v) for v in theirs.get("publish") or []]
    if publish:
        mine = list(config.get("publish") or [])
        config["publish"] = mine + [v for v in publish if v not in mine]


def _lock(host: Brain, p: Plan) -> None:
    lock, theirs = host.lock, p.other.lock
    tracked = {f for s in host.sources() for f in _records(host, s["id"])}
    for sid, state in (theirs.get("sources") or {}).items():
        if sid not in p.sources:
            continue
        mine = lock.setdefault("sources", {}).setdefault(p.sources[sid], {**state, "files": {}})
        origins = {r.get("from") for r in mine["files"].values()}
        for f, record in (state.get("files") or {}).items():
            at, src = p.copy.get(f, p.files.get(f, f)), p.other.vault / f
            if f in p.untracked or f in p.as_page or at in tracked or record.get("from") in origins:
                continue
            if f not in p.files and (host.vault / at).exists():
                continue   # deleted there; the host's page of that name is another one
            record = dict(record)
            if f in p.copy and f.endswith(".md") and unedited(src.read_bytes(), record.get("sha", "")):
                sha = content_sha((host.vault / at).read_bytes())
                if not unedited((host.vault / at).read_bytes(), record["sha"]):
                    record.setdefault("src", record["sha"])   # links rewritten here: still not edited
                    record["sha"] = sha
            mine["files"][at] = record
            tracked.add(at)
    files = moves._files(host)
    redirects = lock.setdefault("redirects", {})
    for old, new in (theirs.get("redirects") or {}).items():
        if old not in files and old not in redirects:
            redirects[old] = p.copy.get(new, p.files.get(new, new))
    for key in ("suggested", "rejected", "ruled"):
        table = lock.get(key) if isinstance(lock.get(key), dict) else {}
        for f, names in (theirs.get(key) if isinstance(theirs.get(key), dict) else {}).items():
            if f in p.copy and f not in p.as_page:
                table[p.copy[f]] = _names(p, names)
        lock[key] = table
    if isinstance(theirs.get("pdfs"), dict):
        lock["pdfs"] = {**theirs["pdfs"], **(lock.get("pdfs") or {})}


def _under(host: Brain, p: Plan) -> None:
    """A node both brains have sits under the nodes it sat under in either, never under itself."""
    nodes, theirs = _nodes(host), _nodes(p.other)
    for name, info in theirs.items():
        me = p.nodes.get(name, name)
        if me not in p.joined or me not in nodes or nodes[me]["head"]:
            continue
        for parent in (p.nodes.get(n, n) for n in info["part_of"]):
            path = host.vault / nodes[me]["path"]
            front = split_front_matter(path.read_text(encoding="utf-8"))[0]
            named = flat.as_list(front.get("part_of") or front.get("nodes"))
            if parent in nodes and parent not in named and me not in flat._lower_ancestry(parent, nodes):
                nodes[me]["part_of"].append(parent)
                path.write_text(set_front(path.read_text(encoding="utf-8"), nodes=named + [parent], part_of=None),
                                encoding="utf-8", newline="\n")


def _knowledge(host: Brain, p: Plan) -> None:
    """knowledge/: connections are added to the host's, other files copied."""
    base = p.other.root / "knowledge"
    if not base.is_dir():
        return
    rel, problem = check.relationships(p.other)
    mine, my_problem = check.relationships(host)
    if problem or my_problem:
        raise BrainError(problem or my_problem)
    ends = {(r.get("source"), r.get("target")) for r in mine}
    for r in rel:
        r = {**r, **{k: p.copy.get(r[k], p.files.get(r[k], r[k])) for k in ("source", "target") if r.get(k)}}
        if r.get("source") != r.get("target") and (r.get("source"), r.get("target")) not in ends:
            ends.add((r.get("source"), r.get("target")))
            mine.append(r)
    if mine:
        path = host.root / check.RELATIONSHIPS
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(mine, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")

    for f in sorted(base.rglob("*")):
        name = f.relative_to(p.other.root).as_posix()
        if not f.is_file() or name in (check.RELATIONSHIPS, structure.TASKS) or "/." in name:
            continue
        dest = host.root / name
        if f.suffix != ".md":
            text = None
        else:
            text = _wiki(moves.remap_links(f.read_text(encoding="utf-8", errors="replace"), p.changed), p.changed)
        if dest.exists():
            if _same_file(f, dest) or (text is not None and text == dest.read_text(encoding="utf-8", errors="replace")):
                continue
            stem, n = dest.with_name(f"{dest.stem}-{p.name}{dest.suffix}"), 2
            while stem.exists() and not (text is not None and stem.read_text(encoding="utf-8") == text) \
                    and not _same_file(f, stem):
                stem, n = dest.with_name(f"{dest.stem}-{p.name}-{n}{dest.suffix}"), n + 1
            dest = stem
        if text is None:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dest)
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(text, encoding="utf-8", newline="\n")


# ------------------------------------------------------------------ new nodes, and what is left


def _make_node(host: Brain, group: dict, item: str) -> str:
    n = structure.parse_node(item)
    nodes = _nodes(host)
    path = host.vault / flat.node_path(n["name"])
    if n["name"] not in nodes:
        if path.exists():
            raise BrainError(f"vault/{flat.node_path(n['name'])} is a page, not a node: choose another name")
        path.write_text(set_front(f"{n['description']}\n" if n["description"] else "", title=n["title"], node=True,
                                  nodes=group["heads"], description=n["description"]),
                        encoding="utf-8", newline="\n")
    for f in sorted(group["pages"]):
        page = host.vault / f
        text = page.read_text(encoding="utf-8")
        front = split_front_matter(text)[0]
        names = flat.as_list(front.get("nodes"))
        if n["name"] not in names:
            keep = [s for s in flat.as_list(front.get("suggested_nodes")) if s != n["name"]]
            page.write_text(set_front(text, nodes=names + [n["name"]], suggested_nodes=keep),
                            encoding="utf-8", newline="\n")
    return f"node {n['name']}: {len(group['pages'])} pages"


def _report(host: Brain, p: Plan, groups: list[dict]) -> str | None:
    """knowledge/merged-<brain>-<date>.md: what a person or an AI assistant has to decide."""
    # knowledge/ is shared: private notes are counted, not named
    clashes = [c for c in p.clashes if not any(x.startswith(flat.PRIVATE + "/") for x in c)]
    if not p.clashes and not groups:
        return None
    lines = [f"# Merged from {p.other.title}, {dt.date.today()}", ""]
    if p.clashes:
        lines += ["## Pages with the same name", "",
                  "Both are kept, because their text differs. If they are about the same thing, join them in one "
                  "page and delete the other; if not, give each a title that says which it is.", ""]
        lines += [f"- `{at}` and `{new}`" for _f, new, at in clashes]
        if len(clashes) < len(p.clashes):
            lines.append(f"- {len(p.clashes) - len(clashes)} private notes (vault/{flat.PRIVATE}/)")
        lines.append("")
    if groups:
        lines += ["## Possible nodes", "",
                  "Groups of related pages from both brains that no node holds. If a group is one topic, make it a "
                  "node: a page with `node: true` and `nodes: [<node>]`, and add its name to the pages' `nodes`.", ""]
        lines += [f"- **{', '.join(g['words'])}**: " + ", ".join(f"`{f}`" for f in sorted(g["pages"])) for g in groups]
        lines.append("")
    base = f"knowledge/merged-{p.name}-{dt.date.today()}"
    rel, n = f"{base}.md", 2
    while (host.root / rel).exists():
        rel, n = f"{base}-{n}.md", n + 1
    (host.root / rel).parent.mkdir(parents=True, exist_ok=True)
    (host.root / rel).write_text("\n".join(lines), encoding="utf-8", newline="\n")
    return rel
