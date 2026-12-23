"""`brain site`: build the brain's website with Quartz.

The Quartz template (Quartz 4.5.2 with the Brain home, top bar and Datasets dashboard)
ships in this package (brain/quartz); `BRAIN_QUARTZ` points elsewhere. Each build copies
it into a build folder in ~/.cache/build-a-brain/sites, sets the brain's title, address, top-bar tabs and home-page search
suggestions (`search_suggestions` in brain.yml), and builds `vault/` into `public/`.
Quartz's npm packages are installed once per template version in ~/.cache/build-a-brain.
Needs Node 22 or newer.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
from pathlib import Path

from brain import project
from brain.project import Brain, BrainError

PAGE_DATA = "kb-explorer.json"
SKIP = {"node_modules", "public", "docs", ".quartz-cache", PAGE_DATA, ".github"}

# The brain's own site files (site/ in the brain, or `site_folder:` in brain.yml): its copy
# of the template files people change, used instead of the template's when they differ.
# name in site/ -> path in the template
SITE_FILES = {"quartz.config.ts": "quartz.config.ts", "quartz.layout.ts": "quartz.layout.ts",
              "custom.scss": "quartz/styles/custom.scss"}
SITE_DIR = "site"


def site_dir(brain: Brain) -> Path:
    folder = brain.config.get("site_folder")
    return (brain.root / str(folder)).resolve() if folder else brain.root / SITE_DIR


def _sha(data: bytes) -> str:
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()[:16]


def ensure_site_files(brain: Brain, src: Path | None = None) -> list[str]:
    """Give the brain its site/ folder with the template files people change. A file the
    brain never changed (still the default brain wrote) is refreshed when the template
    changes, so brains keep up with build-a-brain; a changed file is the brain's own.
    A folder set with `site_folder:` in brain.yml is the user's: nothing is written there."""
    if brain.config.get("site_folder"):
        return []
    src = src or template()
    folder = brain.root / SITE_DIR
    written = brain.lock.get("site_files") if isinstance(brain.lock.get("site_files"), dict) else {}
    out = []
    for name, rel in SITE_FILES.items():
        default = (src / rel).read_bytes()
        path = folder / name
        if path.is_file():
            mine = _sha(path.read_bytes())
            if mine == _sha(default) or mine != written.get(name):
                continue  # up to date, or the brain's own version
        folder.mkdir(parents=True, exist_ok=True)
        path.write_bytes(default.replace(b"\r\n", b"\n"))
        out.append(f"{SITE_DIR}/{name} {'updated' if name in written else 'written'} (the default; edit it or "
                   f"`brain site --customize <file>`)")
        written[name] = _sha(default)
    if out:
        brain.lock["site_files"] = written
        brain.save_lock()
    return out


def customize(brain: Brain, files: list[str]) -> list[str]:
    """Put downloaded site files into the brain's site folder: a .scss or .css file becomes
    custom.scss (where Quartz themes go), *config.ts quartz.config.ts, *layout.ts
    quartz.layout.ts."""
    folder = site_dir(brain)
    out = []
    for f in files:
        path = Path(f).expanduser()
        if not path.is_file():
            raise BrainError(f"{f}: no such file")
        low = path.name.lower()
        name = ("custom.scss" if low.endswith((".scss", ".css")) else "quartz.config.ts" if low.endswith("config.ts")
                else "quartz.layout.ts" if low.endswith("layout.ts")
                else f"logo{path.suffix.lower()}" if low.endswith((".svg", ".png")) else None)
        if name is None:
            raise BrainError(f"{path.name}: give a .scss or .css file (styles), a quartz.config.ts, a "
                             f"quartz.layout.ts, or a logo (.svg or .png)")
        folder.mkdir(parents=True, exist_ok=True)
        if name.startswith("logo."):
            for old in folder.glob("logo.*"):
                old.unlink()
        shutil.copyfile(path, folder / name)
        out.append(f"{path} -> {folder.relative_to(brain.root) if folder.is_relative_to(brain.root) else folder}"
                   f"/{name}")
    return out + ["`brain site --serve` to see it; `brain sync` to publish it."]


def template() -> Path:
    env = os.environ.get("BRAIN_QUARTZ")
    path = Path(env) if env else Path(__file__).resolve().parent / "quartz"
    if not (path / "quartz.config.ts").is_file():
        raise BrainError(f"Quartz template not found at {path}; set BRAIN_QUARTZ to a Quartz folder")
    return path


