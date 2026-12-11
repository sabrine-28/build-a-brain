"""`brain sync`: share your changes and get everyone else's, in one step.

1. Commit everything changed in the brain (`brain sync: <name>, <date>`).
2. Pull from the remote. Changes to different pages merge by themselves.
3. Push.

When two people changed the same lines of a page, git cannot choose. The pull then
stops, the page holds both versions between `<<<<<<<` and `>>>>>>>` markers, and
nothing is pushed. Edit the page to keep what you want, remove the markers, and run
`brain sync` again: it finishes the merge and pushes.
"""

from __future__ import annotations

import datetime as dt

from brain.project import Brain, BrainError, git

MARKER = "<<<<<<< "


def sync(brain: Brain, message: str | None = None, *, on_commit=None) -> list[str]:
    root, out = brain.root, []
    if git(root, "rev-parse", "--git-dir").returncode != 0:
        raise BrainError(f"{root} is not a git repository")
    remote = git(root, "remote").stdout.split()
    if "origin" not in remote:
        raise BrainError("the brain has no remote to sync with: `git remote add origin <url>`")
    branch = git(root, "branch", "--show-current").stdout.strip() or "main"

    merging = git(root, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode == 0
    if merging:
        left = [f for f in _conflicted(brain) if MARKER in _read(root / f)]
        if left:
            raise BrainError("still unresolved (remove the <<<<<<< ======= >>>>>>> markers):\n  "
                             + "\n  ".join(left))
        git(root, "add", "-A", check=True)
        git(root, "commit", "--quiet", "--no-edit", check=True)
        out.append("merge finished")

    git(root, "add", "-A", check=True)
    if git(root, "diff", "--cached", "--quiet").returncode != 0:
        who = git(root, "config", "user.name").stdout.strip() or "someone"
        msg = message or f"brain sync: {who}, {dt.datetime.now():%Y-%m-%d %H:%M}"
        changed = git(root, "diff", "--cached", "--name-only").stdout.split("\n")
        git(root, "commit", "--quiet", "-m", msg, check=True)
        if on_commit:
            on_commit(git(root, "rev-parse", "HEAD", check=True).stdout.strip())
        out.append(f"committed {len([c for c in changed if c])} changed files")

    has_upstream = git(root, "ls-remote", "--exit-code", "--heads", "origin", branch).returncode == 0
    if has_upstream:
        before = git(root, "rev-parse", "HEAD").stdout.strip()
        pull = git(root, "pull", "--no-rebase", "--no-edit", "origin", branch)
        if pull.returncode != 0:
            files = _conflicted(brain)
            if files:
                raise BrainError(
                    "someone else changed the same lines; both versions are now in:\n  "
                    + "\n  ".join(files)
                    + "\nKeep what you want, remove the <<<<<<< ======= >>>>>>> markers, "
                      "then run `brain sync` again. Nothing was pushed.")
            raise BrainError(f"git pull failed:\n{(pull.stderr or pull.stdout).strip()}")
        after = git(root, "rev-parse", "HEAD").stdout.strip()
        if before != after:
            got = git(root, "diff", "--name-only", before, after).stdout.split()
            out.append(f"got {len(got)} changed files from others")
    push = git(root, "push", "--quiet", "-u", "origin", f"HEAD:{branch}")
    if push.returncode != 0:
        raise BrainError(f"git push failed (run `brain sync` again if someone pushed meanwhile):\n"
                         f"{(push.stderr or push.stdout).strip()}")
    ahead = "pushed" if out else "nothing to share; already up to date"
    return out + [ahead]


def _conflicted(brain: Brain) -> list[str]:
    return [f for f in git(brain.root, "diff", "--name-only", "--diff-filter=U").stdout.split("\n") if f]


def _read(path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
