"""`brain sync`: share your changes and get everyone else's, in one step.

1. Commit everything changed in the brain (`brain sync: <name>, <date>`).
2. Pull from the remote. Changes to different pages merge by themselves.
3. Push.

When two people changed the same lines of a page, git cannot choose. The pull then
stops, the page holds both versions between `<<<<<<<` and `>>>>>>>` markers, and
nothing is pushed. Edit the page to keep what you want, remove the markers, and run
`brain sync` again: it finishes the merge and pushes. brain.lock and the sections brain
writes in pages never need that: they are settled here (brain.lockmerge).

AiiDA results files (<database folder>/aiida/) are the exception: they are written again
from AiiDA every time (`brain update`, `brain push-results`), so a conflict there keeps
the remote's copy without asking, and the next refresh brings the person's own up to date.
"""

from __future__ import annotations

import datetime as dt

from brain import lockmerge, project, timing
from brain.lockmerge import MARKER
from brain.project import LOCK, Brain, BrainError, git


def sync(brain: Brain, message: str | None = None, *, on_commit=None, silent: bool = False) -> list[str]:
    root, out = brain.root, []
    if git(root, "rev-parse", "--git-dir").returncode != 0:
        raise BrainError(f"{root} is not a git repository")
    remote = git(root, "remote").stdout.split()
    if "origin" not in remote:
        raise BrainError("the brain has no remote to sync with: `git remote add origin <url>`")
    branch = git(root, "branch", "--show-current").stdout.strip() or "main"

    if merging(root):
        out += _settle(brain, again=True)
        git(root, "add", "-A", check=True)
        _exclude_datasets_manifest(brain)
        git(root, "commit", "--quiet", "--no-edit", check=True)
        brain.lock = project.load(root).lock
        out.append("merge finished")

    from brain import flat
    if flat.is_flat(brain):
        out += flat.secure_private(brain)  # private notes never reach a commit
        from brain import licences
        kept, _unreadable = licences.keep_private(brain)  # nor published papers that are not open access
        out += [] if silent else kept
    _names_as_on_disk(root)
    git(root, "add", "-A", check=True)
    _exclude_datasets_manifest(brain)
    leaked = [f for f in git(root, "diff", "--cached", "--name-only").stdout.split("\n")
              if f.startswith(f"vault/{flat.PRIVATE}/")]
    if leaked and flat.is_flat(brain):
        git(root, "reset", "--quiet", "--", f"vault/{flat.PRIVATE}/")
        raise BrainError(f"vault/{flat.PRIVATE}/ is not ignored by git, so private notes would be shared: "
                         f"add `vault/{flat.PRIVATE}/` to .gitignore. Nothing was committed.")
    if git(root, "diff", "--cached", "--quiet").returncode != 0:
        who = git(root, "config", "user.name").stdout.strip() or "someone"
        msg = message or f"brain sync: {who}, {dt.datetime.now():%Y-%m-%d %H:%M}"
        changed = git(root, "diff", "--cached", "--name-only").stdout.split("\n")
        git(root, "commit", "--quiet", "-m", msg, check=True)
        if on_commit:
            on_commit(git(root, "rev-parse", "HEAD", check=True).stdout.strip())
        out.append(f"committed {len([c for c in changed if c])} changed files")

    # Each question to the server can take many seconds: ask as few as possible.
    before = git(root, "rev-parse", "HEAD").stdout.strip()
    with timing.step("getting changes"):
        pull = git(root, "pull", "--no-rebase", "--no-edit", "origin", branch)
        has_upstream = pull.returncode == 0 or merging(root) or \
            git(root, "ls-remote", "--exit-code", "--heads", "origin", branch).returncode == 0
    if has_upstream:
        if pull.returncode != 0:
            if not _conflicted(brain):
                raise BrainError(f"git pull failed:\n{(pull.stderr or pull.stdout).strip()}")
            out += _settle(brain)
            git(root, "add", "--", LOCK)
            git(root, "commit", "--quiet", "--no-edit", check=True)
            brain.lock = project.load(root).lock
        elif lockmerge.repair_merged_lock(root):
            git(root, "commit", "--quiet", "-m", f"brain sync: {LOCK} joined", "--", LOCK, check=True)
            brain.lock = project.load(root).lock
        after = git(root, "rev-parse", "HEAD").stdout.strip()
        if before != after:
            got = git(root, "diff", "--name-only", before, after).stdout.split()
            out.append(f"got {len(got)} changed files from others")
        if git(root, "rev-parse", "HEAD").stdout == git(root, "rev-parse", "FETCH_HEAD").stdout:
            return out + ["nothing to share; already up to date"]
    with timing.step("sending changes"):
        push = git(root, "push", "--quiet", "-u", "origin", f"HEAD:{branch}")
    if push.returncode != 0:
        raise BrainError(f"git push failed (run `brain sync` again if someone pushed meanwhile):\n"
                         f"{(push.stderr or push.stdout).strip()}")
    ahead = "pushed" if out else "nothing to share; already up to date"
    return out + [ahead]


