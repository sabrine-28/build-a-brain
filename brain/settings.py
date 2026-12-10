"""Personal settings: where `brain build` creates new brains.

Kept in your home folder, never in a brain (a brain's brain.yml is shared with everyone
who clones it):

    ~/.config/build-a-brain/config.yml     (BUILD_A_BRAIN_CONFIG points elsewhere)

    gitlab: https://gitlab.example.com     GitLab address
    group: my-group                        account or group new brains go into
    runner_tag: my-runner                  CI runner tag for publishing sites (optional)
    pages: pages.example.com               GitLab Pages domain: site addresses are
                                           https://<group>.<pages>/<project>/

No token: `brain build` creates the GitLab project by pushing to a new address, with
the sign-in git already uses on this computer.
"""

from __future__ import annotations

import os
from pathlib import Path

import yaml

from brain.project import BrainError

KEYS = {
    "gitlab": "GitLab address, e.g. https://gitlab.example.com",
    "group": "account or group new brains are created in",
    "runner_tag": "CI runner tag used to publish brain sites (optional)",
    "pages": "GitLab Pages domain, e.g. pages.example.com (works out each brain's site address)",
}


def path() -> Path:
    env = os.environ.get("BUILD_A_BRAIN_CONFIG")
    return Path(env).expanduser() if env else Path.home() / ".config" / "build-a-brain" / "config.yml"


def load() -> dict:
    p = path()
    if not p.is_file():
        return {}
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise BrainError(f"{p} could not be read: {exc}") from exc
    if not isinstance(data, dict):
        raise BrainError(f"{p} must be a mapping")
    return data


def _save(data: dict) -> None:
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    header = "# build-a-brain personal settings (`brain config`). Not shared.\n"
    p.write_text(header + yaml.safe_dump(data, sort_keys=False), encoding="utf-8", newline="\n")


def results() -> list[dict]:
    """Brains this machine shares AiiDA results with: [{repo, id}], from connect --repo."""
    return [r for r in load().get("results") or [] if isinstance(r, dict) and r.get("repo")]


def remember_results(repo: str, cid: str) -> None:
    data = load()
    entries = [r for r in data.get("results") or [] if not (r.get("repo") == repo and r.get("id") == cid)]
    data["results"] = entries + [{"repo": repo, "id": cid}]
    _save(data)


def forget_results(repo: str) -> int:
    data = load()
    before = data.get("results") or []
    data["results"] = [r for r in before if r.get("repo") != repo]
    _save(data)
    return len(before) - len(data["results"])


def set_value(key: str, value: str) -> str:
    if key not in KEYS:
        raise BrainError(f"unknown setting `{key}`; known: {', '.join(KEYS)}")
    data = load()
    if value in ("", "-"):
        data.pop(key, None)
    else:
        data[key] = value.rstrip("/") if key == "gitlab" else value
    _save(data)
    return f"{key} = {data.get(key, '(unset)')}  ({path()})"


def show() -> list[str]:
    data = load()
    out = [f"Settings file: {path()}"]
    for key, help_text in KEYS.items():
        out.append(f"  {key:<11} {data.get(key, '(unset)'):<40} {help_text}")
    for r in results():
        out.append(f"  results     {r['repo']}  (connection {r.get('id')})")
    return out
