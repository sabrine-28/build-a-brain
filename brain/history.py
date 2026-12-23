"""Local, content-addressed checkpoints for CLI operations that change a brain (update, sync,
move, flatten, share, prune, merge).

Checkpoints are private to this clone, outside the published vault. Undo never
force-pushes and never changes the source repositories or connected databases.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import stat
import time
import uuid

from brain import timing
from brain.project import Brain, BrainError, git


def load(root=None):
    """Recovery must work even when an action damaged/deleted brain.yml or lock."""
    here = Path(root or Path.cwd()).resolve()
    for candidate in (here, *here.parents):
        if (candidate / "brain.yml").is_file() or (candidate / ".brain/history").is_dir():
            return Brain(candidate)
    raise BrainError(f"No brain or checkpoint history found at or above {here}")


def _directory(brain):
    return brain.cache / "history"


def _atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        temp.write_bytes(data)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _save(brain, record):
    _atomic(_directory(brain) / (record["id"] + ".json"),
            json.dumps(record, indent=2).encode("utf8"))


def _blob(brain, data):
    digest = hashlib.sha256(data).hexdigest()
    path = _directory(brain) / "objects" / digest
    if not path.exists():
        _atomic(path, data)
    return digest


def _read_blob(brain, digest):
    if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        raise BrainError("Invalid checkpoint object identifier")
    path = _directory(brain) / "objects" / digest
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise BrainError(f"Missing or damaged checkpoint object: {digest}")
    return path.read_bytes()


def _path(brain, name):
    p = brain.root / name
    if Path(name).is_absolute() or ".." in Path(name).parts or not name:
        raise BrainError(f"Unsafe checkpoint path: {name}")
    if Path(name).parts[0] in (".git", ".brain", "public"):
        raise BrainError(f"Checkpoint cannot restore generated/internal path: {name}")
    for ancestor in [p, *p.parents]:
        if ancestor == brain.root:
            break
        if ancestor.is_symlink():
            raise BrainError(f"Checkpoint cannot safely follow symlink: {name}")
    if brain.root.resolve() not in p.resolve().parents:
        raise BrainError(f"Checkpoint path escapes the brain: {name}")
    return p


def _git_path(brain, name):
    value = git(brain.root, "rev-parse", "--git-path", name, check=True).stdout.strip()
    p = Path(value)
    return p if p.is_absolute() else brain.root / p


_staged: dict = {}      # index file -> its bytes, and what git lists in it


def _git_state(brain):
    # one question for all three: starting git is slow on Windows
    asked = git(brain.root, "rev-parse", "--absolute-git-dir", "HEAD", "--symbolic-full-name", "HEAD")
    lines = asked.stdout.splitlines()
    if asked.returncode or len(lines) != 3:
        directory = git(brain.root, "rev-parse", "--absolute-git-dir")
        if directory.returncode:
            return None
        lines = [directory.stdout.strip(),
                 git(brain.root, "rev-parse", "--verify", "HEAD", check=True).stdout.strip(),
                 git(brain.root, "symbolic-ref", "-q", "HEAD").stdout.strip()]
    gitdir, head, branch = Path(lines[0]), lines[1], lines[2]
    index = gitdir / "index"
    data = index.read_bytes() if index.exists() else None
    if data is None or _staged.get(str(index), (None,))[0] != data:
        _staged[str(index)] = (data, git(brain.root, "ls-files", "--stage", "-v", "-z", check=True).stdout)
    return {
        "head": head,
        "branch": "" if branch == "HEAD" else branch,
        "staging": _staged[str(index)][1],
        "index": _blob(brain, data) if data is not None else None,
        "merge": {name: _blob(brain, p.read_bytes()) for name in
                  ("MERGE_HEAD", "MERGE_MSG", "MERGE_MODE", "AUTO_MERGE")
                  if (p := gitdir / name).is_file()},
    }


def _listed(brain):
    """Every file and link in the vault, from the folders' own listings."""
    todo = [(brain.vault.relative_to(brain.root).as_posix(), str(brain.vault))]
    while todo:
        at, folder = todo.pop()
        with os.scandir(folder) as entries:
            for e in entries:
                if e.is_symlink() or e.is_file():
                    yield f"{at}/{e.name}"
                elif e.is_dir():
                    todo.append((f"{at}/{e.name}", e.path))