def build(brain: Brain, serve: bool = False, port: int = 8080) -> str:
    node = shutil.which("node")
    if not node:
        raise BrainError("brain site needs Node 22 or newer (https://nodejs.org)")
    version = subprocess.run([node, "--version"], capture_output=True, text=True).stdout.strip()
    if int(re.sub(r"^v(\d+).*", r"\1", version) or 0) < 22:
        raise BrainError(f"brain site needs Node 22 or newer; found {version}")
    _datasets_manifest(brain)
    src = template()
    dest = prepare(brain, src)
    _node_modules(src, dest)
    use_theme(brain, dest, node)
    out = brain.root / "public"
    # Quartz's own launcher, run by node: through npx it needs to be executable, and npx
    # makes a copy of its own of the build folder to run it from
    cmd = [node, str(dest / "quartz" / "bootstrap-cli.mjs"), "build", "-d", str(brain.vault), "-o", str(out)]
    if serve:
        cmd += ["--serve", "--port", str(port)]
        print(f"Serving at http://localhost:{port} (Ctrl+C to stop)", flush=True)
    stop = threading.Event()
    if serve:
        threading.Thread(target=_follow, args=(brain, dest, port, stop), daemon=True).start()
    try:
        proc = subprocess.run(cmd, cwd=dest)
    finally:
        stop.set()
    if proc.returncode != 0:
        raise BrainError("Quartz build failed (see above)")
    return f"Site built in {out}"


MANIFEST_NOTE = "# The Datasets list, written by `brain site`"


# ---- Obsidian themes (@quartz-themes/core) -------------------------------------------------
#
# `theme:` in brain.yml (or `brain site --theme NAME`) names an Obsidian community theme.
# At build time @quartz-themes/core downloads it and converts its CSS for Quartz. That
# plugin is written for Quartz 5.2, where Quartz's own styles are in the cascade layer
# `quartz-base` and the theme's are in `obsidian`, the later one. This template is Quartz 4,
# whose styles are not layered (and unlayered styles always beat layered ones), so a themed
# build also puts Quartz's styles in `quartz-base` (see componentResources.ts). The brain's
# own site/custom.scss stays outside the layers, so it still has the last word.

THEME_PACKAGE = "@quartz-themes/core"
THEME_VERSION = "3.3.0"                # exact: a newer release is taken on purpose, not by chance
THEME_CSS = "quartz-theme.css"          # in the build folder; componentResources.ts reads it
THEME_OFF = {"", "none", "off", "false", "default-quartz"}
_BASE_USE = re.compile(r"""^[ \t]*@use\s+["']\.?/?base(?:\.scss)?["'](?:\s+as\s+\*)?\s*;[ \t]*\n?""",
                       re.M)


def theme_spec(brain: Brain) -> str | None:
    """The theme the brain asks for (`theme:` in brain.yml): a community theme's name as in
    Obsidian's theme browser, `owner/repo`, a URL, or a path to a theme.css (relative to
    the brain). None for no theme."""
    value = brain.config.get("theme")
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, dict):
        value = value.get("name")
    spec = str(value or "").strip()
    if spec.lower() in THEME_OFF:
        return None
    if re.match(r"[.~/\\]|[A-Za-z]:[\\/]", spec):   # a path, not a theme's name
        local = Path(spec).expanduser()
        local = local if local.is_absolute() else brain.root / local
        if local.is_file():
            return str(local.resolve())
    return spec


def set_theme(brain: Brain, name: str) -> str:
    """`brain site --theme NAME`: keep the theme in brain.yml so every build (and the CI)
    uses it. `--theme none` goes back to Quartz's own look."""
    if name.strip().lower() in THEME_OFF:
        brain.config.pop("theme", None)
        brain.save_config()
        return "theme: removed from brain.yml (the site uses Quartz's own colours again)"
    brain.config["theme"] = name.strip()
    brain.save_config()
    lines = [f"theme: {name.strip()} (saved in brain.yml); `brain site --serve` to see it."]
    if own_styles(brain):
        lines.append(_OWN_STYLES_NOTE.format(path=_custom_path(brain)))
    if brain.config.get("private"):
        lines.append("Note: a theme may load fonts or images from the internet when the site is opened "
                     "(the font's host sees that a page was viewed); the brain's notes are never sent.")
    return "\n".join(lines)


