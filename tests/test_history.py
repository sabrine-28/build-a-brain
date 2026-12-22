import json
from pathlib import Path

import pytest

from brain import cli, history, project, sources
from brain.init import init
from brain.project import BrainError, git


@pytest.fixture
def b(tmp_path, monkeypatch):
    for key, value in {"GIT_AUTHOR_NAME": "Ada", "GIT_AUTHOR_EMAIL": "ada@example.com",
                       "GIT_COMMITTER_NAME": "Ada", "GIT_COMMITTER_EMAIL": "ada@example.com"}.items():
        monkeypatch.setenv(key, value)
    root = tmp_path / "brain"
    init(root, "Test brain")
    return project.load(root)


def write(b, name, content):
    p = b.root / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(content)


def call(b, *args):
    return cli.main(["--root", str(b.root), *args])


def remote(b, tmp_path):
    p = tmp_path / "remote.git"
    git(tmp_path, "init", "--bare", "-b", "main", str(p), check=True)
    git(b.root, "remote", "add", "origin", str(p), check=True)
    git(b.root, "push", "-u", "origin", "HEAD", check=True)
    return p


def test_update_restores_binary_deleted_added_and_lock(b):
    write(b, "vault/custom.md", b"preexisting local edit")
    write(b, "vault/picture.png", b"\x00\xffbefore")
    write(b, "brain.lock", b'{"sources": {}}')
    def action(record):
        (b.vault / "custom.md").unlink()
        write(b, "vault/picture.png", b"\x00\xffafter")
        write(b, "vault/new.md", b"new")
        write(b, "brain.lock", b'{"sources": {"new": {}}}')
    history.run(b, "update", action)
    assert "update" in "\n".join(history.list_history(b))
    before = (b.vault / "picture.png").read_bytes()
    history.undo(b, dry_run=True)
    assert (b.vault / "picture.png").read_bytes() == before
    assert len(history.records(b)) == 1
    history.undo(b)
    assert (b.vault / "custom.md").read_bytes() == b"preexisting local edit"
    assert (b.vault / "picture.png").read_bytes() == b"\x00\xffbefore"
    assert not (b.vault / "new.md").exists()
    assert (b.root / "brain.lock").read_bytes() == b'{"sources": {}}'
    assert history.records(b)[0]["undone_by"]


def test_later_overlap_blocks_but_unrelated_edit_survives(b):
    history.run(b, "update", lambda r: write(b, "vault/new.md", b"imported"))
    write(b, "vault/new.md", b"later")
    with pytest.raises(BrainError, match="Later edits"):
        history.undo(b)
    write(b, "vault/new.md", b"imported")
    write(b, "vault/other.md", b"keep me")
    history.undo(b)
    assert (b.vault / "other.md").read_bytes() == b"keep me"


def test_partial_failure_is_undoable(b):
    def action(record):
        write(b, "vault/partial.md", b"partial")
        raise BrainError("export failed")
    with pytest.raises(BrainError):
        history.run(b, "update", action)
    assert history.records(b)[0]["status"] == "failed"
    history.undo(b)
    assert not (b.vault / "partial.md").exists()


def test_cli_partial_update_checkpoint_covers_whole_command(b, monkeypatch):
    b.config["sources"] = [{"id": "one"}, {"id": "two"}]
    b.save_config()
    def update(brain, sid, **kwargs):
        write(brain, "vault/" + sid + ".md", sid.encode())
        raise BrainError("source failed")
    monkeypatch.setattr(sources, "update", update)
    assert call(b, "update") == 1
    assert len(history.records(b)) == 1
    assert call(b, "undo") == 0
    assert not (b.vault / "one.md").exists()
    assert not (b.vault / "two.md").exists()


def test_sync_local_restores_head_staging_and_preexisting_edits(b, tmp_path):
    r = remote(b, tmp_path)
    old = git(b.root, "rev-parse", "HEAD").stdout
    write(b, "vault/staged.md", b"staged version")
    git(b.root, "add", "vault/staged.md", check=True)
    write(b, "vault/staged.md", b"working version")
    staging = git(b.root, "ls-files", "--stage").stdout
    assert call(b, "sync") == 0
    published = git(r, "rev-parse", "HEAD").stdout
    assert published != old
    assert call(b, "undo") == 0
    assert git(b.root, "rev-parse", "HEAD").stdout == old
    assert git(b.root, "ls-files", "--stage").stdout == staging
    assert (b.vault / "staged.md").read_bytes() == b"working version"
    assert git(r, "rev-parse", "HEAD").stdout == published


def test_failed_push_and_merge_conflict_are_locally_undoable(b, tmp_path, monkeypatch):
    remote(b, tmp_path)
    write(b, "vault/local.md", b"local")
    from brain import gitsync
    real = gitsync.git
    def fail_push(root, *args, **kwargs):
        if args[0] == "push":
            raise BrainError("push rejected")
        return real(root, *args, **kwargs)
    monkeypatch.setattr(gitsync, "git", fail_push)
    old = git(b.root, "rev-parse", "HEAD").stdout
    assert call(b, "sync") == 1
    assert call(b, "undo") == 0
    assert git(b.root, "rev-parse", "HEAD").stdout == old
    assert (b.vault / "local.md").read_bytes() == b"local"


