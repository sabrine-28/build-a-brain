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
import subprocess
import sys
from pathlib import Path

from brain.project import Brain, BrainError

SKIP = {"node_modules", "public", "docs", ".quartz-cache", "kb-explorer.json", ".github"}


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
    npx = shutil.which("npx") or shutil.which("npx.cmd")
    out = brain.root / "public"
    cmd = [npx, "quartz", "build", "-d", str(brain.vault), "-o", str(out)]
    if serve:
        cmd += ["--serve", "--port", str(port)]
        print(f"Serving at http://localhost:{port} (Ctrl+C to stop)", flush=True)
    proc = subprocess.run(cmd, cwd=dest)
    if proc.returncode != 0:
        raise BrainError("Quartz build failed (see above)")
    return f"Site built in {out}"


def _datasets_manifest(brain: Brain) -> None:
    """Write the Datasets list for the build, and keep it out of git."""
    from brain.connections import results_dir, write_manifest
    folder = brain.vault / results_dir(brain)
    if not folder.is_dir():
        return
    write_manifest(folder)
    rel = f"vault/{results_dir(brain)}/index.json"
    ignore = brain.root / ".gitignore"
    text = ignore.read_text(encoding="utf-8") if ignore.exists() else ""
    if rel not in text.splitlines():
        lines = text.rstrip("\n") + "\n# The Datasets list, written by `brain site`\n" + rel + "\n"
        ignore.write_text(lines, encoding="utf-8", newline="\n")
    from brain.project import git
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

    config = (dest / "quartz.config.ts").read_text(encoding="utf-8")
    config = _set(config, "pageTitle", json.dumps(brain.title))
    config = _set(config, "pageTitleSuffix", json.dumps(f" | {brain.title}"))
    config = _set(config, "baseUrl", json.dumps(str(brain.config.get("base_url") or "localhost")))
    # Pages written in Obsidian link by name ([[page]]) or by path from the vault root.
    config = re.sub(r'markdownLinkResolution:\s*"[a-z]+"', 'markdownLinkResolution: "shortest"', config)
    config = config.replace('ignorePatterns: ["private"', 'ignorePatterns: [".trash", "private"')
    (dest / "quartz.config.ts").write_text(config, encoding="utf-8", newline="\n")

    layout = (dest / "quartz.layout.ts").read_text(encoding="utf-8")
    tabs = ",\n".join(f"    {{ label: {json.dumps(t['label'])}, slug: {json.dumps(t['slug'])}, "
                      f"match: {json.dumps(t['match'])} }}" for t in tabs_for(brain))
    layout, n = re.subn(r"tabs:\s*\[.*?\n  \],", f"tabs: [\n{tabs},\n  ],", layout, count=1, flags=re.S)
    if n != 1:
        raise BrainError("could not find the top-bar tabs in quartz.layout.ts")
    words = [str(w) for w in brain.config.get("search_suggestions") or []]
    layout, n = re.subn(r"suggestions:\s*\[[^\]]*\]", lambda m: f"suggestions: {json.dumps(words)}",
                        layout, count=1)
    if n != 1:
        raise BrainError("could not find the search suggestions in quartz.layout.ts")
    (dest / "quartz.layout.ts").write_text(layout, encoding="utf-8", newline="\n")

    from brain import structure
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
                raise BrainError(f"could not point the dashboard at vault/{db}/ ({rel})")
            path.write_text(text.replace(old, new), encoding="utf-8", newline="\n")
    labels = {s["folder"]: s.get("label") or s["folder"] for s in brain.sources()}
    rank = {name: i for i, name in enumerate(_top_folders(brain))}
    nodes = structure.head_nodes(brain)
    if nodes:
        # The home graph groups pages by head node, in brain.yml's order, named by title.
        labels = {structure.node_dir(n["name"]): n["title"] for n in nodes}
        rank = {structure.node_dir(n["name"]): i for i, n in enumerate(nodes)}
    (dest / "kb-explorer.json").write_text(json.dumps({"rank": rank, "labels": labels}, indent=1),
                                           encoding="utf-8")
    return dest


def tabs_for(brain: Brain) -> list[dict]:
    """Brain (home), then one tab per top-level vault folder, Datasets last. A brain with
    head nodes has three tabs: Brain (the home page and every head node: they are one
    brain), Guide and Database."""
    from brain import structure
    nodes = structure.head_nodes(brain)
    tabs = [{"label": "Brain", "slug": "index", "match": ["index"]}]
    if nodes:
        tabs[0]["match"] += [f"{structure.NODES}/", f"{structure.INBOX}/"]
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


def _top_folders(brain: Brain) -> list[str]:
    if not brain.vault.is_dir():
        return []
    return sorted(p.name for p in brain.vault.iterdir()
                  if p.is_dir() and not p.name.startswith(".") and any(p.rglob("*.md")))


def _set(text: str, key: str, value: str) -> str:
    new, n = re.subn(rf'({key}:\s*)"[^"\n]*"', lambda m: m.group(1) + value, text, count=1)
    if n != 1:
        raise BrainError(f"could not set {key} in quartz.config.ts")
    return new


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
