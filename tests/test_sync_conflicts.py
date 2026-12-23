"""`brain sync` when two people changed the same things: brain.lock and the sections brain
writes are sorted out by themselves, what people wrote is not."""
import json
import subprocess

import pytest

from brain import cli, gitsync, project, sources, structure
from test_merge import make, make_wiki, page, save


def git(root, *args):
    p = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    return p.stdout.strip()


def edit(root, name, old, new):
    path = root / f"vault/brain/{name}.md"
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")


def read(root, name):
    return (root / f"vault/brain/{name}.md").read_text(encoding="utf-8")


def update(root):
    for s in project.load(root).sources():
        sources.update(project.load(root), s["id"])
    return structure.refresh(project.load(root))


def add(root, name, text):
    (root / f"vault/brain/{name}.md").write_text(page(name, text, nodes=["work"]), encoding="utf-8")


@pytest.fixture
def two(tmp_path, monkeypatch):
    """Two people's copies of one brain, with an imported wiki."""
    for k in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{k}_NAME", "A")
        monkeypatch.setenv(f"GIT_{k}_EMAIL", "a@b.c")
    wiki = make_wiki(tmp_path / "w.wiki", {"Setup.md": "Setup energy lattice.\n", "Use.md": "Use magnetic lattice.\n"})
    a = make(tmp_path / "a", "A", {"work": "all"}, {
        f"brain/{n}.md": page(n, f"{n} energy lattice magnetic words here.", nodes=["work"])
        for n in ("One", "Two", "Three", "Gone")})
    sources.add(project.load(a), str(wiki), node="work")
    structure.refresh(project.load(a))
    save(a)
    git(a, "branch", "-M", "main")
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(tmp_path / "r.git")], check=True)
    git(a, "remote", "add", "origin", str(tmp_path / "r.git"))
    git(a, "push", "-q", "-u", "origin", "main")
    subprocess.run(["git", "clone", "-q", str(tmp_path / "r.git"), str(tmp_path / "b")], check=True)
    monkeypatch.chdir(a)
    return a, tmp_path / "b", wiki


def lock(root):
    return json.loads((root / "brain.lock").read_text(encoding="utf-8"))


def test_only_what_brain_writes_clashes_nothing_to_do(two, capsys):
    a, b, _ = two
    add(b, "Theirs", "energy lattice theirs.")
    update(b)
    assert gitsync.sync(project.load(b))[-1] == "pushed"
    add(a, "Mine", "magnetic energy mine.")
    edit(a, "Two", "words here", "words by me")
    update(a)
    assert cli.main(["sync"]) == 0, capsys.readouterr()
    assert not git(a, "status", "--short") and git(a, "rev-parse", "HEAD") == git(a, "rev-parse", "origin/main")
    for name in ("Theirs", "Mine", "One", "Two"):
        assert "<<<<" not in read(a, name)
    assert "words by me" in read(a, "Two")
    assert {"brain/Theirs.md", "brain/Mine.md"} <= set(lock(a)["pages"])
    update(a)
    assert "Theirs" in read(a, "work") and "Mine" in read(a, "work")


def test_text_people_wrote_is_asked_about_and_nothing_else(two, capsys):
    a, b, _ = two
    edit(b, "One", "words here", "THEIR words")
    add(b, "Theirs", "energy lattice theirs.")
    update(b)
    gitsync.sync(project.load(b))
    edit(a, "One", "words here", "MY words")
    add(a, "Mine", "magnetic energy mine.")
    update(a)
    assert cli.main(["sync"]) == 1
    err = capsys.readouterr().err
    assert "vault/brain/One.md" in err and "brain.lock" not in err and "Two.md" not in err and "Nothing was pushed" in err
    text = read(a, "One")
    assert text.count("<<<<<<< ") == 1 and "MY words" in text and "THEIR words" in text
    lock(a)                                                       # readable meanwhile
    assert cli.main(["update"]) == 1                              # would write into half-merged pages
    assert "brain sync" in capsys.readouterr().err and "MY words" in read(a, "One")
    assert cli.main(["move", "Two", "--none"]) == 1 and "brain sync" in capsys.readouterr().err
    assert cli.main(["sync"]) == 1
    assert "still unresolved" in capsys.readouterr().err
    path = a / "vault/brain/One.md"
    lines = [x for x in text.split("\n") if not x.startswith(("<<<<<<<", "=======", ">>>>>>>")) and "THEIR" not in x]
    path.write_text("\n".join(lines), encoding="utf-8")
    assert cli.main(["sync"]) == 0
    assert "MY words" in read(a, "One") and not git(a, "status", "--short")
    assert cli.main(["update"]) == 0


def old_style_conflict(a, b):
    """What an earlier `brain sync` left: markers in brain.lock and in brain's own sections."""
    edit(b, "One", "words here", "THEIR words")
    add(b, "Theirs", "energy lattice theirs.")
    update(b)
    save(b)
    git(b, "push", "-q", "origin", "main")
    edit(a, "One", "words here", "MY words")
    add(a, "Mine", "magnetic energy mine.")
    update(a)
    save(a)
    git(a, "pull", "--no-rebase", "--no-edit", "origin", "main")
    assert "<<<<<<< " in (a / "brain.lock").read_text()


