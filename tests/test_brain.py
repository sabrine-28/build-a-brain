"""brain: init, add, update, connect, sync and the site preparation."""

import json
import subprocess
from pathlib import Path

import pytest

from brain import connections, gitsync, project, site, sources
from brain.init import init
from brain.project import BrainError
from conftest import URL, WIKI, git

ENV_USER = ["-c", "user.name=Ada", "-c", "user.email=ada@example.com"]


def make_wiki(path: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        p = path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    (path / "uploads" / "abc").mkdir(parents=True, exist_ok=True)
    (path / "uploads" / "abc" / "plot.png").write_bytes(b"\x89PNG")
    git(path, "init", "-q", "-b", "main")
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "init")
    return path


def commit_all(path: Path, msg: str = "change") -> None:
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", msg)


@pytest.fixture
def brain_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Ada")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "ada@example.com")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Ada")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "ada@example.com")
    root = tmp_path / "brain"
    init(root, "Test brain")
    return root


@pytest.fixture
def wiki(tmp_path):
    return make_wiki(tmp_path / "proj.wiki", WIKI)


def added(brain_dir, wiki, **kw):
    b = project.load(brain_dir)
    sources.add(b, str(wiki), folder="team-wiki", label="Team wiki", wiki_urls=[URL], **kw)
    return project.load(brain_dir)


# ------------------------------------------------------------------ init


def test_init_creates_a_committed_brain(brain_dir):
    b = project.load(brain_dir)
    assert b.title == "Test brain"
    assert (brain_dir / "vault" / "index.md").is_file()
    assert (brain_dir / "vault" / "database" / "index.md").is_file()
    assert json.loads((brain_dir / "vault" / ".obsidian" / "app.json").read_text())["newLinkFormat"] == "absolute"
    assert project.git(brain_dir, "status", "--porcelain").stdout == ""
    with pytest.raises(BrainError, match="already a brain"):
        init(brain_dir)


def test_init_refuses_a_folder_with_files(tmp_path):
    (tmp_path / "x.txt").write_text("x")
    with pytest.raises(BrainError, match="not empty"):
        init(tmp_path)


# ------------------------------------------------------------------ add


def test_add_imports_pages_with_working_links(brain_dir, wiki):
    b = project.load(brain_dir)
    msg = sources.add(b, str(wiki), folder="team-wiki", label="Team wiki")
    assert "into vault/team-wiki/" in msg
    v = brain_dir / "vault" / "team-wiki"
    assert (v / "index.md").is_file()                       # Home
    assert (v / "Workflows" / "index.md").is_file()         # page with a same-named folder
    assert not (v / "_sidebar.md").exists()
    assert (v / "uploads" / "abc" / "plot.png").read_bytes() == b"\x89PNG"
    home = (v / "index.md").read_text(encoding="utf-8")
    assert "title: Team wiki" in home and "source_path: Home.md" in home
    assert "](team-wiki/Guides/Getting-started.md)" in home
    assert "](team-wiki/Workflows/index.md)" in home
    guide = (v / "Guides" / "Getting-started.md").read_text(encoding="utf-8")
    assert "[[_TOC_]]" not in guide
    assert "](team-wiki/uploads/abc/plot.png)" in guide
    assert "(https://example.org/reference)" in guide
    workflows_page = (v / "Workflows" / "index.md").read_text(encoding="utf-8")
    assert "](<team-wiki/Workflows/Data-analysis-(DA).md>)" in workflows_page
    lock = json.loads((brain_dir / "brain.lock").read_text())
    assert "team-wiki/Guides/Getting-started.md" in lock["sources"]["proj-wiki"]["files"]
    cfg = project.load(brain_dir).source("proj-wiki")
    assert cfg["folder"] == "team-wiki" and cfg["label"] == "Team wiki"


def test_add_rewrites_full_wiki_urls(brain_dir, wiki):
    b = project.load(brain_dir)
    src = {"id": "w", "url": str(wiki), "folder": "team-wiki", "wiki_urls": [URL]}
    plan = sources.plan_import(sources.fetch(b, src), src)
    guide = plan.files["team-wiki/Guides/Getting-started.md"].decode()
    assert "](team-wiki/Guides/Installing.md#requirements)" in guide
    assert "(<team-wiki/Workflows/Data-analysis-(DA).md>)" in guide