def snapshot(brain):
    names = {"brain.yml", "brain.lock"}
    gitstate = _git_state(brain)
    if gitstate is not None:
        names.update(filter(None, git(brain.root, "ls-files", "-z", "--cached",
                                    "--others", "--exclude-standard", check=True).stdout.split("\0")))
    if brain.vault.exists():
        names.update(_listed(brain))
    files, known, seen, folders = {}, _known(brain), {}, set()
    have = {p.name for p in (_directory(brain) / "objects").glob("*")}
    now = time.time_ns()
    for name in sorted(names):
        folder = name.rpartition("/")[0]
        p = brain.root / name
        if folder not in folders:
            _path(brain, name)
            folders.add(folder)
        try:
            st = p.lstat()
        except (FileNotFoundError, NotADirectoryError):
            continue
        if stat.S_ISLNK(st.st_mode):
            _path(brain, name)       # says why it cannot be copied
        if not stat.S_ISREG(st.st_mode):
            raise BrainError(f"Cannot checkpoint non-file: {name}")
        mark = [st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino]
        old = known.get(name)
        if old and old[:4] == mark and old[4] in have:
            digest = old[4]          # not touched since its copy was made
        else:
            digest = _blob(brain, p.read_bytes())
        # a file written this moment could change again without its time changing
        if now - st.st_mtime_ns > 3_000_000_000:
            seen[name] = [*mark, digest]
        files[name] = {"blob": digest, "mode": stat.S_IMODE(st.st_mode)}
    if seen != known:
        _atomic(_directory(brain) / KNOWN, json.dumps(seen).encode("utf8"))
    return {"files": files, "git": gitstate}


KNOWN = "files.known"      # name -> size, times, file number, and the copy made of it