_OWN_STYLES_NOTE = ("Note: {path} has styles of your own, and they stay on top of the theme (your fonts, "
                    "colours and layout win where both set them). To see the theme alone, delete {path}: "
                    "the next build writes the default again.")


def _custom_path(brain: Brain) -> str:
    path = site_dir(brain) / "custom.scss"
    return str(path.relative_to(brain.root) if path.is_relative_to(brain.root) else path)


def own_styles(brain: Brain) -> bool:
    """Whether the brain's custom.scss holds CSS of its own (more than the default's
    `@use "./base.scss";` and comments)."""
    path = site_dir(brain) / "custom.scss"
    if not path.is_file():
        return False
    text = _BASE_USE.sub("", path.read_text(encoding="utf-8"))
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return any(line.strip() and not line.strip().startswith("//") for line in text.splitlines())


def use_theme(brain: Brain, dest: Path, node: str) -> None:
    """Convert the brain's Obsidian theme into the build folder (if it has one) and take
    Quartz's own base styles out of custom.scss, so they can go in the `quartz-base` layer."""
    spec = theme_spec(brain)
    if not spec:
        return
    core = _theme_package()
    out = dest / THEME_CSS
    cache = _cache_root() / "quartz-themes"
    cache.mkdir(parents=True, exist_ok=True)
    helper = Path(__file__).resolve().parent / "theme_convert.mjs"
    print(f"Converting the theme {spec} ...", flush=True)
    proc = subprocess.run([node, str(helper), str(core), spec, str(out), str(cache)],
                          capture_output=True, text=True, encoding="utf-8")
    if proc.returncode != 0:
        raise BrainError(f"theme {spec!r}: {(proc.stderr or proc.stdout).strip() or 'conversion failed'}\n"
                         f"(`brain site --theme none` removes it)")
    try:
        info = json.loads(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        info = {}
    modes = info.get("modes")
    print(f"Using the theme {info.get('name') or spec}"
          + (f" {info['version']}" if info.get("version") else "")
          + (f" ({'/'.join(modes)} mode only)" if modes and len(modes) == 1 else ""), flush=True)
    if modes and len(modes) == 1:
        print(f"Note: this theme only has {modes[0]} mode; the light/dark button will not match it.", flush=True)
    if own_styles(brain):
        print(f"Note: {_custom_path(brain)} is applied on top of the theme", flush=True)
    # Quartz's base styles are added to the layered part of the stylesheet by
    # componentResources.ts; custom.scss keeps only the brain's own CSS.
    custom = dest / "quartz" / "styles" / "custom.scss"
    text = custom.read_text(encoding="utf-8")
    custom.write_text(_BASE_USE.sub("", text), encoding="utf-8", newline="\n")


def _theme_package() -> Path:
    """The folder holding @quartz-themes/core (installed once, into the build cache)."""
    folder = _cache_root() / "quartz-themes-core"
    installed = folder / "node_modules" / "@quartz-themes" / "core"
    if (installed / "dist" / "index.js").is_file() and _version(installed) == THEME_VERSION:
        return folder
    npm = shutil.which("npm") or shutil.which("npm.cmd")
    if not npm:
        raise BrainError("a theme needs npm (it comes with Node 22): https://nodejs.org")
    folder.mkdir(parents=True, exist_ok=True)
    pkg = folder / "package.json"
    if not pkg.is_file():
        pkg.write_text('{"name": "brain-theme-cache", "private": true, "type": "module"}\n', encoding="utf-8")
    print(f"Installing {THEME_PACKAGE} {THEME_VERSION} once into {folder} ...", flush=True)
    # --ignore-scripts: nothing the package or its dependencies ship runs at install time
    if subprocess.run([npm, "install", "--no-audit", "--no-fund", "--ignore-scripts", "--save-exact",
                       f"{THEME_PACKAGE}@{THEME_VERSION}"], cwd=folder).returncode != 0:
        raise BrainError(f"npm install {THEME_PACKAGE} failed in {folder} (see above)")
    return folder


def _version(package: Path) -> str | None:
    try:
        return json.loads((package / "package.json").read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError):
        return None


def _datasets_manifest(brain: Brain) -> None:
    """Write the Datasets list for the build. Not kept out of git with `.gitignore`:
    Quartz's glob respects it, so an ignored file would never reach the built site. It is
    listed in .git/info/exclude instead (git reads it, Quartz does not), and `brain sync`
    leaves it out of commits too (gitsync.py)."""
    from brain.connections import results_dir, write_manifest
    from brain.project import git
    folder = brain.vault / results_dir(brain)
    if not folder.is_dir():
        return
    write_manifest(folder)
    rel = f"vault/{results_dir(brain)}/index.json"
    # brains built by an older version have it in .gitignore, which hid it from the site
    ignore = brain.root / ".gitignore"
    if ignore.is_file():
        lines = ignore.read_text(encoding="utf-8").splitlines()
        kept = [line for line in lines if line.strip() not in (rel, MANIFEST_NOTE)]
        if kept != lines:
            ignore.write_text("\n".join(kept) + "\n", encoding="utf-8", newline="\n")
            print(f"{rel} taken out of .gitignore, so the site's Datasets page lists the runs again",
                  flush=True)
    found = git(brain.root, "rev-parse", "--git-path", "info/exclude")
    if found.returncode == 0 and found.stdout.strip():
        exclude = Path(found.stdout.strip())
        exclude = exclude if exclude.is_absolute() else brain.root / exclude
        text = exclude.read_text(encoding="utf-8") if exclude.is_file() else ""
        if rel not in text.splitlines():
            exclude.parent.mkdir(parents=True, exist_ok=True)
            exclude.write_text(text.rstrip("\n") + ("\n" if text.strip() else "") + rel + "\n",
                               encoding="utf-8", newline="\n")
    if git(brain.root, "ls-files", "--error-unmatch", rel).returncode == 0:
        git(brain.root, "rm", "--quiet", "--cached", rel)  # committed by an older version


def prepare(brain: Brain, src: Path) -> Path:
    """Copy the template into this brain's build folder and fit it to this brain.

    The build folder is in the user cache, not in the brain: Quartz skips files covered by
    a .gitignore, and the brain's .gitignore covers .brain/."""
    key = hashlib.sha1(str(brain.root.resolve()).lower().encode()).hexdigest()[:12]
    dest = _cache_root() / "sites" / f"{brain.root.name}-{key}"
    dest.mkdir(parents=True, exist_ok=True)
    for item in dest.iterdir():
        if item.name == "node_modules":
            continue
        shutil.rmtree(item) if item.is_dir() and not item.is_symlink() else item.unlink()
    for item in src.iterdir():
        if item.name in SKIP:
            continue
        if item.is_dir():
            shutil.copytree(item, dest / item.name, ignore=shutil.ignore_patterns(".quartz-cache"))
        else:
            shutil.copy2(item, dest / item.name)

    # The brain's own site files, where they differ from the template's.
    ensure_site_files(brain, src)
    own = site_dir(brain)
    for name, rel in SITE_FILES.items():
        mine = own / name
        if mine.is_file() and _sha(mine.read_bytes()) != _sha((src / rel).read_bytes()):
            shutil.copyfile(mine, dest / rel)
            print(f"Using {mine.relative_to(brain.root) if mine.is_relative_to(brain.root) else mine}", flush=True)
    _keep_base_styles(dest / SITE_FILES["custom.scss"])
    for ext in ("svg", "png"):   # the brain's own logo, top left
        logo = own / f"logo.{ext}"
        if logo.is_file():
            shutil.copyfile(logo, dest / "quartz" / "static" / f"logo.{ext}")
            break

    config = (dest / "quartz.config.ts").read_text(encoding="utf-8")
    config = _set(config, "pageTitle", json.dumps(brain.title))
    config = _set(config, "pageTitleSuffix", json.dumps(f" | {brain.title}"))
    config = _set(config, "baseUrl", json.dumps(str(brain.config.get("base_url") or "localhost")))
    # Pages written in Obsidian link by name ([[page]]) or by path from the vault root.
    config = re.sub(r'markdownLinkResolution:\s*"[a-z]+"', 'markdownLinkResolution: "shortest"', config)
    from brain import flat, structure
    if flat.is_flat(brain):
        # vault/private/ holds this computer's private notes (git ignores it, so it is never
        # on GitLab or the published site): shown when the site is built here.
        config = config.replace('ignorePatterns: ["private"', 'ignorePatterns: [".trash"')
    else:
        config = config.replace('ignorePatterns: ["private"', 'ignorePatterns: [".trash", "private"')
    (dest / "quartz.config.ts").write_text(config, encoding="utf-8", newline="\n")

    _write(dest / "quartz.layout.ts", _fitted_layout(brain, dest))

    db = structure.database_dir(brain)
    if db != "datasets":
        # The template's dashboard is written for vault/datasets/; point it at this brain's
        # database folder.
        for rel, old, new in (
                ("quartz.layout.ts", 'manifest: "datasets/aiida/index.json"', f'manifest: "{db}/aiida/index.json"'),
                ("quartz.layout.ts", 'slug === "datasets/index"', f'slug === "{db}/index"'),
                ("quartz/components/styles/dataset.scss", 'data-slug="datasets/index"', f'data-slug="{db}/index"'),
                ("quartz/components/DatasetDashboard.tsx", "vault/datasets/aiida", f"vault/{db}/aiida"),
                ("quartz/components/scripts/dataset.inline.ts", "vault/datasets/aiida", f"vault/{db}/aiida")):
            path = dest / rel
            text = path.read_text(encoding="utf-8")
            if old not in text:
                _note(f"the Database dashboard's folder ({rel})")
                continue
            path.write_text(text.replace(old, new), encoding="utf-8", newline="\n")
    _write(dest / PAGE_DATA, _page_data(brain))
    return dest


def _write(path: Path, text: str) -> None:
    """In one step, so that a program watching the file sees one change and never half a file."""
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(text, encoding="utf-8", newline="\n")
    try:
        os.replace(temp, path)
    except PermissionError:      # Windows, while the file is being read
        path.write_text(text, encoding="utf-8", newline="\n")
        temp.unlink(missing_ok=True)


def _fitted_layout(brain: Brain, dest: Path) -> str:
    """The build folder's layout with the top bar's tabs and the search suggestions of this brain."""
    layout = (dest / "quartz.layout.ts").read_text(encoding="utf-8")
    tabs = ",\n".join(f"    {{ label: {json.dumps(t['label'])}, slug: {json.dumps(t['slug'])}, "
                      f"match: {json.dumps(t['match'])}"
                      + (f", node: {json.dumps(t['node'])}" if t.get("node") else "") + " }"
                      for t in tabs_for(brain))
    layout, n = re.subn(r"tabs:\s*\[.*?\n  \],", f"tabs: [\n{tabs},\n  ],", layout, count=1, flags=re.S)
    if n != 1:
        _note("the top-bar tabs")
    words = [str(w) for w in brain.config.get("search_suggestions") or []]
    layout, n = re.subn(r"suggestions:\s*\[[^\]]*\]", lambda m: f"suggestions: {json.dumps(words)}",
                        layout, count=1)
    if n != 1:
        _note("the search suggestions")
    return layout


def _page_data(brain: Brain) -> str:
    """What the explorer, breadcrumbs and home graph are drawn from (kb-explorer.json)."""
    from brain import flat, structure
    labels = {s["folder"]: s.get("label") or s["folder"] for s in brain.sources()}
    rank = {name: i for i, name in enumerate(_top_folders(brain))}
    nodes = structure.head_nodes(brain)
    data: dict = {}
    if nodes and flat.is_flat(brain):
        # A flat brain looks as if it had folders: the explorer, breadcrumbs and home graph
        # are drawn from each page's nodes (`flat` below), under brain/<head node>/....
        # the folder holding everything is "Brain" in the explorer, whatever its page says
        labels = {flat.BRAIN: "Brain", **{f"{flat.BRAIN}/{n['name']}": n["title"] for n in nodes}}
        rank = {f"{flat.BRAIN}/{n['name']}": i for i, n in enumerate(nodes)}
        sidebar = str(brain.config.get("sidebar") or "nodes")
        if sidebar not in ("nodes", "directories"):
            raise BrainError(f"sidebar: {sidebar!r} in brain.yml: use nodes (the default) or directories")
        data["flat"] = {**flat.site_data(brain), "sidebar": sidebar}
        data["graph"] = {"links": bool((brain.config.get("graph") or {}).get("links", True))}
    elif nodes:
        # The home graph groups pages by head node, in brain.yml's order, named by title.
        labels = {structure.NODES: "Brain", **{structure.node_dir(n["name"]): n["title"] for n in nodes}}
        rank = {structure.node_dir(n["name"]): i for i, n in enumerate(nodes)}
    return json.dumps({"rank": rank, "labels": labels, **data}, indent=1)


# ------------------------------------------------------------------ while the site is served


def _written(brain: Brain) -> dict:
    """The files the page data comes from, with when each was last written."""
    files = [brain.root / "brain.yml", brain.root / "knowledge" / "relationships.json", *brain.vault.rglob("*.md")]
    out = {}
    for f in files:
        try:
            st = f.stat()
        except OSError:      # deleted or renamed just now
            continue
        out[str(f)] = (st.st_mtime_ns, st.st_size)
    return out


def refresh_data(brain: Brain, dest: Path) -> bool:
    """Write the page data again if it changed: Quartz writes the pages again from what it has
    parsed, and reloads the browser. What the layout holds (the tabs, the head nodes' names and
    order) needs a full build, which Quartz does when the layout file changes."""
    data = _page_data(brain)
    path, layout = dest / PAGE_DATA, dest / "quartz.layout.ts"
    before = path.read_text(encoding="utf-8")
    fitted = _fitted_layout(brain, dest)
    if data == before and fitted == layout.read_text(encoding="utf-8"):
        return False
    old, new = json.loads(before), json.loads(data)
    if data != before:
        _write(path, data)
    if fitted != layout.read_text(encoding="utf-8") or any(old.get(k) != new.get(k) for k in new if k != "flat"):
        _write(layout, fitted)
    return True


def _follow(brain: Brain, dest: Path, port: int, stop: threading.Event, every: float = 1.0) -> None:
    """While `brain site --serve` runs: nodes, links, page names and brain.yml follow, without a
    restart. Waits until the files are still, since `brain update` writes many."""
    while not _answers(port):            # Quartz notices changes once it serves
        if stop.wait(every):
            return
    stop.wait(2 * every)
    done, before, said = None, None, ""
    while not stop.wait(every):
        now = _written(brain)
        still, before = now == before, now
        if not still or now == done:
            continue
        done = now
        try:
            if refresh_data(project.load(brain.root), dest):
                print("Nodes, links or page names changed: the site follows.", flush=True)
            said = ""
        except Exception as exc:         # a page or brain.yml half written: the next save is tried again
            if str(exc) != said:
                said = str(exc)
                print(f"NOTE    the site keeps its nodes as they were: {exc}", flush=True)


def _answers(port: int) -> bool:
    try:
        with socket.create_connection(("localhost", port), timeout=1):
            return True
    except OSError:
        return False


def tabs_for(brain: Brain) -> list[dict]:
    """Brain (home), then one tab per top-level vault folder, Datasets last. A brain with
    head nodes has three tabs: Brain (the home page and every head node: they are one
    brain), Guide and Database."""
    from brain import structure
    if brain.config.get("tabs"):
        return _own_tabs(brain)
    nodes = structure.head_nodes(brain)
    tabs = [{"label": "Brain", "slug": "index", "match": ["index"]}]
    if nodes:
        from brain import flat
        tabs[0]["match"] += ([f"{flat.BRAIN}/", f"{flat.PRIVATE}/"] if flat.is_flat(brain)
                             else [f"{structure.NODES}/", f"{structure.INBOX}/"])
        for d, default in ((structure.contents_dir(brain), "Contents"), (structure.database_dir(brain), "Database")):
            if (brain.vault / d / "index.md").exists():
                tabs.append({"label": structure.page_title(brain, f"{d}/index.md", default),
                             "slug": f"{d}/index", "match": [f"{d}/"]})
        return tabs
    labels = {s["folder"]: s.get("label") or s["folder"] for s in brain.sources()}
    folders = _top_folders(brain)
    db = structure.database_dir(brain)
    for name in sorted((f for f in folders if f != db), key=str.lower):
        tabs.append({"label": labels.get(name) or name.replace("-", " ").capitalize(),
                     "slug": f"{name}/index", "match": [f"{name}/"]})
    if db in folders:
        tabs.append({"label": structure.page_title(brain, f"{db}/index.md", "Database"),
                     "slug": f"{db}/index", "match": [f"{db}/"]})
    return tabs


def _own_tabs(brain: Brain) -> list[dict]:
    """`tabs:` in brain.yml: each a name and the page it opens (a path in vault/, without
    .md), e.g. `- Projects: brain/projects`. The Brain tab (index) also covers the pages in
    vault/brain/ that no other tab claims; a tab for a node covers that node's pages."""
    from brain import flat, structure
    out = []
    for item in brain.config.get("tabs") or []:
        if isinstance(item, dict) and "label" in item:
            label, page = item["label"], item.get("page")
        elif isinstance(item, dict) and len(item) == 1:
            (label, page), = item.items()
        else:
            raise BrainError(f"tabs: {item!r} in brain.yml: write each tab as `- Name: page`, e.g. `- Projects: brain/projects`")
        page = str(page or "").strip().strip("/").removeprefix("vault/").removesuffix(".md")
        if (brain.vault / f"{page}.md").is_file():
            slug = page
        elif (brain.vault / page / "index.md").is_file():
            slug = f"{page}/index"
        else:
            raise BrainError(f"tabs: no page `{page}` in vault/ for the tab `{label}`")
        if slug == "index":
            match = ["index"] + ([f"{flat.BRAIN}/", f"{flat.PRIVATE}/"] if flat.is_flat(brain) else [])
        elif slug.endswith("/index"):
            match = [slug[:-len("index")]]
        else:
            match = [slug]
        tab = {"label": str(label), "slug": slug, "match": match}
        if flat.is_flat(brain) and slug.startswith(flat.BRAIN + "/"):
            from brain.pages import split_front_matter
            front, _ = split_front_matter((brain.vault / f"{page}.md").read_text(encoding="utf-8"))
            heads = {n["name"] for n in structure.head_nodes(brain)}
            if front.get("node") is True or flat.stem(f"{page}.md") in heads:
                tab["node"] = slug
        out.append(tab)
    return out


def _top_folders(brain: Brain) -> list[str]:
    if not brain.vault.is_dir():
        return []
    return sorted(p.name for p in brain.vault.iterdir()
                  if p.is_dir() and not p.name.startswith(".") and any(p.rglob("*.md")))


def _set(text: str, key: str, value: str) -> str:
    new, n = re.subn(rf'({key}:\s*)"[^"\n]*"', lambda m: m.group(1) + value, text, count=1)
    if n != 1:
        _note(f"{key} in quartz.config.ts")
    return new


BASE_STYLES = re.compile(r"""^\s*@(use|import)\s+["'](\./)?_?base(\.scss)?["']""", re.M)


def _keep_base_styles(scss: Path) -> None:
    """custom.scss is where the site's main styles (layout, fonts, text) are loaded, by its
    first line `@use "./base.scss";`. A theme brought in without that line would leave the
    site half-styled, so it is added to the build's copy (the brain's own file is left as is)."""
    text = scss.read_text(encoding="utf-8")
    if not BASE_STYLES.search(text):
        scss.write_text('@use "./base.scss";\n\n' + text, encoding="utf-8", newline="\n")
        print("NOTE    site/custom.scss does not load the main styles: building with "
              '`@use "./base.scss";` added at the top', flush=True)


def _note(what: str) -> None:
    """A site file without the line brain adjusts (a user's own file): build without it."""
    print(f"NOTE    could not set {what}: the site file does not have the usual line; "
          "building without it", flush=True)


def _node_modules(src: Path, dest: Path) -> None:
    """Link Quartz's npm packages into the build folder: the template's own, or one
    shared install per template version (installed on first use)."""
    link = dest / "node_modules"
    if link.exists():
        return
    target = src / "node_modules"
    if not target.is_dir():
        lock = (src / "package-lock.json").read_bytes()
        shared = _cache_root() / f"quartz-{hashlib.sha256(lock).hexdigest()[:12]}"
        target = shared / "node_modules"
        if not target.is_dir():
            shared.mkdir(parents=True, exist_ok=True)
            for name in ("package.json", "package-lock.json"):
                shutil.copy2(src / name, shared / name)
            print(f"Installing Quartz's packages once into {shared} ...", flush=True)
            npm = shutil.which("npm") or shutil.which("npm.cmd")
            if not npm or subprocess.run([npm, "ci", "--no-audit", "--no-fund"], cwd=shared).returncode != 0:
                shutil.rmtree(target, ignore_errors=True)
                raise BrainError(f"npm ci failed in {shared} (see above)")
    if sys.platform == "win32":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def _cache_root() -> Path:
    env = os.environ.get("BUILD_A_BRAIN_CACHE")
    return Path(env).expanduser() if env else Path.home() / ".cache" / "build-a-brain"
