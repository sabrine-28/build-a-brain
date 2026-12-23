"""`brain update` repairs links that lead nowhere: to files of a source that were not
imported, and to pages that were removed."""
import json
import subprocess

import pytest

from brain import cli, project, sources, structure
from brain.check import check
from test_merge import make, page, save


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout.strip()


def read(root, rel):
    return (root / "vault" / rel).read_text(encoding="utf-8")


def problems(root):
    return check(project.load(root))[0]


def update(root, *args):
    return cli.main(["update", *args])


@pytest.fixture
def tool(tmp_path, monkeypatch, request):
    """A brain that mirrors the docs/ folder of a tool's repository."""
    for k in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{k}_NAME", "A")
        monkeypatch.setenv(f"GIT_{k}_EMAIL", "a@b.c")
    repo = tmp_path / "tool"
    for rel, text in {
        "docs/guide.md": "See [the input](../examples/my%20run/in.toml), [`all`](<../examples/> \"title\"), [plans](todo/)"
                         " and [nothing](../nowhere.toml).\n\n`[code](../examples/a.toml)`\n",
        "docs/export.md": "Export.\n", "docs/setup.md": "Setup, then [export](export.md#now) or ![pic](export.md).\n",
        "docs/todo/list.txt.py": "x\n", "examples/my run/in.toml": "a = 1\n"}.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text)
    git(tmp_path, "init", "-q", "-b", "main", str(repo))
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "one")
    if getattr(request, "param", None):
        git(repo, "remote", "add", "origin", request.param)
    root = make(tmp_path / "a", "A", {"work": "all"}, {
        "brain/Own.md": page("Own", "See [**the** export](<brain/export.md>) and [gone](brain/Old.md#x).", nodes=["work"]),
        "brain/Old.md": page("Old", "Old words.", nodes=["work"])})
    sources.add(project.load(root), str(repo), path="docs", sid="tool", node="work", mirror=True)
    (root / "knowledge").mkdir(exist_ok=True)
    (root / "knowledge/relationships.json").write_text(json.dumps([
        {"source": "brain/export.md", "target": "brain/setup.md", "type": "t", "reason": "r"},
        {"source": "brain/Own.md", "target": "brain/setup.md", "type": "t", "reason": "r"}]))
    structure.refresh(project.load(root))
    save(root)
    monkeypatch.chdir(root)
    return root, repo


@pytest.mark.parametrize("tool, base", [
    ("https://github.com/me/tool.git", "https://github.com/me/tool/{}/HEAD/"),
    ("git@gitlab.example.com:group/tool.git", "https://gitlab.example.com/group/tool/-/{}/HEAD/"),
    ("ssh://git@gitlab.example.com:2222/group/tool.git", "https://gitlab.example.com/group/tool/-/{}/HEAD/"),
    ("https://user:s3cret@gitlab.example.com/group/tool.git", "https://gitlab.example.com/group/tool/-/{}/HEAD/")], indirect=["tool"])
def test_links_to_files_not_imported_go_to_the_repository(tool, base):
    root, repo = tool
    assert update(root) == 0
    text = read(root, "brain/guide.md")
    assert f"[the input]({base.format('blob')}examples/my%20run/in.toml)" in text
    assert f"[`all`](<{base.format('tree')}examples> \"title\")" in text
    assert f"[plans]({base.format('tree')}docs/todo)" in text
    assert "s3cret" not in text and "`[code](../examples/a.toml)`" in text
    assert "[nothing](../nowhere.toml)" in text                  # not there either: a real mistake
    assert [p for p in problems(root) if "guide" in p] == ["brain/guide.md: link to `../nowhere.toml`, which does not exist"]
    before = read(root, "brain/guide.md")                        # still the source's page
    update(root)
    assert read(root, "brain/guide.md") == before
    (repo / "docs/guide.md").write_text("New, see [the input](../examples/my%20run/in.toml).\n")
    git(repo, "commit", "-qam", "two")
    brain = project.load(root)
    brain.source("tool").pop("mirror")
    brain.save_config()
    assert update(root) == 0
    assert "New, see [the input](https://" in read(root, "brain/guide.md")


def test_no_web_address_leaves_the_words(tool):
    root, _ = tool
    update(root)
    text = read(root, "brain/guide.md")
    assert "See the input, `all`, plans and [nothing](../nowhere.toml)." in text


