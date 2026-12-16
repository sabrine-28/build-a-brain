"""`brain connect`: databases the brain reads results from.

aiida: each person connects their own AiiDA profile, where it runs, and lists the AiiDA
groups to share. `brain update` then writes their runs into
vault/datasets/aiida/<person>.json (what the Datasets dashboard draws) and <person>.md
(the same rows as a page that search and agents can cite). `brain sync` shares them.
Nothing is written back to AiiDA.

The built-in export (brain.aiida_export) lists each process in the shared groups with its
state, dates, formula and scalar outputs. A connection can name its own export instead,
`exporter: package.module:function`, called as function(settings, share) and returning
the same structure.
"""

from __future__ import annotations

import importlib
import json
import re
from pathlib import Path

from brain.project import Brain, BrainError

DATASET_DIR = "datasets/aiida"  # a brain without `paths:` in brain.yml


def results_dir(brain: Brain) -> str:
    """Where AiiDA results go: <database folder>/aiida (vault/datasets/aiida by default)."""
    from brain import structure
    return f"{structure.database_dir(brain)}/aiida"


def connect_aiida(brain: Brain, *, profile: str, user: str, share: list[str],
                  machine: str | None = None, cid: str | None = None,
                  exporter: str | None = None) -> str:
    cid = cid or f"aiida-{_slug(user)}"
    targets = [_target(s) for s in share or []]
    old = next((c for c in brain.connections() if c.get("id") == cid), None)
    if not targets and old:
        targets = list(old.get("share") or [])    # reconfiguring keeps the groups already shared
    entry = {"id": cid, "kind": "aiida", "profile": profile, "user": user, "share": targets}
    if machine:
        entry["machine"] = machine
    if exporter:
        entry["exporter"] = exporter
    conns = [c for c in brain.connections() if c.get("id") != cid]
    replaced = len(conns) != len(brain.connections())
    brain.config["connections"] = conns + [entry]
    brain.save_config()
    verb = "updated" if replaced else "added"
    if not targets:
        return f"connection {cid} {verb} (AiiDA profile {profile}, no groups shared yet). " \
               f"Share one later with `brain push-results --add-group <group>` (dftflow run does)."
    return f"connection {cid} {verb} (AiiDA profile {profile}, {len(targets)} shared). " \
           f"Run `brain update {cid}` where that profile runs, then `brain sync`."


def refresh(brain: Brain, conn: dict, collect=None) -> str:
    """Write one connection's results into the vault. `collect` is for tests."""
    if conn.get("kind") != "aiida":
        raise BrainError(f"{conn.get('id')}: unknown kind {conn.get('kind')!r}")
    if not conn.get("share"):
        return f"{conn['id']}: no AiiDA groups shared yet; nothing written"
    settings = {"user": conn["user"], "profile": conn["profile"], "machine": conn.get("machine"),
                "share": conn["share"]}
    if collect is None:
        try:
            from aiida import load_profile
        except ImportError as exc:
            raise BrainError(f"{conn['id']}: needs aiida-core installed here "
                             f"(pip install 'build-a-brain[aiida]'). Run `brain update` where the "
                             f"AiiDA profile lives.") from exc
        try:
            load_profile(conn["profile"], allow_switch=True)
        except Exception as exc:  # aiida raises several kinds for a missing profile
            raise BrainError(f"{conn['id']}: could not load AiiDA profile {conn['profile']}: {exc}") from exc
        collect = _exporter(conn)
    data = collect(settings, conn["share"])
    folder = brain.vault / results_dir(brain)
    write_files(folder, _slug(conn["user"]), data)
    return f"{conn['id']}: {len(data.get('processes', []))} processes -> vault/{results_dir(brain)}/{_slug(conn['user'])}.md"


def _exporter(conn: dict):
    name = conn.get("exporter")
    if not name:
        from brain import aiida_export
        return aiida_export.collect
    module, _, func = name.partition(":")
    try:
        return getattr(importlib.import_module(module), func or "collect")
    except (ImportError, AttributeError) as exc:
        raise BrainError(f"{conn['id']}: exporter {name} could not be loaded: {exc}") from exc


def write_manifest(folder: Path) -> None:
    """index.json lists every person's file: the dashboard reads it. `brain site` writes it
    when it builds; it is not committed, so people sharing results never conflict on it."""
    files = sorted(p.name for p in folder.glob("*.json") if p.name != "index.json")
    (folder / "index.json").write_text(json.dumps({"files": files}) + "\n", encoding="utf-8", newline="\n")


MD_COLUMNS = [("pk", "PK"), ("label", "Label"), ("formula", "Formula"), ("process_type", "Process"),
              ("status", "Status"), ("ctime", "Created")]


def write_files(folder: Path, name: str, data: dict) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.json").write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n",
                                         encoding="utf-8", newline="\n")
    head = "| " + " | ".join(t for _, t in MD_COLUMNS) + " |\n|" + "---|" * len(MD_COLUMNS)
    rows = "\n".join("| " + " | ".join(_cell(p.get(k)) for k, _ in MD_COLUMNS) + " |"
                     for p in data.get("processes", []))
    source = data.get("source", {})
    intro = (f"Runs shared from AiiDA profile `{source.get('profile', '')}`"
             f"{' on ' + source['machine'] if source.get('machine') else ''}, "
             f"updated {data.get('generated', '')}. The dashboard on the Datasets page has every column.")
    (folder / f"{name}.md").write_text(
        f"---\ntitle: {json.dumps(data.get('user', name))}\n---\n\n{intro}\n\n{head}\n{rows}\n",
        encoding="utf-8", newline="\n")


def _cell(value) -> str:
    text = "" if value is None else str(value)
    return text[:19].replace("T", " ") if re.match(r"\d{4}-\d\d-\d\dT", text) else text.replace("|", "\\|")


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "unknown"


def _target(arg: str) -> str:
    """'group:<label>'; other prefixes (e.g. from a custom exporter) are kept as given."""
    if re.match(r"^[a-z]+:", arg):
        return arg
    return f"group:{arg}"
