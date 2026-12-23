"""`brain connect`: databases the brain reads results from.

aiida: each person connects their own AiiDA profile, where it runs, and lists what to
share: AiiDA groups (`group:<label>`) and folders the runs were submitted from
(`dir:<absolute path>`). `brain update` then writes their runs into
vault/datasets/aiida/<person>.json (what the Datasets dashboard draws) and <person>.md
(the same rows as a page that search and agents can cite). `brain sync` shares them.
Nothing is written back to AiiDA.

The export is found on its own: a workflow tool installed here can offer one under the
`build_a_brain.exporters` entry point (dftflow does), called as function(settings, share)
and returning the structure brain.aiida_export.collect returns. With none installed, the
built-in export (brain.aiida_export) lists each process in the shared groups with its
state, dates, formula and scalar outputs; it reads groups only, so sharing a folder needs
a tool's export. A connection can still name one, `exporter: package.module:function`.
"""

from __future__ import annotations

import fnmatch
import importlib
import json
import os
import re
import socket
from pathlib import Path

from brain.project import Brain, BrainError

DATASET_DIR = "datasets/aiida"  # a brain without `paths:` in brain.yml
EXPORTERS = "build_a_brain.exporters"  # entry point group a workflow tool offers its export under


def results_dir(brain: Brain) -> str:
    """Where AiiDA results go: <database folder>/aiida (vault/datasets/aiida by default)."""
    from brain import structure
    return f"{structure.database_dir(brain)}/aiida"


def connect_aiida(brain: Brain, *, profile: str, user: str, share: list[str] = (),
                  machine: str | None = None, cid: str | None = None,
                  exporter: str | None = None, groups: list[str] = (), dirs: list[str] = ()) -> str:
    """`groups` are AiiDA group labels, `dirs` folders runs were submitted from; `share`
    holds targets as given (a group label, a path, or `kind:value`)."""
    cid = cid or f"aiida-{_slug(user)}"
    targets = targets_from(share=share, groups=groups, dirs=dirs)
    old = next((c for c in brain.connections() if c.get("id") == cid), None)
    if not targets and old:
        targets = list(old.get("share") or [])    # reconfiguring keeps what is already shared
    exporter = exporter or (old or {}).get("exporter")
    check_exporter(targets, exporter, cid, machine)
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
        return f"connection {cid} {verb} (AiiDA profile {profile}, nothing shared yet). " \
               f"Share runs later with `brain push-results --group <group>` or `--dir <folder>` " \
               f"(a workflow tool can call it after submitting runs)."
    return f"connection {cid} {verb} (AiiDA profile {profile}, sharing {describe(targets)}). " \
           f"Run `brain update {cid}` where that profile runs, then `brain sync`."


def add_targets(conn: dict, targets: list[str]) -> list[str]:
    """Add targets to a connection's share list, skipping a group that a shared pattern
    already covers and a folder that is, or is inside, one already shared. Returns the
    targets added."""
    added = []
    shared = conn.setdefault("share", [])
    for t in targets:
        kind, _, value = t.partition(":")
        if kind == "group":
            labels = [s.partition(":")[2] for s in shared if s.startswith("group:")]
            covered = any(fnmatch.fnmatchcase(value, pat) for pat in labels)
        elif kind == "dir":
            covered = any(_inside(value, s.partition(":")[2]) for s in shared if s.startswith("dir:"))
        else:
            covered = t in shared
        if not covered:
            shared.append(t)
            added.append(t)
    check_exporter(shared, conn.get("exporter"), conn.get("id", "connection"), conn.get("machine"))
    return added


def elsewhere(conn: dict) -> str | None:
    """Why this connection is not refreshed here, or None: a shared brain lists everyone's
    AiiDA profiles, and each is on its owner's computer. Asked without starting AiiDA."""
    if conn.get("kind") != "aiida" or conn.get("machine") == socket.gethostname() or os.environ.get("AIIDA_PATH"):
        return None
    config = Path.home() / ".aiida" / "config.json"
    try:
        here = json.loads(config.read_text(encoding="utf-8")).get("profiles") or {}
    except FileNotFoundError:
        here = {}
    except (OSError, ValueError, AttributeError):
        return None
    if conn.get("profile") in here:
        return None
    return (f"{conn['id']}: skipped, {conn.get('user')}'s AiiDA profile {conn.get('profile')} is not on this "
            f"computer. They update it on theirs, and `brain sync` brings the results")


def refresh(brain: Brain, conn: dict, collect=None) -> str:
    """Write one connection's results into the vault. `collect` is for tests."""
    if conn.get("kind") != "aiida":
        raise BrainError(f"{conn.get('id')}: unknown kind {conn.get('kind')!r}")
    if not conn.get("share"):
        return f"{conn['id']}: no AiiDA groups or folders shared yet; nothing written"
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
    name = file_name(brain, conn)
    write_files(folder, name, data)
    n = len(data.get("processes", []))
    line = f"{conn['id']}: {n} processes -> vault/{results_dir(brain)}/{name}.md"
    if not n:
        line += (f" (nothing found in {', '.join(conn['share'])} in AiiDA profile {conn['profile']}: "
                 f"check the group labels or folders, and the exporter"
                 f"{' ' + conn['exporter'] if conn.get('exporter') else ''})")
    return line