@pytest.mark.parametrize("already", [False, True])
def test_a_page_mirror_removed(tool, already):
    root, repo = tool
    git(repo, "rm", "-q", "docs/export.md")
    git(repo, "commit", "-qm", "drop")
    if already:                                                  # removed by an earlier version, and synced
        sources.update(project.load(root), "tool")
        save(root)
    assert update(root) == 0
    assert not (root / "vault/brain/export.md").exists()
    assert "See **the** export and [gone](brain/Old.md#x)." in read(root, "brain/Own.md")
    assert "Setup, then export or pic." in read(root, "brain/setup.md")
    assert [r["source"] for r in json.loads((root / "knowledge/relationships.json").read_text())] == ["brain/Own.md"]
    assert not [p for p in problems(root) if "export" in p]


@pytest.mark.parametrize("answer", ["y", "", None])
@pytest.mark.parametrize("committed", [False, True])
def test_a_page_people_deleted_is_asked_about(tool, monkeypatch, capsys, answer, committed):
    root, _ = tool
    (root / "vault/brain/Old.md").unlink()
    if committed:
        save(root)
    asked = []
    monkeypatch.setattr("sys.stdin.isatty", lambda: answer is not None, raising=False)
    monkeypatch.setattr("builtins.input", lambda q: asked.append(q) or answer)
    assert update(root) == 0
    out = capsys.readouterr().out
    assert "brain/Old.md" in out and "brain/Own.md" in out
    assert len(asked) == (answer is not None)
    text = read(root, "brain/Own.md")
    assert ("and gone." in text) == (answer == "y") and ("[gone](brain/Old.md#x)" in text) == (answer != "y")


def test_a_renamed_page_and_a_wrong_link_are_not_asked_about(tool, capsys):
    root, _ = tool
    (root / "vault/brain/Old.md").rename(root / "vault/brain/Newer.md")
    path = root / "vault/brain/Own.md"
    path.write_text(path.read_text().replace("See ", "[typo](brain/Never.md) See "))
    update(root)
    out = capsys.readouterr().out
    assert "[gone](brain/Newer.md#x)" in path.read_text() and "[typo](brain/Never.md)" in path.read_text()
    assert "Never.md" not in out and "plain text" not in out


@pytest.mark.parametrize("already", [False, True])
def test_an_imported_page_renamed_and_edited_keeps_its_links(tool, capsys, already):
    root, _ = tool
    path = root / "vault/brain/exporting.md"
    (root / "vault/brain/export.md").rename(path)
    path.write_text(path.read_text().replace("title: export", "title: Exporting").replace("Export.", "Rewritten here."))
    if already:                                                  # an earlier version missed it, and it was synced
        lock = json.loads((root / "brain.lock").read_text())
        lock["pages"].pop("brain/export.md")
        lock["sources"]["tool"]["files"]["brain/exporting.md"] = lock["sources"]["tool"]["files"].pop("brain/export.md")
        (root / "brain.lock").write_text(json.dumps(lock))
        save(root)
    update(root)
    out = capsys.readouterr().out
    assert "export -> exporting" in out
    assert "[**the** export](<brain/exporting.md>)" in read(root, "brain/Own.md") \
        or "[**the** export](brain/exporting.md)" in read(root, "brain/Own.md")
    assert "[export](brain/exporting.md#now)" in read(root, "brain/setup.md")
    assert [r["source"] for r in json.loads((root / "knowledge/relationships.json").read_text())] \
        == ["brain/exporting.md", "brain/Own.md"]
    assert not [p for p in problems(root) if "export" in p]


def test_many_dead_links_do_not_mean_many_git_calls(tool, monkeypatch):
    from brain import deadlinks
    root, _ = tool
    (root / "vault/brain/Old.md").unlink()
    path = root / "vault/brain/Own.md"
    path.write_text(path.read_text() + "\n".join(f"[{i}](brain/Never{i}.md)" for i in range(50)))
    save(root)
    calls, real = [], deadlinks.git
    monkeypatch.setattr(deadlinks, "git", lambda *a, **k: calls.append(a) or real(*a, **k))
    assert list(deadlinks.deleted(project.load(root))) == ["brain/Old.md"]
    assert len(calls) < 8
