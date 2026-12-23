"""A brain project: the folder holding brain.yml, brain.lock and vault/.

    brain.yml    settings people write: title, sources, connections
    brain.lock   what `brain` last imported from each source (written only by brain)
    vault/       the brain itself: Markdown pages, an Obsidian vault and the site's content
    .brain/      local cache (source clones, the Quartz build folder, private.lock: brain.lock's
                 entries for vault/private/); never committed
    public/      the built site; never committed
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import yaml

CONFIG = "brain.yml"
LOCK = "brain.lock"
VAULT = "vault"
CACHE = ".brain"
PRIVATE_FOLDER = "private"                # vault/private/: git-ignored notes
PRIVATE_LOCK = f"{CACHE}/private.lock"    # brain.lock's entries for them, on this computer only


class BrainError(Exception):
    """A problem the person can fix; the message says how."""


@dataclass
class Brain:
    root: Path
    config: dict = field(default_factory=dict)
    lock: dict = field(default_factory=dict)

    @property
    def vault(self) -> Path:
        return self.root / VAULT

    @property
    def cache(self) -> Path:
        return self.root / CACHE

    @property
    def title(self) -> str:
        return str(self.config.get("title") or self.root.name)

    def sources(self) -> list[dict]:
        return list(self.config.get("sources") or [])

    def source(self, sid: str) -> dict | None:
        return next((s for s in self.sources() if s.get("id") == sid), None)

    def connections(self) -> list[dict]:
        return list(self.config.get("connections") or [])

    def connection(self, cid: str) -> dict | None:
        return next((c for c in self.connections() if c.get("id") == cid), None)

    def save_config(self) -> None:
        text = CONFIG_HEADER + yaml.safe_dump(self.config, sort_keys=False, allow_unicode=True, width=100)
        (self.root / CONFIG).write_text(text, encoding="utf-8", newline="\n")

    def save_lock(self) -> None:
        shared, private = split_private(self.lock)
        text = json.dumps(shared, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
        (self.root / LOCK).write_text(text, encoding="utf-8", newline="\n")
        path = self.root / PRIVATE_LOCK
        if private:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(private, indent=1, sort_keys=True, ensure_ascii=False) + "\n",
                            encoding="utf-8", newline="\n")
        elif path.is_file():
            path.unlink()


def _is_private(key) -> bool:
    return isinstance(key, str) and key.lstrip("/").startswith(PRIVATE_FOLDER + "/")


def split_private(lock: dict) -> tuple[dict, dict]:
    """brain.lock is shared; what brain remembers about files in vault/private/ (a note's
    fingerprint, its suggested nodes, a harvested file) would name them there, and differ
    from one person to the next. Entries keyed by a `private/...` path, in any table, go to
    .brain/private.lock on this computer instead."""
    shared, private = {}, {}
    for name, table in lock.items():
        if isinstance(table, dict) and any(_is_private(k) for k in table):
            shared[name] = {k: v for k, v in table.items() if not _is_private(k)}
            private[name] = {k: v for k, v in table.items() if _is_private(k)}
        else:
            shared[name] = table
    return shared, private


def merge_private(lock: dict, private: dict) -> dict:
    for name, table in private.items():
        if isinstance(table, dict):
            merged = lock.get(name) if isinstance(lock.get(name), dict) else {}
            lock[name] = {**merged, **{k: v for k, v in table.items() if _is_private(k)}}
    return lock


CONFIG_HEADER = """\
# Brain settings. Edit freely; `brain` keeps this file's keys but not its comments.
#
# title        name of the brain (site title)
# base_url     where the site is published, without https:// (blank: local only)
# theme        an Obsidian community theme for the site, e.g. Pink Muted Rose (`brain site --theme`)
# layout       flat: every page in vault/brain/, in nodes by its front matter (`nodes:`);
#   without it, a brain organised by folders (`brain flatten` converts it)
# head_nodes   the brain's top-level nodes (`brain build --configure`); flat: vault/brain/<name>.md
#   name, title (tab name; default from the name), description (what belongs there: an
#   AI assistant following AGENTS.md uses it to place pages)
# graph        flat: {links: false} draws only reviewed connections and nodes on the home graph
# publish      PDFs under vault/raw/ to share although they look like papers without an
#   open-access licence (brain update keeps those in vault/private/ otherwise)
# site_folder  the brain's site files (quartz.config.ts, quartz.layout.ts, custom.scss) in a
#   folder of your own (default: site/ in the brain); `brain site --customize <file>` fills it
# sidebar      flat: nodes (default: the sidebar and breadcrumbs follow nodes) or directories
#   (the folders under vault/brain/, e.g. notes that follow vault/raw/'s folders)
# paths        folder names: contents (default contents), database (default database);
#   change one and `brain update` renames the folder, links following
# task_limit   how many tasks of each kind `brain update` lists (default 30)
# sources      wikis and repositories pages were imported from (`brain add`)
#   id, url, folder (vault folder the pages went into), label, wiki_urls (links
#   starting with these are rewritten to the imported copy), exclude (pages "Page",
#   folders "Folder/" or patterns not imported; also applies to `brain update`),
#   place (where `brain update` puts pages new in the source: {"Folder/" or pattern:
#   vault folder}; without a rule, next to the pages beside them, else in inbox/ once
#   the source's own folder is no longer used)
# connections  databases the brain reads from (`brain connect`)
#   aiida: profile, user, share (AiiDA groups), exporter (optional)
"""


def find_brain(start: Path | None = None) -> Path:
    here = (start or Path.cwd()).resolve()
    for candidate in [here, *here.parents]:
        if (candidate / CONFIG).is_file():
            return candidate
    raise BrainError(f"No brain found at or above {here}. Create one with `brain init <folder>`.")


def load(root: Path | None = None) -> Brain:
    root = find_brain(root)
    try:
        config = yaml.safe_load((root / CONFIG).read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise BrainError(f"{CONFIG} could not be read: {exc}") from exc
    if not isinstance(config, dict):
        raise BrainError(f"{CONFIG} must be a mapping")
    lock_path = root / LOCK
    try:
        lock = json.loads(lock_path.read_text(encoding="utf-8")) if lock_path.is_file() else {}
    except ValueError as exc:
        raise BrainError(f"{LOCK} could not be read: {exc}. After a `brain sync` that stopped, run `brain sync` "
                         f"again: it repairs the file") from exc
    private_path = root / PRIVATE_LOCK
    if private_path.is_file():
        try:
            merge_private(lock, json.loads(private_path.read_text(encoding="utf-8")))
        except (ValueError, AttributeError):
            pass   # a damaged local file: brain rebuilds it on the next update
    return Brain(root, config, lock)


def git(folder: Path, *args: str, check: bool = False) -> subprocess.CompletedProcess:
    proc = subprocess.run(["git", "-c", "core.quotePath=false", "-c", "core.longpaths=true",
                           "-C", str(folder), *args],
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          stdin=subprocess.DEVNULL)
    if check and proc.returncode != 0:
        raise BrainError(f"git {' '.join(args)} failed:\n{(proc.stderr or proc.stdout).strip()}")
    return proc