def _names_as_on_disk(root) -> None:
    """On Windows and macOS git does not notice that only the capitals of a file's name
    changed, and keeps sharing the old name: the site, built on Linux, then misses the page.
    Forget such names, so that `git add` takes the file's own."""
    listed: dict = {}
    for f in git(root, "ls-files", "-z", "--", f"{project.VAULT}/").stdout.split("\0"):
        if not f:
            continue
        folder, _, name = f.rpartition("/")
        if folder not in listed:
            path = root / folder
            listed[folder] = {p.name for p in path.iterdir()} if path.is_dir() else set()
        if name not in listed[folder] and name.lower() in {n.lower() for n in listed[folder]}:
            git(root, "rm", "--quiet", "--cached", "--", f":(top,literal){f}", check=True)


def merging(root) -> bool:
    """Whether a sync (or a git merge) waits to be finished."""
    return git(root, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode == 0


def _settle(brain: Brain, again: bool = False) -> list[str]:
    """Settle what brain can of a merge in progress, and stop if something is left for
    people. `again`: they have been asked before, so what has no markers is their choice."""
    root = brain.root
    had = set(_conflicted(brain))
    out = _keep_remote_results(brain)
    gone = lockmerge.settle_pages(root)
    lockmerge.settle_lock(root)      # after the pages: their records follow the text kept
    stages = lockmerge.unmerged(root)
    stages.pop(LOCK, None)
    asked = _asked(root)
    deleted = [f for f, s in stages.items() if not {2, 3} <= s]
    new = [f for f in deleted if f not in asked]
    left = [f for f in stages if f not in deleted and (not again or MARKER in _read(root / f))]
    if left or new:
        _asked(root, deleted)
        text = []
        if left:
            text.append(("still unresolved" if again else "someone else changed the same lines; both versions are now in")
                        + ":\n  " + "\n  ".join(left)
                        + "\nKeep what you want and remove the <<<<<<< ======= >>>>>>> markers.")
        if new:
            text.append("deleted by one of you, changed by the other; still here:\n  " + "\n  ".join(new)
                        + "\nTo delete one: `git rm <file>`. To keep it, leave it.")
        raise BrainError("\n".join(text) + "\nThen run `brain sync` again. Nothing was pushed.")
    if gone:
        out.append(f"{len(gone)} deleted pages stay deleted: " + ", ".join(gone))
    settled = len(had) - len(gone)
    if settled and not again:
        out.append(f"changed by both, joined by brain: {settled} files (its own records and sections)")
    return out


def _asked(root, files: list[str] | None = None) -> set[str]:
    """Pages deleted on one side that people were asked about in this merge."""
    path = root / git(root, "rev-parse", "--git-path", "BRAIN_ASKED").stdout.strip()
    head = git(root, "rev-parse", "MERGE_HEAD").stdout.strip()
    if files is not None:
        path.write_text("\n".join([head, *files]) + "\n", encoding="utf-8")
    lines = _read(path).splitlines()
    return set(lines[1:]) if lines and lines[0] == head else set()


def unlock(root) -> None:
    """Make brain.lock readable again after a sync that left conflict markers in it."""
    if merging(root) and MARKER in _read(root / LOCK):
        lockmerge.settle_lock(root)


def _exclude_datasets_manifest(brain: Brain) -> None:
    """Keep the generated Datasets list out of commits. Not done via .gitignore:
    Quartz's build respects .gitignore too, so an ignored manifest would never
    reach the built site (see brain.site._datasets_manifest)."""
    from brain.connections import results_dir
    folder = brain.vault / results_dir(brain)
    if not folder.is_dir():
        return
    manifest = f"vault/{results_dir(brain)}/index.json"
    git(brain.root, "reset", "--quiet", "--", manifest)


def _conflicted(brain: Brain) -> list[str]:
    return [f for f in git(brain.root, "diff", "--name-only", "--diff-filter=U").stdout.split("\n") if f]


def _keep_remote_results(brain: Brain) -> list[str]:
    """Resolve conflicts in AiiDA results files by keeping the remote's copy: they are
    regenerated from AiiDA, so neither side holds anything the next refresh won't."""
    from brain import connections
    prefix = f"{project.VAULT}/{connections.results_dir(brain)}/"
    files = [f for f in _conflicted(brain) if f.startswith(prefix)]
    for f in files:
        if git(brain.root, "checkout", "--theirs", "--", f).returncode == 0:
            git(brain.root, "add", "--", f, check=True)
        else:  # deleted on the remote
            git(brain.root, "rm", "--quiet", "--", f, check=True)
    if not files:
        return []
    return [f"kept the remote copy of {len(files)} AiiDA results files (they are written again "
            f"from AiiDA at the next `brain update` or `brain push-results`)"]


def _read(path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