def file_name(brain: Brain, conn: dict) -> str:
    """The person's name. Someone with a second AiiDA profile (two brains merged) has a file
    for each: the later connection's is named after its id, or they would replace each other."""
    name = _slug(conn["user"])
    for c in brain.connections():
        if c.get("id") == conn.get("id"):
            break
        if c.get("kind") == "aiida" and _slug(str(c.get("user") or "")) == name:
            return _slug(str(conn["id"]).removeprefix("aiida-"))
    return name


def join_results(mine: dict, theirs: dict) -> dict | None:
    """Two exports of one AiiDA profile as one: every run of both, the newer export's version
    of a run in both. None if they are of different profiles."""
    def source(data):
        s = data.get("source") or {}
        return s.get("profile"), s.get("machine")
    if source(mine) != source(theirs):
        return None
    old, new = sorted((mine, theirs), key=lambda d: str(d.get("generated") or ""))
    rows = {}
    for data in (old, new):
        for r in data.get("processes") or []:
            rows[str(r.get("uuid") or r.get("pk") or json.dumps(r, sort_keys=True))] = r
    out = {**new, "processes": sorted(rows.values(), key=lambda r: str(r.get("ctime") or ""), reverse=True)}
    groups = [g for d in (mine, theirs) for g in (d.get("source") or {}).get("groups") or []]
    if groups:
        out["source"] = {**(new.get("source") or {}), "groups": list(dict.fromkeys(groups))}
    return out


def installed_exporters() -> dict[str, str]:
    """{name: "module:function"} for every export a tool installed here offers."""
    from importlib.metadata import entry_points
    return {ep.name: ep.value for ep in entry_points(group=EXPORTERS)}


def exporter_name(exporter: str | None, cid: str = "connection") -> str | None:
    """The export a connection uses: the one it names, else the one a workflow tool
    installed here offers, else None (the built-in export)."""
    if exporter:
        return exporter
    found = installed_exporters()
    if len(found) > 1:
        raise BrainError(f"{cid}: several tools here offer an export ("
                         + ", ".join(f"{k} = {v}" for k, v in sorted(found.items()))
                         + "); pick one: `exporter: <module:function>` on the connection in brain.yml")
    return next(iter(found.values()), None)


def check_exporter(targets: list[str], exporter: str | None, cid: str,
                   machine: str | None = None) -> None:
    """The built-in export reads groups only: refuse a folder it could not find runs in.
    Only for a connection on this machine: the tools installed elsewhere are not known here."""
    if machine and machine != socket.gethostname():
        return
    folders = [t.partition(":")[2] for t in targets if t.startswith("dir:")]
    if folders and not exporter_name(exporter, cid):
        raise BrainError(f"{cid}: sharing a folder ({', '.join(folders)}) needs the export of the "
                         f"workflow tool that submitted its runs, and none is installed here "
                         f"(e.g. install dftflow next to build-a-brain). AiiDA groups can be "
                         f"shared without one (--group).")


def _exporter(conn: dict):
    name = exporter_name(conn.get("exporter"), conn["id"])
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


_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")


def _looks_like_path(arg: str) -> bool:
    return arg in (".", "..") or arg.startswith(("/", "~", "./", "../", ".\\", "..\\", "\\")) \
        or bool(_DRIVE.match(arg))


def folder(arg: str) -> str:
    """A folder as AiiDA records it: absolute, with `~` and symbolic links resolved (dftflow
    resolves the materials folder the same way before submitting). It need not still exist:
    runs submitted from a folder since removed can still be shared."""
    return str(Path(arg).expanduser().resolve())


def _target(arg: str) -> str:
    """`group:<label>` or `dir:<absolute path>`: a path (/..., ~/..., ./..., C:\\...) is a
    folder, anything else a group label; other prefixes (e.g. for a custom export) are kept."""
    if _looks_like_path(arg):
        return f"dir:{folder(arg)}"
    if arg.startswith("dir:"):
        return f"dir:{folder(arg[4:])}"
    if re.match(r"^[a-z]+:", arg):
        return arg
    return f"group:{arg}"


def targets_from(*, share=(), groups=(), dirs=()) -> list[str]:
    """Share-list entries for what was given, in order, without repeats."""
    out = [_target(s) for s in share or []] + [f"group:{g}" for g in groups or []] + \
          [f"dir:{folder(d)}" for d in dirs or []]
    return list(dict.fromkeys(out))


def describe(targets: list[str]) -> str:
    words = {"group": "group", "dir": "folder"}
    out = []
    for t in targets:
        kind, _, value = t.partition(":")
        out.append(f"{words.get(kind, kind)} {value}")
    return ", ".join(out)


def _inside(path: str, parent: str) -> bool:
    if path == parent:
        return True
    return any(path.startswith(parent.rstrip(sep) + sep) for sep in "/\\")
