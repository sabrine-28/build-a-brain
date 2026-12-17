"""Work on a brain without cloning it: a small hidden copy in the user cache.

For people who only share AiiDA results. `brain connect aiida --repo <url>` and
`brain push-results --repo <url>` keep a shallow, sparse copy of the brain in
~/.cache/build-a-brain/brains/: only the files at the top (brain.yml, brain.lock),
the vault's home page and vault/datasets/, no history. Each run fetches the newest
commit, discards anything local (results are written again from AiiDA every time),
writes this person's results, commits and pushes; if someone pushed in between, it
starts again (three tries). Each person only writes their own results files, so pushes
do not conflict.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import socket
import sys
from pathlib import Path

from brain import connections, project, settings
from brain.project import BrainError, git

SPARSE = ["vault/datasets"]
TRIES = 3


def cache_dir(url: str) -> Path:
    from brain.site import _cache_root
    name = re.sub(r"(\.git)?/*$", "", url.rstrip("/")).rsplit("/", 1)[-1] or "brain"
    key = hashlib.sha1(url.strip().lower().encode()).hexdigest()[:10]
    return _cache_root() / "brains" / f"{name}-{key}"


def checkout(url: str) -> Path:
    """The hidden copy of the brain at `url`, at its newest commit."""
    path = cache_dir(url)
    if not (path / ".git").exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        proc = git(path.parent, "clone", "--quiet", "--depth", "1", "--filter=blob:none", "--sparse",
                   url, path.name)
        if proc.returncode != 0:
            raise BrainError(f"could not reach the brain at {url}:\n{(proc.stderr or proc.stdout).strip()}")
        git(path, "sparse-checkout", "set", *SPARSE, check=True)
    else:
        branch = _branch(path)
        proc = git(path, "fetch", "--quiet", "--depth", "1", "origin", branch)
        if proc.returncode != 0:
            raise BrainError(f"could not fetch the brain from {url}:\n{(proc.stderr or proc.stdout).strip()}")
        git(path, "reset", "--quiet", "--hard", "FETCH_HEAD", check=True)
    if not (path / project.CONFIG).is_file():
        raise BrainError(f"{url} is not a brain (no {project.CONFIG})")
    sparse = _sparse(path)
    if sparse != SPARSE:  # the brain's database folder is not vault/datasets
        git(path, "sparse-checkout", "set", *sparse, check=True)
    return path


def _sparse(path: Path) -> list[str]:
    from brain import structure
    return [f"vault/{structure.database_dir(project.load(path))}"]


def _branch(path: Path) -> str:
    return git(path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() or "main"


def _cycle(url: str, apply, message: str) -> list[str]:
    """Fetch, apply(brain) -> lines, commit, push; again if the push was rejected."""
    for attempt in range(1, TRIES + 1):
        path = checkout(url)
        lines = apply(project.load(path))
        git(path, "add", "-A", "--", project.CONFIG, *_sparse(path), check=True)
        if not git(path, "diff", "--cached", "--name-only").stdout.strip():
            return lines + ["nothing new to share"]
        git(path, "commit", "--quiet", "-m", message, check=True)
        push = git(path, "push", "--quiet", "origin", f"HEAD:{_branch(path)}")
        if push.returncode == 0:
            return lines + [f"shared with {url}"]
        if attempt == TRIES or "rejected" not in (push.stderr + push.stdout) and \
                "fetch first" not in (push.stderr + push.stdout):
            raise BrainError(f"could not push to {url}:\n{(push.stderr or push.stdout).strip()}")
    return []


def connect(url: str, *, profile: str, user: str, share: list[str] = (), machine: str | None = None,
            cid: str | None = None, exporter: str | None = None, collect=None,
            configure: bool = False, groups: list[str] = (), dirs: list[str] = ()) -> list[str]:
    """Connect this machine's AiiDA profile to the brain at `url` and remember the brain here.
    `groups` are AiiDA group labels and `dirs` folders runs were submitted from (`share`:
    either, as given). With `configure`, only the connection is saved and pushed: no
    results are exported, and AiiDA need not be installed yet."""
    machine = machine or socket.gethostname()

    def apply(brain):
        out = [connections.connect_aiida(brain, profile=profile, user=user, share=share,
                                         machine=machine, cid=cid, exporter=exporter,
                                         groups=groups, dirs=dirs)]
        conn = brain.connections()[-1]
        chosen.append(conn["id"])
        if not configure:
            out.append(connections.refresh(project.load(brain.root), conn, collect=collect))
        return out
    chosen: list[str] = []
    lines = _cycle(url, apply, f"Connect AiiDA: {user} ({machine})")
    if chosen:
        settings.remember_results(url, chosen[-1])
    return lines + [f"Remembered on this machine: `brain push-results` (from cron, or with --group "
                    f"<group> / --dir <folder> to share more runs) now pushes to {url} and every other "
                    f"brain this machine is connected to"] + cron_hint(url)


def in_container() -> bool:
    return Path("/.dockerenv").exists() or Path("/run/.containerenv").exists()


def cron_hint(url: str) -> list[str]:
    """The crontab line that keeps the Datasets page up to date (runs that finish later)."""
    exe = shutil.which("brain") or str(Path(sys.argv[0]).resolve())
    out = ["", "To keep finished runs up to date, add this to crontab (`crontab -e`):"]
    if in_container():
        out += [f"  on the HOST, not in this container ({socket.gethostname()} is its id here):",
                f"  */5 * * * *  docker exec {socket.gethostname()} bash -lc '{exe} push-results' "
                f">> ~/brain-results.log 2>&1"]
    else:
        out += [f"  */5 * * * *  {exe} push-results >> ~/brain-results.log 2>&1"]
    if url.startswith(("http://", "https://")):
        out += ["Cron cannot type a password: use git's stored sign-in, or connect with the brain's SSH "
                "address (git@host:group/brain.git) instead."]
    return out


def push_results(url: str, ids: list[str] | None = None, collect=None,
                 add_share: list[str] | None = None, groups: list[str] = (),
                 dirs: list[str] = ()) -> list[str]:
    """Refresh and push this machine's results to the brain at `url`. `groups` (AiiDA group
    labels) and `dirs` (folders runs were submitted from) are added to the chosen
    connections' share lists first, e.g. what was just submitted, or runs that already
    exist; `add_share` takes either as `group:<label>` / `dir:<path>` (a bare name is a group)."""
    targets = connections.targets_from(share=add_share, groups=groups, dirs=dirs)
    host = socket.gethostname()

    def apply(brain):
        conns = [c for c in brain.connections() if c.get("kind") == "aiida"]
        chosen = [c for c in conns if c["id"] in ids] if ids else \
                 [c for c in conns if c.get("machine") == host]
        if not chosen:
            known = ", ".join(f"{c['id']} ({c.get('machine', '?')})" for c in conns) or "none"
            raise BrainError(f"no AiiDA connection for this machine ({host}) in {url}; connections: "
                             f"{known}. Use --id, or `brain connect aiida --repo {url} ...` first")
        out = []
        for c in chosen:
            added = connections.add_targets(c, targets)
            if added:
                out.append(f"{c['id']}: now sharing {connections.describe(added)}")
        if out:
            brain.save_config()
        return out + [connections.refresh(brain, c, collect=collect) for c in chosen]
    return _cycle(url, apply, f"Results: {host}")


def push_remembered(collect=None, add_share: list[str] | None = None, groups: list[str] = (),
                    dirs: list[str] = ()) -> list[str]:
    """push_results for every brain this machine connected to with `connect --repo`."""
    entries = settings.results()
    if not entries:
        raise BrainError("this machine shares results with no brain yet: "
                         "`brain connect aiida --repo <url> ...` first, or give --repo")
    out = []
    by_repo: dict[str, list[str]] = {}
    for r in entries:
        by_repo.setdefault(r["repo"], []).append(r["id"])
    for repo, ids in by_repo.items():
        try:
            out += [f"{repo}: {line}" for line in push_results(repo, ids=ids, collect=collect,
                                                                  add_share=add_share, groups=groups,
                                                                  dirs=dirs)]
        except BrainError as exc:
            out.append(f"{repo}: ERROR {exc}")
    return out
