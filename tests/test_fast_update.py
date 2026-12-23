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


def _count_opens(root, monkeypatch, run):
    opened, real = [], Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda p: opened.append(str(p)) or real(p))
    text = Path.read_text
    monkeypatch.setattr(Path, "read_text", lambda p, *a, **k: opened.append(str(p)) or text(p, *a, **k))
    run()
    return opened


def test_an_update_opens_an_unchanged_page_few_times(root, monkeypatch, capsys):
    monkeypatch.chdir(root)
    cli.main(["update"])
    old = time.time() - 60
    for p in (root / "vault").rglob("*.md"):
        os.utime(p, (old, old))
    opened = _count_opens(root, monkeypatch, lambda: cli.main(["update"]))
    assert opened.count(str(root / "vault/brain/One.md")) <= 2   # the safety copy and the update


def test_a_page_changed_right_after_it_was_read_is_read_again(tmp_path):
    from brain.pages import read_page
    p = tmp_path / "p.md"
    p.write_bytes(b"one\r\ntwo")
    assert read_page(p) == "one\ntwo" and read_page(p, raw=True) == "one\r\ntwo"
    p.write_bytes(b"six\r\ntwo")
    assert read_page(p) == "six\ntwo"
    os.utime(p, (1, 1))
    assert read_page(p) == read_page(p) == "six\ntwo"
    p.write_bytes(b"ten\r\ntwo")
    assert read_page(p) == "ten\ntwo"


def test_a_colleagues_aiida_profile_is_skipped_not_an_error(root, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(root)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.delenv("AIIDA_PATH", raising=False)
    from brain import connections
    connections.connect_aiida(project.load(root), profile="theirs", user="Ada", groups=["g"], machine="other")
    monkeypatch.setattr(connections, "refresh", lambda *a, **k: pytest.fail("AiiDA was started"))
    assert cli.main(["update"]) == 0
    assert "aiida-ada: skipped, Ada's AiiDA profile theirs is not on this computer" in capsys.readouterr().out
    conn = project.load(root).connection("aiida-ada")
    (tmp_path / "home/.aiida").mkdir(parents=True)
    (tmp_path / "home/.aiida/config.json").write_text('{"profiles": {"theirs": {}}}')
    assert connections.elsewhere(conn) is None


def test_the_safety_copy_knows_the_branch_and_a_detached_head(root):
    brain = project.load(root)
    state = history._git_state(brain)
    assert state["head"] == g(root, "rev-parse", "HEAD")
    assert state["branch"] == g(root, "symbolic-ref", "HEAD")
    g(root, "checkout", "-q", "--detach")
    assert history._git_state(brain)["branch"] == ""


def test_an_unchanged_folder_source_is_not_read_again(root, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(root)
    folder = tmp_path / "plain"
    folder.mkdir()
    page_ = folder / "plain-page.md"
    page_.write_text("# Plain\n\nfirst\n")
    old = time.time() - 60
    os.utime(page_, (old, old))
    sources.add(project.load(root), str(folder), node="materials")
    cli.main(["update"])
    opened = _count_opens(root, monkeypatch, lambda: cli.main(["update"]))
    assert str(page_) not in opened
    page_.write_text("# Plain\n\nother\n")            # the same length
    cli.main(["update"])
    assert any("other" in p.read_text() for p in (root / "vault/brain").glob("*.md"))
    page_.write_text("# Plain\n\nthird\n")            # again, right after
    cli.main(["update"])
    assert any("third" in p.read_text() for p in (root / "vault/brain").glob("*.md"))
    (folder / "plain-page.md").unlink()
    (folder / "next.md").write_text("# Next\n\ntext\n")
    cli.main(["update"])
    assert "up to date" not in [line for line in capsys.readouterr().out.splitlines() if "plain" in line][-1]


def test_a_deleted_imported_page_does_not_make_every_update_open_all_pages(root, monkeypatch, capsys):
    monkeypatch.chdir(root)
    next(p for p in (root / "vault/brain").glob("*.md") if "w1" in p.name.lower()).unlink()
    cli.main(["update"])
    old = time.time() - 60
    for p in (root / "vault").rglob("*.md"):
        os.utime(p, (old, old))
    opened = _count_opens(root, monkeypatch, lambda: cli.main(["update"]))
    assert opened.count(str(root / "vault/brain/One.md")) <= 2   # the safety copy and the update


def test_a_branch_that_is_not_there_is_reported(root, monkeypatch, capsys):
    monkeypatch.chdir(root)
    brain = project.load(root)
    brain.config["sources"][0]["branch"] = "nowhere"
    brain.save_config()
    assert cli.main(["update"]) == 1
    assert "branch nowhere not found" in capsys.readouterr().out
