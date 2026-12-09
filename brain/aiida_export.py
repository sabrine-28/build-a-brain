"""The built-in AiiDA export: one row per process in the shared groups.

Each row: pk, uuid, label, process_type, status (finished, failed, killed, excepted,
or the state of an unfinished process), exit_status, ctime, mtime, computer, group,
formula (from a StructureData input), and the process's scalar outputs: Int, Float,
Bool and Str outputs by link label, and the top-level numbers and strings of Dict
outputs as `<link label>.<key>`.

Needs aiida-core 2.x and a loaded profile (brain.connections.refresh loads it).
"""

from __future__ import annotations

import datetime as dt
import socket

SCHEMA = 3
MAX_DICT_KEYS = 40


def collect(settings: dict, share: list[str]) -> dict:
    from aiida.orm import Group, ProcessNode, QueryBuilder

    rows, seen = [], {}
    for target in share:
        kind, _, label = target.partition(":")
        if kind != "group":
            raise ValueError(f"the built-in export shares AiiDA groups only, not {target!r}")
        qb = QueryBuilder()
        qb.append(Group, filters={"label": label}, tag="group")
        qb.append(ProcessNode, with_group="group", project=["*"])
        for (node,) in qb.iterall():
            if node.pk in seen:
                seen[node.pk]["group"] += f", {label}"
                continue
            row = _row(node)
            row["group"] = label
            seen[node.pk] = row
            rows.append(row)
    rows.sort(key=lambda r: r.get("ctime") or "", reverse=True)
    return {
        "schema": SCHEMA,
        "dataset": "aiida-calculations",
        "title": f"AiiDA runs of {settings['user']}",
        "user": settings["user"],
        "generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "sample": False,
        "source": {"profile": settings["profile"],
                   "machine": settings.get("machine") or socket.gethostname(),
                   "groups": [t.partition(":")[2] for t in share]},
        "processes": rows,
    }


def _row(node) -> dict:
    row = {
        "pk": node.pk,
        "uuid": node.uuid,
        "label": node.label or "",
        "process_type": node.process_label or "",
        "status": _status(node),
        "exit_status": node.exit_status,
        "ctime": node.ctime.isoformat(timespec="seconds") if node.ctime else None,
        "mtime": node.mtime.isoformat(timespec="seconds") if node.mtime else None,
    }
    computer = getattr(node, "computer", None)
    if computer is not None:
        row["computer"] = computer.label
    formula = _formula(node)
    if formula:
        row["formula"] = formula
    row.update(_outputs(node))
    return row


def _status(node) -> str:
    if node.is_finished_ok:
        return "finished"
    if node.is_failed:
        return "failed"
    if node.is_excepted:
        return "excepted"
    if node.is_killed:
        return "killed"
    state = node.process_state
    return state.value if state is not None else "unknown"


def _formula(node) -> str:
    from aiida.orm import StructureData
    for link in node.base.links.get_incoming().all():
        if isinstance(link.node, StructureData):
            return link.node.get_formula(mode="hill")
    return ""


def _outputs(node) -> dict:
    from aiida.common.links import LinkType
    from aiida.orm import Bool, Dict, Float, Int, Str

    out = {}
    links = node.base.links.get_outgoing(link_type=(LinkType.CREATE, LinkType.RETURN)).all()
    for link in links:
        value, name = link.node, link.link_label
        if isinstance(value, (Int, Float, Bool, Str)):
            out[name] = value.value
        elif isinstance(value, Dict):
            items = [(k, v) for k, v in value.get_dict().items() if _scalar(v)]
            for k, v in items[:MAX_DICT_KEYS]:
                out[f"{name}.{k}"] = v
    return out


def _scalar(v) -> bool:
    return isinstance(v, (bool, int, float)) or (isinstance(v, str) and len(v) <= 80)