def test_shared_undo_preserves_teammate_commit_and_does_not_push(b, tmp_path):
    r = remote(b, tmp_path)
    other = tmp_path / "other"
    git(tmp_path, "clone", str(r), str(other), check=True)
    (other / "vault" / "team.md").write_text("teammate")
    git(other, "add", "-A", check=True)
    git(other, "commit", "-m", "teammate", check=True)
    git(other, "push", check=True)
    write(b, "vault/mine.md", b"my published work")
    assert call(b, "sync") == 0
    published = git(r, "rev-parse", "HEAD").stdout
    assert call(b, "undo", "--shared", "--dry-run") == 0
    assert (b.vault / "mine.md").exists()
    assert call(b, "undo", "--shared") == 0
    assert not (b.vault / "mine.md").exists()
    assert (b.vault / "team.md").read_text() == "teammate"
    assert git(r, "rev-parse", "HEAD").stdout == published


def test_merge_conflict_undo(b, tmp_path):
    r = remote(b, tmp_path)
    other = tmp_path / "other"
    git(tmp_path, "clone", str(r), str(other), check=True)
    (other / "vault" / "index.md").write_text("theirs")
    git(other, "add", "-A", check=True)
    git(other, "commit", "-m", "theirs", check=True)
    git(other, "push", check=True)
    write(b, "vault/index.md", b"ours")
    assert call(b, "sync") == 1
    assert "<<<<<<<" in (b.vault / "index.md").read_text()
    assert call(b, "undo") == 0
    assert (b.vault / "index.md").read_bytes() == b"ours"
    assert not (b.root / ".git/MERGE_HEAD").exists()


def test_staging_after_action_blocks_undo(b):
    history.run(b, "update", lambda r: write(b, "vault/new.md", b"new"))
    git(b.root, "add", "vault/new.md", check=True)
    with pytest.raises(BrainError, match="staging changed"):
        history.undo(b)


def test_damaged_backup_blocks_before_writes(b):
    history.run(b, "update", lambda r: write(b, "vault/index.md", b"after"))
    record = history.records(b)[0]
    digest = record["before"]["files"]["vault/index.md"]["blob"]
    (b.cache / "history/objects" / digest).write_bytes(b"damaged")
    with pytest.raises(BrainError, match="damaged"):
        history.undo(b)
    assert (b.vault / "index.md").read_bytes() == b"after"


def test_old_actions_and_dry_update_have_no_checkpoint(b):
    assert call(b, "undo") == 1
    assert call(b, "update", "--dry-run") == 0
    assert history.records(b) == []


def test_lock_prevents_overlapping_commands(b):
    with history._lock(b):
        with pytest.raises(BrainError, match="Another action"):
            history.run(b, "update", lambda r: None)


def test_tampered_path_rejected(b):
    with pytest.raises(BrainError, match="Unsafe"):
        history._path(b, "../escape")


def test_undo_does_not_need_valid_config_or_lock(b):
    original = (b.root / "brain.yml").read_bytes()
    def action(record):
        (b.root / "brain.yml").unlink()
        write(b, "brain.lock", b"invalid json")
    history.run(b, "update", action)
    assert call(b, "history") == 0
    assert call(b, "undo") == 0
    assert (b.root / "brain.yml").read_bytes() == original
    project.load(b.root)


def test_real_source_update_roundtrip(b, tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "Home.md").write_text("first version")
    git(source, "init", "-b", "main", check=True)
    git(source, "add", "-A", check=True)
    git(source, "commit", "-m", "first", check=True)
    sources.add(b, str(source), sid="docs", folder="docs")
    before = {p.relative_to(b.root): p.read_bytes() for p in b.vault.rglob("*") if p.is_file()}
    lock = (b.root / "brain.lock").read_bytes()
    (source / "Home.md").write_text("second version")
    (source / "New.md").write_text("new page")
    git(source, "add", "-A", check=True)
    git(source, "commit", "-m", "second", check=True)
    assert call(b, "update") == 0
    assert (b.vault / "docs/New.md").exists()
    assert call(b, "undo") == 0
    assert (b.root / "brain.lock").read_bytes() == lock
    assert {p.relative_to(b.root): p.read_bytes() for p in b.vault.rglob("*") if p.is_file()} == before


def test_shared_conflict_aborts_without_losing_later_commit(b, tmp_path):
    remote(b, tmp_path)
    write(b, "vault/index.md", b"published")
    assert call(b, "sync") == 0
    write(b, "vault/index.md", b"later committed change")
    git(b.root, "add", "-A", check=True)
    git(b.root, "commit", "-m", "later", check=True)
    head = git(b.root, "rev-parse", "HEAD").stdout
    assert call(b, "undo", "--shared") == 1
    assert git(b.root, "rev-parse", "HEAD").stdout == head
    assert (b.vault / "index.md").read_bytes() == b"later committed change"
    assert not (b.root / ".git/REVERT_HEAD").exists()


@pytest.mark.parametrize("action", ["move", "flatten", "share", "prune"])
def test_every_checkpointed_action_can_be_undone(b, action):
    write(b, "vault/page.md", b"before")
    def change(record):
        write(b, "vault/page.md", b"after")
    history.run(b, action, change)
    history.run(b, "prune", lambda record: 0)        # changed nothing: not what undo is about
    history.undo(b)
    assert (b.vault / "page.md").read_bytes() == b"before"
    with pytest.raises(BrainError, match="No checkpoint"):
        history.undo(b)