def _known(brain):
    try:
        data = json.loads((_directory(brain) / KNOWN).read_text(encoding="utf8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


@contextmanager
def _lock(brain):
    folder = _directory(brain)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "operation.lock"
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise BrainError(f"Another action is running, or was interrupted. Inspect {path} before removing it.")
    try:
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        yield
    finally:
        path.unlink(missing_ok=True)


def _record(brain, action):
    now = datetime.now(timezone.utc)
    record = {"id": now.strftime("%Y%m%dT%H%M%S%fZ-") + uuid.uuid4().hex[:8],
              "time": now.isoformat(), "action": action, "status": "running",
              "before": snapshot(brain)}
    _save(brain, record)
    return record


def run(brain, action, callback):
    """Checkpoint one whole command, including partial failures and all sources."""
    if action != "sync" and git(brain.root, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode == 0:
        raise BrainError("a `brain sync` is not finished: run `brain sync` first (it says what is left), "
                         "or `brain undo` to take it back")
    with timing.command(), _lock(brain):
        with timing.step("safety copy"):
            record = _record(brain, action)
        try:
            result = callback(record)
            record["status"] = "failed" if isinstance(result, int) and result != 0 else "completed"
            return result
        except BaseException:
            record["status"] = "failed"
            raise
        finally:
            with timing.step("safety copy"):
                record["after"] = snapshot(brain)
                _save(brain, record)


def records(brain):
    return [json.loads(p.read_text(encoding="utf8")) for p in sorted(_directory(brain).glob("*.json"))]


def list_history(brain):
    items = records(brain)
    return [f"{r['id']}  {r['action']}  {r['status']}" +
            ("  (undone)" if r.get("undone_by") else "") for r in reversed(items)] or [
                "No recorded actions. Only future actions can be undone automatically."]


def _changed(before, after):
    return sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))


def _same_git(left, right):
    # Index stat-cache refreshes do not change staging. Compare staged entries separately.
    return left is None and right is None or (left and right and
            all(left[k] == right[k] for k in ("head", "branch", "merge", "staging")))


def _did_nothing(record):
    before, after = record["before"], record.get("after")
    return after is not None and before["files"] == after["files"] and _same_git(before["git"], after["git"])


def undo(brain, *, dry_run=False, shared=False):
    with _lock(brain):
        items = records(brain)
        # A shared undo reverses the last sync, whatever was done here after it
        candidates = [r for r in items if not r.get("undone_by") and
                      (r["action"] in ("update", "sync") if shared else
                       not r["action"].startswith("undo") and not _did_nothing(r))]
        if not candidates:
            raise BrainError("No checkpoint to undo; older actions cannot be reconstructed automatically.")
        target = candidates[-1]
        if "after" not in target:
            raise BrainError("The last action was interrupted before its final checkpoint. Preserve the history folder for manual recovery.")
        before, after = target["before"], target["after"]
        current = snapshot(brain)
        if shared:
            return _undo_shared(brain, target, current, dry_run)
        changed = _changed(before["files"], after["files"])
        conflicts = [n for n in changed if current["files"].get(n) != after["files"].get(n)]
        if conflicts:
            raise BrainError("Later edits overlap this action; preserve or reconcile them first:\n" + "\n".join(conflicts))
        if not _same_git(current["git"], after["git"]):
            raise BrainError("Git history or staging changed since this action; undo stopped to preserve later work.")
        # Preflight all objects/paths before modifying anything.
        for n in changed:
            _path(brain, n)
            if n in before["files"]:
                _read_blob(brain, before["files"][n]["blob"])
        if before["git"]:
            for digest in [before["git"]["index"], *before["git"]["merge"].values()]:
                if digest:
                    _read_blob(brain, digest)
        lines = [f"Undo {target['action']} {target['id']}: restore {len(changed)} changed files locally.",
                 "Remote history is unchanged. Pre-action edits remain local; rebuild the site after undo."]
        if dry_run:
            return lines + changed
        recovery = _record(brain, "undo")
        try:
            oldgit, newgit = before["git"], current["git"]
            if oldgit:
                git(brain.root, "update-ref", f"refs/brain-history/{recovery['id']}", newgit["head"], check=True)
                git(brain.root, "update-ref", "HEAD", oldgit["head"], newgit["head"], check=True)
            for n in changed:
                p = _path(brain, n)
                info = before["files"].get(n)
                if info:
                    _atomic(p, _read_blob(brain, info["blob"]))
                    p.chmod(info["mode"])
                else:
                    p.unlink(missing_ok=True)
            if oldgit:
                index = _git_path(brain, "index")
                if oldgit["index"]:
                    _atomic(index, _read_blob(brain, oldgit["index"]))
                else:
                    index.unlink(missing_ok=True)
                for name in ("MERGE_HEAD", "MERGE_MSG", "MERGE_MODE", "AUTO_MERGE"):
                    p = _git_path(brain, name)
                    if name in oldgit["merge"]:
                        _atomic(p, _read_blob(brain, oldgit["merge"][name]))
                    else:
                        p.unlink(missing_ok=True)
            recovery["status"] = "completed"
            target["undone_by"] = recovery["id"]
            _save(brain, target)
        except BaseException:
            recovery["status"] = "failed"
            raise
        finally:
            recovery["after"] = snapshot(brain)
            _save(brain, recovery)
        return lines + [f"Recovery checkpoint: {recovery['id']}"]


def _undo_shared(brain, target, current, dry_run):
    commit = target.get("sync_commit")
    if target["action"] != "sync" or not commit:
        raise BrainError("This action did not create a local sync commit to reverse. Use local undo.")
    if git(brain.root, "status", "--porcelain", check=True).stdout.strip():
        raise BrainError("Shared undo requires a clean working tree and index; preserve your local edits first.")
    if git(brain.root, "merge-base", "--is-ancestor", commit, "HEAD").returncode:
        raise BrainError("The sync commit is not in current history; shared undo stopped.")
    lines = [f"Reverse only sync commit {commit} with a new corrective commit; teammates' commits remain.",
             "This does not push. Review the result, then run brain sync to share it."]
    if dry_run:
        return lines
    recovery = _record(brain, "undo-shared")
    try:
        result = git(brain.root, "revert", "--no-edit", commit)
        if result.returncode:
            if _git_path(brain, "REVERT_HEAD").exists():
                git(brain.root, "revert", "--abort", check=True)
            raise BrainError("The corrective commit could not be created; undo stopped. " + (result.stderr or result.stdout).strip())
        recovery["status"] = "completed"
        target["undone_by"] = recovery["id"]
        _save(brain, target)
    except BaseException:
        recovery["status"] = "failed"
        raise
    finally:
        recovery["after"] = snapshot(brain)
        _save(brain, recovery)
    return lines