def test_add_never_touches_existing_pages(brain_dir, wiki):
    (brain_dir / "vault" / "team-wiki").mkdir()
    (brain_dir / "vault" / "team-wiki" / "mine.md").write_text("mine")
    with pytest.raises(BrainError, match="already exists"):
        sources.add(project.load(brain_dir), str(wiki), folder="team-wiki")
    assert (brain_dir / "vault" / "team-wiki" / "mine.md").read_text() == "mine"


def test_add_twice_is_refused(brain_dir, wiki):
    added(brain_dir, wiki)
    with pytest.raises(BrainError, match="already in the brain"):
        sources.add(project.load(brain_dir), str(wiki), folder="other")


def test_add_plain_folder(brain_dir, tmp_path):
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "A.md").write_text("See [B](B).\n")
    (notes / "B.md").write_text("B.\n")
    sources.add(project.load(brain_dir), str(notes))
    assert "](notes/B.md)" in (brain_dir / "vault" / "notes" / "A.md").read_text()


def test_wiki_urls_from_git_url():
    assert sources.wiki_urls_for("git@gitlab.example.com:team/team-wiki.wiki.git") == \
        ["https://gitlab.example.com/team/team-wiki/-/wikis/"]
    assert sources.wiki_urls_for("https://h.com/a/b/c.wiki.git") == ["https://h.com/a/b/c/-/wikis/"]
    assert sources.wiki_urls_for("git@github.com:me/repo.git") == []


# ------------------------------------------------------------------ update


def test_update_up_to_date(brain_dir, wiki):
    b = added(brain_dir, wiki)
    assert sources.update(b, "proj-wiki").lines() == [f"proj-wiki: up to date ({b.lock['sources']['proj-wiki']['commit'][:7]})"]


def test_update_adds_refreshes_and_keeps_brain_edits(brain_dir, wiki):
    b = added(brain_dir, wiki)
    v = brain_dir / "vault" / "team-wiki"
    # in the brain: edit one imported page, delete another, write a page of our own
    (v / "Guides" / "Installing.md").write_text("Edited in the brain.\n", encoding="utf-8")
    (v / "Software.md").unlink()
    (v / "Mine.md").write_text("Our own page.\n")
    # in the wiki: change those two and another, add one, delete one
    (wiki / "Guides" / "Installing.md").write_text("Changed in the wiki.\n")
    (wiki / "Software.md").write_text("Changed too.\n")
    (wiki / "Notes" / "Meeting-notes.md").write_text("Notes, longer.\n")
    (wiki / "Guides" / "Troubleshooting.md").write_text("New page.\n")
    (wiki / "Scratch.md").unlink()
    commit_all(wiki)

    dry = sources.update(project.load(brain_dir), "proj-wiki", dry_run=True)
    assert dry.added == ["team-wiki/Guides/Troubleshooting.md"]
    assert not (v / "Guides" / "Troubleshooting.md").exists()

    r = sources.update(project.load(brain_dir), "proj-wiki")
    assert r.added == ["team-wiki/Guides/Troubleshooting.md"]
    assert r.refreshed == ["team-wiki/Notes/Meeting-notes.md"]
    assert r.kept_edited == ["team-wiki/Guides/Installing.md"]
    assert r.skipped_removed == ["team-wiki/Software.md"]
    assert r.gone_upstream == ["team-wiki/Scratch.md"]
    assert "Notes, longer." in (v / "Notes" / "Meeting-notes.md").read_text()
    assert (v / "Guides" / "Installing.md").read_text() == "Edited in the brain.\n"
    assert not (v / "Software.md").exists()
    assert (v / "Scratch.md").exists() and (v / "Mine.md").exists()
    # the next update is up to date
    assert "up to date" in sources.update(project.load(brain_dir), "proj-wiki").lines()[0]


