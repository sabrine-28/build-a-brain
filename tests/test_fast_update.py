"""`brain update` and `brain sync` ask the server little, and read unchanged files once."""
import os
import subprocess
import time
from pathlib import Path

import pytest

from brain import cli, gitsync, history, project, sources, timing
from test_merge import make, page


def g(folder, *args):
    return subprocess.run(["git", "-C", str(folder), "-c", "user.name=A", "-c", "user.email=a@b.c", *args],
                          capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def root(tmp_path, monkeypatch):
    for k in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{k}_NAME", "A")
        monkeypatch.setenv(f"GIT_{k}_EMAIL", "a@b.c")
    a = make(tmp_path / "a", "A", {"materials": "m"}, {"brain/One.md": page("One", "one", nodes=["materials"])})
    for name in ("w1", "w2"):
        w = tmp_path / name
        w.mkdir()
        g(w, "init", "-q", "-b", "main")
        (w / f"{name}-page.md").write_text(f"# {name}\n\ntext\n")
        g(w, "add", "-A")
        g(w, "commit", "-qm", "1")
        sources.add(project.load(a), str(w), node="materials")
    return a


def test_unchanged_files_are_not_read_again(root, monkeypatch):
    brain = project.load(root)
    path = root / "vault/brain/One.md"
    old = time.time() - 60
    for p in root.rglob("*"):
        if p.is_file() and ".git" not in p.parts and ".brain" not in p.parts:
            os.utime(p, (old, old))
    first = history.snapshot(brain)
    read, real = [], Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda p: read.append(p.name) or real(p))
    assert history.snapshot(brain)["files"] == first["files"]
    assert "One.md" not in read
    text = path.read_text()
    path.write_text(text.replace("one", "two"))           # the same length
    now = history.snapshot(brain)["files"]["vault/brain/One.md"]["blob"]
    assert now != first["files"]["vault/brain/One.md"]["blob"]
    assert history._read_blob(brain, now) == path.read_bytes()
    path.write_text(text.replace("one", "six"))           # again, right after
    assert history.snapshot(brain)["files"]["vault/brain/One.md"]["blob"] != now
    path.unlink()
    assert "vault/brain/One.md" not in history.snapshot(brain)["files"]


def test_sources_are_asked_at_once_and_one_failing_stops_no_other(root, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(root)
    page2 = tmp_path / "w2/w2-page.md"
    page2.write_text("# w2\n\nnew words\n")
    g(tmp_path / "w2", "commit", "-qam", "2")
    (tmp_path / "w1").rename(tmp_path / "moved")
    times, real = [], sources.download

    def slow(brain, source):
        times.append(time.monotonic())
        time.sleep(0.4)
        real(brain, source)
    monkeypatch.setattr(sources, "download", slow)
    assert cli.main(["update"]) == 1
    out = capsys.readouterr().out
    assert len(times) == 2 and times[1] - times[0] < 0.3
    assert out.count("ERROR") == 1 and "w2" in out
    assert any("new words" in p.read_text() for p in (root / "vault/brain").glob("*.md"))


def test_sync_asks_the_server_once_when_there_is_nothing_to_share(root, tmp_path, monkeypatch):
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(tmp_path / "r.git")], check=True)
    g(root, "remote", "add", "origin", str(tmp_path / "r.git"))
    g(root, "branch", "-M", "main")
    asked, real = [], gitsync.git

    def count(folder, *args, **kw):
        if args[0] in ("pull", "push", "fetch", "ls-remote"):
            asked.append(args[0])
        return real(folder, *args, **kw)
    monkeypatch.setattr(gitsync, "git", count)
    assert gitsync.sync(project.load(root))[-1] == "pushed"             # an empty repository
    asked.clear()
    assert gitsync.sync(project.load(root)) == ["nothing to share; already up to date"]
    assert asked == ["pull"]
    asked.clear()
    (root / "vault/brain/One.md").write_text(page("One", "changed", nodes=["materials"]))
    assert gitsync.sync(project.load(root))[-1] == "pushed" and asked == ["pull", "push"]
    assert g(root, "rev-parse", "HEAD") == g(tmp_path / "r.git", "rev-parse", "main")


def test_a_slow_command_says_where_its_time_went(monkeypatch, capsys):
    with timing.command():
        pass
    assert capsys.readouterr().out == ""
    monkeypatch.setattr(timing, "SLOW", 0.0)
    timing._spent.clear()
    with timing.command():
        timing._spent.update({"getting the sources": 40.0, "safety copy": 2.0})
    assert "getting the sources 40s, safety copy 2s" in capsys.readouterr().out