@pytest.mark.parametrize("ours_first, windows", [(False, False), (True, False), (False, True)])
def test_finishes_a_sync_an_older_brain_left_half_done(two, capsys, ours_first, windows):
    a, b, _ = two
    if windows:
        git(a, "config", "core.autocrlf", "true")
    old_style_conflict(a, b)
    if windows:
        for path in [a / "brain.lock", *(a / "vault").rglob("*.md")]:
            path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    if ours_first:
        git(a, "checkout", "--ours", "--", "brain.lock")
    else:
        assert cli.main(["update"]) == 1                          # says so instead of crashing
        assert "brain sync" in capsys.readouterr().err
    assert cli.main(["sync"]) == 1
    err = capsys.readouterr().err
    assert "vault/brain/One.md" in err and "Two.md" not in err and "brain.lock" not in err
    path = a / "vault/brain/One.md"
    path.write_text("\n".join(x for x in read(a, "One").split("\n")
                              if not x.startswith(("<<<<<<<", "=======", ">>>>>>>")) and "MY" not in x), encoding="utf-8")
    assert cli.main(["sync"]) == 0
    assert {"brain/Theirs.md", "brain/Mine.md"} <= set(lock(a)["pages"])
    assert "THEIR words" in read(a, "One")


def test_undo_takes_a_half_done_sync_back(two):
    a, b, _ = two
    edit(b, "One", "words here", "THEIR words")
    gitsync.sync(project.load(b))
    edit(a, "One", "words here", "MY words")
    before = (a / "brain.lock").read_bytes()
    assert cli.main(["sync"]) == 1
    assert cli.main(["undo"]) == 0
    assert "MY words" in read(a, "One") and "<<<<" not in read(a, "One") and (a / "brain.lock").read_bytes() == before


@pytest.mark.parametrize("keep", ["mine", "theirs"])
def test_the_record_follows_the_version_kept(two, wiki_commit, keep):
    """Both refreshed an imported page, from different versions of its source: the page must
    still count as not edited, whichever version is kept, and get the source's next change."""
    a, b, wiki = two
    wiki_commit(wiki, "Setup.md", "Setup energy lattice, second.\n")
    update(b)
    gitsync.sync(project.load(b))
    wiki_commit(wiki, "Setup.md", "Setup energy lattice, third.\n")
    update(a)
    assert cli.main(["sync"]) == 1
    drop = "second" if keep == "mine" else "third"
    path = a / "vault/brain/Setup.md"
    path.write_text("\n".join(x for x in read(a, "Setup").split("\n")
                              if not x.startswith(("<<<<<<<", "=======", ">>>>>>>")) and drop not in x), encoding="utf-8")
    assert cli.main(["sync"]) == 0
    wiki_commit(wiki, "Setup.md", "Setup energy lattice, fourth.\n")
    report = sources.update(project.load(a), "w-wiki")
    assert report.kept_edited == [] and "fourth" in read(a, "Setup")


@pytest.fixture
def wiki_commit():
    def commit(wiki, name, text):
        (wiki / name).write_text(text)
        git(wiki, "commit", "-qam", text.strip())
    return commit


@pytest.mark.parametrize("who", ["me", "them"])
def test_a_deleted_page_only_brain_changed_stays_deleted(two, who, capsys):
    a, b, _ = two
    deleter, other = (a, b) if who == "me" else (b, a)
    (deleter / "vault/brain/Gone.md").unlink()
    add(other, "Extra", "energy lattice extra words here.")
    update(other)
    update(deleter)
    gitsync.sync(project.load(b))
    assert cli.main(["sync"]) == 0, capsys.readouterr()
    assert not (a / "vault/brain/Gone.md").exists() and "brain/Gone.md" not in lock(a)["pages"]


def test_a_deleted_page_someone_changed_is_asked_about(two, capsys):
    a, b, _ = two
    edit(b, "Gone", "words here", "THEIR words")
    gitsync.sync(project.load(b))
    (a / "vault/brain/Gone.md").unlink()
    assert cli.main(["sync"]) == 1
    err = capsys.readouterr().err
    assert "vault/brain/Gone.md" in err and "deleted" in err and "git rm" in err
    git(a, "rm", "-q", "vault/brain/Gone.md")
    assert cli.main(["sync"]) == 0
    assert not (a / "vault/brain/Gone.md").exists()


def test_a_node_removed_by_one_stays_removed(two):
    a, b, _ = two
    (a / "vault/brain/Sub.md").write_text(page("Sub", "sub energy.", node=True, part_of=["work"]))
    update(a)
    gitsync.sync(project.load(a))
    gitsync.sync(project.load(b))
    (a / "vault/brain/Sub.md").unlink()
    update(a)
    add(b, "Other", "other lattice.")
    update(b)
    gitsync.sync(project.load(b))
    assert cli.main(["sync"]) == 0
    assert "Sub" not in lock(a)["nodes"]


def test_merge_of_the_lock():
    from brain.lockmerge import merge
    base = {"nodes": ["a", "b"], "x": {"k": 1, "gone": 1, "both": 1}, "s": "0"}
    ours = {"nodes": ["a", "b", "c"], "x": {"k": 2, "both": 2}, "s": "0"}
    theirs = {"nodes": ["a", "d"], "x": {"k": 1, "gone": 1, "both": 3, "new": 1}, "s": "1"}
    assert merge(base, ours, theirs) == {"nodes": ["a", "c", "d"], "x": {"k": 2, "both": 2, "new": 1}, "s": "1"}