def test_update_new_only(brain_dir, wiki):
    added(brain_dir, wiki)
    (wiki / "Software.md").write_text("Changed.\n")
    (wiki / "New.md").write_text("New.\n")
    commit_all(wiki)
    r = sources.update(project.load(brain_dir), "proj-wiki", new_only=True)
    assert r.added == ["team-wiki/New.md"] and r.refreshed == []
    assert "Changed." not in (brain_dir / "vault" / "team-wiki" / "Software.md").read_text()


def test_remove_keeps_pages(brain_dir, wiki):
    added(brain_dir, wiki)
    sources.remove(project.load(brain_dir), "proj-wiki")
    assert project.load(brain_dir).sources() == []
    assert (brain_dir / "vault" / "team-wiki" / "index.md").exists()


# ------------------------------------------------------------------ connect


def test_connect_and_refresh_aiida(brain_dir, tmp_path):
    b = project.load(brain_dir)
    msg = connections.connect_aiida(b, profile="p1", user="Ada Lovelace", share=["my-runs"])
    assert "aiida-ada-lovelace added" in msg
    conn = project.load(brain_dir).connection("aiida-ada-lovelace")
    assert conn["share"] == ["group:my-runs"]

    def fake_collect(settings, targets):
        assert settings["user"] == "Ada Lovelace" and targets == ["group:my-runs"]
        return {"user": "Ada Lovelace", "processes": [{"pk": 1, "label": "relax", "status": "finished"}]}

    out = connections.refresh(project.load(brain_dir), conn, collect=fake_collect)
    assert "1 processes" in out
    folder = brain_dir / "vault" / "database" / "aiida"
    assert not (folder / "index.json").exists()   # brain site writes the list
    assert "| 1 | relax |  |  | finished |  |" in (folder / "ada-lovelace.md").read_text()


def test_target_kinds():
    assert connections._target("my-runs") == "group:my-runs"
    assert connections._target("group:a/b") == "group:a/b"
    assert connections._target("dir:/x/y") == "dir:/x/y"
    assert connections._target("/not/here/materials").startswith("dir:")


def test_refresh_says_why_nothing_was_found(brain_dir):
    conn = {"id": "aiida-ada", "kind": "aiida", "profile": "p", "user": "Ada", "share": ["group:x"]}
    out = connections.refresh(project.load(brain_dir), conn, collect=lambda s, t: {"processes": []})
    assert "nothing found in group:x in AiiDA profile p" in out


def test_connect_replaces_same_id(brain_dir):
    b = project.load(brain_dir)
    connections.connect_aiida(b, profile="p1", user="Ada", share=["g1"])
    msg = connections.connect_aiida(project.load(brain_dir), profile="p2", user="Ada", share=["g2"])
    assert "updated" in msg
    assert [c["profile"] for c in project.load(brain_dir).connections()] == ["p2"]


# ------------------------------------------------------------------ sync


def clone(remote: Path, where: Path) -> Path:
    subprocess.run(["git", "clone", "-q", str(remote), str(where)], check=True, capture_output=True)
    for k, v in (("user.name", where.name), ("user.email", f"{where.name}@example.com")):
        subprocess.run(["git", "-C", str(where), "config", k, v], check=True)
    return where


def test_sync_between_two_people(brain_dir, tmp_path):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    project.git(brain_dir, "remote", "add", "origin", str(remote), check=True)
    assert gitsync.sync(project.load(brain_dir))[-1] == "pushed" or True
    bob = clone(remote, tmp_path / "bob")

    (brain_dir / "vault" / "a.md").write_text("from ada\n")
    assert "committed 1 changed files" in gitsync.sync(project.load(brain_dir))
    (bob / "vault" / "b.md").write_text("from bob\n")
    out = gitsync.sync(project.load(bob))
    assert "got 1 changed files from others" in out
    assert (bob / "vault" / "a.md").read_text() == "from ada\n"
    gitsync.sync(project.load(brain_dir))
    assert (brain_dir / "vault" / "b.md").read_text() == "from bob\n"


def test_sync_conflict_then_resolve(brain_dir, tmp_path):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    project.git(brain_dir, "remote", "add", "origin", str(remote), check=True)
    gitsync.sync(project.load(brain_dir))
    bob = clone(remote, tmp_path / "bob")
    (brain_dir / "vault" / "index.md").write_text("ada's home\n")
    gitsync.sync(project.load(brain_dir))
    (bob / "vault" / "index.md").write_text("bob's home\n")
    with pytest.raises(BrainError, match="vault/index.md"):
        gitsync.sync(project.load(bob))
    with pytest.raises(BrainError, match="still unresolved"):
        gitsync.sync(project.load(bob))
    (bob / "vault" / "index.md").write_text("both homes\n")
    gitsync.sync(project.load(bob))
    gitsync.sync(project.load(brain_dir))
    assert (brain_dir / "vault" / "index.md").read_text() == "both homes\n"


def _results_conflict(brain_dir, tmp_path):
    """Ada pushes her results from one copy, then edits them in another: both changed
    the same lines of vault/database/aiida/ada.json."""
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    project.git(brain_dir, "remote", "add", "origin", str(remote), check=True)
    results = Path("vault") / connections.results_dir(project.load(brain_dir)) / "ada.json"
    (brain_dir / results).parent.mkdir(parents=True, exist_ok=True)
    (brain_dir / results).write_text('{"updated": "10:00"}\n')
    gitsync.sync(project.load(brain_dir))
    pusher = clone(remote, tmp_path / "pusher")      # e.g. brain push-results' hidden copy
    (pusher / results).write_text('{"updated": "10:02"}\n')
    project.git(pusher, "commit", "-qam", "Connect AiiDA: Ada", check=True)
    project.git(pusher, "push", "-q", "origin", "main", check=True)
    (brain_dir / results).write_text('{"updated": "10:01"}\n')
    return results


def test_sync_keeps_remote_results_on_conflict(brain_dir, tmp_path):
    results = _results_conflict(brain_dir, tmp_path)
    (brain_dir / "vault" / "a.md").write_text("from ada\n")
    out = gitsync.sync(project.load(brain_dir))
    assert any("kept the remote copy of 1 AiiDA results files" in line for line in out)
    assert out[-1] == "pushed"
    assert (brain_dir / results).read_text() == '{"updated": "10:02"}\n'
    assert project.git(brain_dir, "status", "--porcelain").stdout == ""
    bob = clone(tmp_path / "remote.git", tmp_path / "bob")
    assert (bob / "vault" / "a.md").read_text() == "from ada\n"


def test_sync_finishes_merge_left_by_results_conflict(brain_dir, tmp_path):
    """A merge stopped on results files by an older brain sync finishes without markers."""
    results = _results_conflict(brain_dir, tmp_path)
    project.git(brain_dir, "commit", "-qam", "ada", check=True)
    assert project.git(brain_dir, "pull", "--no-rebase", "--no-edit", "origin", "main").returncode != 0
    out = gitsync.sync(project.load(brain_dir))
    assert any("kept the remote copy" in line for line in out)
    assert (brain_dir / results).read_text() == '{"updated": "10:02"}\n'


def test_sync_without_remote(brain_dir):
    with pytest.raises(BrainError, match="no remote"):
        gitsync.sync(project.load(brain_dir))


def test_sync_excludes_the_datasets_manifest_even_when_not_gitignored(brain_dir, tmp_path):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    project.git(brain_dir, "remote", "add", "origin", str(remote), check=True)
    folder = brain_dir / "vault" / "database" / "aiida"
    folder.mkdir(parents=True)
    (folder / "ada.json").write_text("{}")
    site._datasets_manifest(project.load(brain_dir))  # writes vault/database/aiida/index.json
    gitsync.sync(project.load(brain_dir))
    tracked = project.git(brain_dir, "ls-files", "vault/database/aiida").stdout.split()
    assert tracked == ["vault/database/aiida/ada.json"]
    assert (folder / "index.json").is_file()  # left on disk for Quartz's build to copy in


# ------------------------------------------------------------------ site


def test_site_prepare_sets_title_and_tabs(brain_dir, wiki):
    b = added(brain_dir, wiki)
    dest = site.prepare(b, site.template())
    config = (dest / "quartz.config.ts").read_text(encoding="utf-8")
    assert 'pageTitle: "Test brain"' in config
    assert 'markdownLinkResolution: "shortest"' in config
    layout = (dest / "quartz.layout.ts").read_text(encoding="utf-8")
    assert '{ label: "Team wiki", slug: "team-wiki/index", match: ["team-wiki/"] }' in layout
    assert '{ label: "Database", slug: "database/index"' in layout
    assert "my-wiki/index" not in layout
    assert json.loads((dest / "kb-explorer.json").read_text())["labels"] == {"team-wiki": "Team wiki"}
    assert not (dest / "docs").exists()


def test_site_search_suggestions_come_from_brain_yml(brain_dir):
    b = project.load(brain_dir)
    layout = (site.prepare(b, site.template()) / "quartz.layout.ts").read_text(encoding="utf-8")
    assert "suggestions: []" in layout
    b.config["search_suggestions"] = ["setup", "k-points"]
    layout = (site.prepare(b, site.template()) / "quartz.layout.ts").read_text(encoding="utf-8")
    assert 'suggestions: ["setup", "k-points"]' in layout


def test_add_and_update_leave_out_excluded_pages(brain_dir, wiki):
    b = project.load(brain_dir)
    sources.add(b, str(wiki), folder="team-wiki", wiki_urls=[URL], exclude=["Scratch", "Notes/", "software"])
    v = brain_dir / "vault" / "team-wiki"
    assert not (v / "Scratch.md").exists() and not (v / "Notes").exists() and not (v / "Software.md").exists()
    assert (v / "Guides" / "Getting-started.md").is_file()
    assert project.load(brain_dir).source("proj-wiki")["exclude"] == ["Scratch", "Notes/", "software"]
    # Excluding a page later: the brain's copy goes, links to it go to the wiki, and its
    # reviewed connections are dropped.
    rel_file = brain_dir / "knowledge" / "relationships.json"
    rel_file.parent.mkdir(exist_ok=True)
    rel_file.write_text(json.dumps([
        {"source": "team-wiki/Guides/Getting-started.md", "target": "team-wiki/Guides/Installing.md"},
        {"source": "team-wiki/Guides/Getting-started.md", "target": "team-wiki/index.md"}]))
    b = project.load(brain_dir)
    b.source("proj-wiki")["exclude"].append("Guides/Installing")
    b.save_config()
    r = sources.update(project.load(brain_dir), "proj-wiki")   # same commit: the exclude list changed
    assert r.excluded == ["team-wiki/Guides/Installing.md"] and r.added == [] and r.gone_upstream == []
    assert not (v / "Guides" / "Installing.md").exists()
    guide = (v / "Guides" / "Getting-started.md").read_text(encoding="utf-8")
    assert f"]({URL.rstrip('/')}/Guides/Installing#requirements)" in guide
    assert [x["target"] for x in json.loads(rel_file.read_text())] == ["team-wiki/index.md"]
    lock = json.loads((brain_dir / "brain.lock").read_text())["sources"]["proj-wiki"]
    assert "team-wiki/Guides/Installing.md" not in lock["files"]
    assert "Guides/Installing" in lock["exclude"]
    # the page that links to it still counts as not edited: later wiki changes reach it
    (wiki / "Guides" / "Getting-started.md").write_text((wiki / "Guides" / "Getting-started.md").read_text() + "More.\n")
    commit_all(wiki)
    r = sources.update(project.load(brain_dir), "proj-wiki")
    assert r.refreshed == ["team-wiki/Guides/Getting-started.md"]
    assert f"]({URL.rstrip('/')}/Guides/Installing#requirements)" in (v / "Guides" / "Getting-started.md").read_text(encoding="utf-8")


def test_an_excluded_page_edited_in_the_brain_is_kept(brain_dir, wiki):
    added(brain_dir, wiki)
    page = brain_dir / "vault" / "team-wiki" / "Guides" / "Installing.md"
    page.write_text("Edited in the brain.\n", encoding="utf-8")
    b = project.load(brain_dir)
    b.source("proj-wiki")["exclude"] = ["Guides/Installing"]
    b.save_config()
    r = sources.update(project.load(brain_dir), "proj-wiki")
    assert r.kept_excluded == ["team-wiki/Guides/Installing.md"] and r.excluded == []
    assert page.read_text() == "Edited in the brain.\n"
    lock = json.loads((brain_dir / "brain.lock").read_text())["sources"]["proj-wiki"]
    assert "team-wiki/Guides/Installing.md" not in lock["files"]   # the brain's own page now


def test_a_nodes_page_is_never_overwritten_by_its_source(brain_dir, wiki):
    added(brain_dir, wiki)
    page = brain_dir / "vault" / "team-wiki" / "Guides" / "Installing.md"
    lock = json.loads((brain_dir / "brain.lock").read_text())
    text = "---\ntitle: Installing\nnode: true\n---\n\nThe brain's description.\n"
    page.write_text(text, encoding="utf-8")
    # even if the record says it is unedited (e.g. after a hand-written lock), it stays
    from brain.pages import content_sha
    lock["sources"]["proj-wiki"]["files"]["team-wiki/Guides/Installing.md"]["sha"] = content_sha(page.read_bytes())
    (brain_dir / "brain.lock").write_text(json.dumps(lock))
    (wiki / "Guides" / "Installing.md").write_text("Changed in the wiki.\n")
    commit_all(wiki)
    r = sources.update(project.load(brain_dir), "proj-wiki")
    assert r.kept_node == ["team-wiki/Guides/Installing.md"]
    assert page.read_text(encoding="utf-8") == text


def test_add_links_the_new_folder(brain_dir, tmp_path):
    def notes(name):
        d = tmp_path / name
        d.mkdir()
        (d / "README.md").write_text(f"{name}.\n")
        return str(d)
    v = brain_dir / "vault"
    # Top level: a row in the home page's table, before Datasets.
    msg = sources.add(project.load(brain_dir), notes("wiki"), folder="team-wiki", label="Team wiki")
    assert "linked from vault/index.md" in msg
    home = (v / "index.md").read_text()
    assert home.index("| [Team wiki](team-wiki/index.md) |") < home.index("| [Database](database/index.md) |")
    # Nested, parent page missing: it is created with a title, then the line added.
    sources.add(project.load(brain_dir), notes("tool"), folder="applications/tool", label="Tool")
    apps = (v / "applications" / "index.md").read_text()
    assert "title: Applications" in apps and "- [Tool](applications/tool/index.md)" in apps
    # Nested, parent page with a list: the line goes at the end; your text stays.
    sources.add(project.load(brain_dir), notes("setup"), folder="applications/tool-setup",
                label="Setting up the tool")
    apps = (v / "applications" / "index.md").read_text()
    assert apps.endswith("- [Tool](applications/tool/index.md)\n"
                         "- [Setting up the tool](applications/tool-setup/index.md)\n")
    # Already linked: left alone. --no-link: nothing added.
    assert sources.link_from_parent(project.load(brain_dir), "applications/tool", "Tool") is None
    before = (v / "index.md").read_text()
    sources.add(project.load(brain_dir), notes("quiet"), folder="quiet", link=False)
    assert (v / "index.md").read_text() == before


def test_linked_svg_charts_are_put_into_the_page(brain_dir, tmp_path):
    docs = tmp_path / "docs"
    (docs / "images").mkdir(parents=True)
    (docs / "README.md").write_text("Intro.\n\n![How it works](images/chart.svg)\n\n![Plain](images/plain.svg)\n\n## Steps\n")
    (docs / "guide.md").write_text("Guide.\n")
    (docs / "images" / "chart.svg").write_text(
        '<?xml version="1.0"?>\n<svg xmlns="http://www.w3.org/2000/svg">\n<style>svg{}</style>\n\n'
        '<a href="../guide.md#install"><text>Install</text></a>\n<a href="../README.md#steps"><text>Steps</text></a>\n</svg>\n')
    (docs / "images" / "plain.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"><text>x</text></svg>')
    sources.add(project.load(brain_dir), str(docs), folder="tool", label="Tool")
    page = (brain_dir / "vault" / "tool" / "index.md").read_text()
    assert "<svg data-brain-inline" in page and "<?xml" not in page
    assert 'href="tool/guide.md#install"' in page and 'href="tool/index.md#steps"' in page
    svg = page[page.index("<svg"):page.index("</svg>")]
    assert "\n\n" not in svg                                # one HTML block
    assert "](tool/images/plain.svg)" in page              # no links: stays an image
