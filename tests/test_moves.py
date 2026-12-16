"""brain move, and brain update following pages wherever they are in the brain."""

import json

import pytest

from brain import moves, project, sources
from brain.project import BrainError
from test_brain import added, brain_dir, commit_all, wiki  # noqa: F401  (fixtures)


def lock(brain_dir):
    return json.loads((brain_dir / "brain.lock").read_text())


def files(brain_dir):
    return lock(brain_dir)["sources"]["proj-wiki"]["files"]


# ------------------------------------------------------------------ brain move


def test_move_page_rewrites_links_and_keeps_its_record(brain_dir, wiki):
    b = added(brain_dir, wiki)
    v = brain_dir / "vault"
    (v / "notes.md").write_text("Our page: [install](<team-wiki/Guides/Installing.md#req>).\n")
    out = moves.move(b, "team-wiki/Guides/Installing.md", "software/")
    assert out[0] == "vault/team-wiki/Guides/Installing.md -> vault/software/Installing.md"
    assert (v / "software" / "Installing.md").is_file()
    assert not (v / "team-wiki" / "Guides" / "Installing.md").exists()
    # links to it, from imported pages and our own, follow it (anchor kept)
    guide = (v / "team-wiki" / "Guides" / "Getting-started.md").read_text()
    assert "](software/Installing.md#requirements)" in guide
    assert "(<software/Installing.md#req>)" in (v / "notes.md").read_text()
    # its record follows it; the redirect is kept
    recs = files(brain_dir)
    assert "software/Installing.md" in recs and "team-wiki/Guides/Installing.md" not in recs
    assert lock(brain_dir)["redirects"]["team-wiki/Guides/Installing.md"] == "software/Installing.md"


def test_move_folder_into_folder_and_rename(brain_dir, wiki):
    b = added(brain_dir, wiki)
    v = brain_dir / "vault"
    (v / "methods").mkdir()
    moves.move(b, "team-wiki/Guides", "methods")
    assert (v / "methods" / "Guides" / "Getting-started.md").is_file()
    assert not (v / "team-wiki" / "Guides").exists()
    moves.move(project.load(brain_dir), "methods/Guides/Getting-started.md", "methods/Start-here.md")
    assert (v / "methods" / "Start-here.md").is_file()
    home = (v / "team-wiki" / "index.md").read_text()
    assert "](methods/Start-here.md)" in home
    # a chain of moves leaves one redirect per old path, pointing at the newest place
    assert lock(brain_dir)["redirects"]["team-wiki/Guides/Getting-started.md"] == "methods/Start-here.md"


def test_moved_page_relative_links_still_work(brain_dir, wiki):
    b = added(brain_dir, wiki)
    v = brain_dir / "vault"
    (v / "team-wiki" / "Mine.md").write_text("See [software](Software.md) and [flows](Workflows/index.md).\n")
    moves.move(b, "team-wiki/Mine.md", "elsewhere/Mine.md")
    text = (v / "elsewhere" / "Mine.md").read_text()
    assert "](team-wiki/Software.md)" in text and "](team-wiki/Workflows/index.md)" in text


def test_move_refuses_overwriting_and_missing(brain_dir, wiki):
    b = added(brain_dir, wiki)
    with pytest.raises(BrainError, match="already exists"):
        moves.move(b, "team-wiki/Software.md", "team-wiki/Scratch.md")
    with pytest.raises(BrainError, match="does not exist"):
        moves.move(b, "team-wiki/Nope.md", "x/")
    with pytest.raises(BrainError, match="into itself"):
        moves.move(b, "team-wiki/Guides", "team-wiki/Guides/sub")


def test_move_dry_run_moves_nothing(brain_dir, wiki):
    b = added(brain_dir, wiki)
    out = moves.move(b, "team-wiki/Software.md", "software/", dry_run=True)
    assert "dry run" in out[0]
    assert (brain_dir / "vault" / "team-wiki" / "Software.md").exists()


def test_move_updates_relationships(brain_dir, wiki):
    b = added(brain_dir, wiki)
    rel = brain_dir / "knowledge" / "relationships.json"
    rel.parent.mkdir()
    rel.write_text(json.dumps([{"source": "team-wiki/Software.md", "target": "team-wiki/index.md",
                                "type": "explains", "reason": "r"}]))
    out = moves.move(b, "team-wiki/Software.md", "software/")
    assert json.loads(rel.read_text())[0]["source"] == "software/Software.md"
    assert any("connections" in line for line in out)


# ------------------------------------------------------------------ update follows moved pages


def test_update_refreshes_a_moved_page(brain_dir, wiki):
    b = added(brain_dir, wiki)
    moves.move(b, "team-wiki/Notes", "meetings")   # meetings/ does not exist: a rename
    (wiki / "Notes" / "Meeting-notes.md").write_text("Notes, longer. See [Software](Software).\n")
    commit_all(wiki)
    r = sources.update(project.load(brain_dir), "proj-wiki")
    assert r.refreshed == ["meetings/Meeting-notes.md"]
    page = (brain_dir / "vault" / "meetings" / "Meeting-notes.md").read_text()
    assert "Notes, longer." in page and "](team-wiki/Software.md)" in page
    assert not (brain_dir / "vault" / "team-wiki" / "Notes").exists()   # not imported again
    assert "up to date" in sources.update(project.load(brain_dir), "proj-wiki").lines()[0]


def test_update_points_links_at_moved_pages(brain_dir, wiki):
    b = added(brain_dir, wiki)
    moves.move(b, "team-wiki/Software.md", "software/")
    (wiki / "Home.md").write_text("Welcome, changed. See [Software](Software).\n")
    commit_all(wiki)
    sources.update(project.load(brain_dir), "proj-wiki")
    home = (brain_dir / "vault" / "team-wiki" / "index.md").read_text()
    assert "changed" in home and "](software/Software.md)" in home
    # a page whose links were rewritten by the move is still "not edited", so it refreshes
    assert "team-wiki/index.md" in files(brain_dir)


def test_page_with_links_rewritten_by_a_move_still_refreshes(brain_dir, wiki):
    b = added(brain_dir, wiki)
    moves.move(b, "team-wiki/Guides/Installing.md", "software/")   # rewrites Getting-started
    (wiki / "Guides" / "Getting-started.md").write_text("Rewritten in the wiki. [Install](Guides/Installing).\n")
    commit_all(wiki)
    r = sources.update(project.load(brain_dir), "proj-wiki")
    assert "team-wiki/Guides/Getting-started.md" in r.refreshed
    text = (brain_dir / "vault" / "team-wiki" / "Guides" / "Getting-started.md").read_text()
    assert "Rewritten in the wiki." in text and "](software/Installing.md)" in text


def test_update_keeps_edits_to_a_moved_page(brain_dir, wiki):
    b = added(brain_dir, wiki)
    moves.move(b, "team-wiki/Software.md", "software/")
    (brain_dir / "vault" / "software" / "Software.md").write_text("Ours now.\n")
    (wiki / "Software.md").write_text("Changed in the wiki.\n")
    commit_all(wiki)
    r = sources.update(project.load(brain_dir), "proj-wiki")
    assert r.kept_edited == ["software/Software.md"]
    assert (brain_dir / "vault" / "software" / "Software.md").read_text() == "Ours now.\n"


def test_update_finds_a_page_moved_by_hand(brain_dir, wiki):
    added(brain_dir, wiki)
    v = brain_dir / "vault"
    (v / "software").mkdir()
    (v / "team-wiki" / "Software.md").replace(v / "software" / "Python.md")   # e.g. in Obsidian
    (wiki / "Software.md").write_text("Changed in the wiki.\n")
    commit_all(wiki)
    r = sources.update(project.load(brain_dir), "proj-wiki")
    assert r.found_moved == ["team-wiki/Software.md -> software/Python.md"]
    assert r.refreshed == ["software/Python.md"] and r.skipped_removed == []
    assert "Changed in the wiki." in (v / "software" / "Python.md").read_text()


def test_update_still_skips_a_deleted_page(brain_dir, wiki):
    added(brain_dir, wiki)
    (brain_dir / "vault" / "team-wiki" / "Software.md").unlink()
    (wiki / "Software.md").write_text("Changed.\n")
    commit_all(wiki)
    r = sources.update(project.load(brain_dir), "proj-wiki")
    assert r.skipped_removed == ["team-wiki/Software.md"]
    assert not (brain_dir / "vault" / "team-wiki" / "Software.md").exists()


# ------------------------------------------------------------------ placing new pages


def test_new_page_follows_the_pages_beside_it(brain_dir, wiki):
    b = added(brain_dir, wiki)
    moves.move(b, "team-wiki/Guides", "methods/")   # methods/ does not exist: a rename
    (wiki / "Guides" / "Troubleshooting.md").write_text("New page. [Install](Guides/Installing).\n")
    commit_all(wiki)
    r = sources.update(project.load(brain_dir), "proj-wiki")
    assert r.added == ["methods/Troubleshooting.md"]
    assert r.placed == ["methods/Troubleshooting.md (next to the pages beside it)"]
    text = (brain_dir / "vault" / "methods" / "Troubleshooting.md").read_text()
    assert "](methods/Installing.md)" in text
    assert files(brain_dir)["methods/Troubleshooting.md"]["from"] == "Guides/Troubleshooting.md"


def test_new_page_by_rule(brain_dir, wiki):
    b = added(brain_dir, wiki)
    b.source("proj-wiki")["place"] = {"Troubleshooting/": "software/troubleshooting"}
    b.save_config()
    (wiki / "Troubleshooting").mkdir()
    (wiki / "Troubleshooting" / "VASP.md").write_text("VASP errors.\n")
    commit_all(wiki)
    r = sources.update(project.load(brain_dir), "proj-wiki")
    assert r.added == ["software/troubleshooting/VASP.md"]
    assert r.placed == ["software/troubleshooting/VASP.md (rule)"]


def test_new_page_in_usual_place_while_the_source_folder_is_used(brain_dir, wiki):
    added(brain_dir, wiki)
    (wiki / "Topics").mkdir()
    (wiki / "Topics" / "New.md").write_text("New.\n")
    commit_all(wiki)
    r = sources.update(project.load(brain_dir), "proj-wiki")
    assert r.added == ["team-wiki/Topics/New.md"] and r.placed == [] and r.inbox == []


def test_new_page_goes_to_inbox_once_the_source_folder_is_gone(brain_dir, wiki):
    b = added(brain_dir, wiki)
    v = brain_dir / "vault"
    (v / "methods").mkdir()
    for name in ["Guides", "Notes", "Workflows", "index.md", "Software.md", "Scratch.md"]:
        moves.move(project.load(brain_dir), f"team-wiki/{name}", "methods")
    assert (v / "team-wiki" / "uploads").exists()   # files left behind don't count as "in use"
    (wiki / "Topics").mkdir()
    (wiki / "Topics" / "New.md").write_text("New.\n")
    commit_all(wiki)
    r = sources.update(project.load(brain_dir), "proj-wiki")
    assert r.inbox == ["inbox/team-wiki/Topics/New.md"] and r.added == r.inbox
    assert "new pages in inbox/" in "\n".join(r.lines())
    # placed later with brain move, it keeps receiving updates
    moves.move(project.load(brain_dir), "inbox/team-wiki/Topics/New.md", "methods/")
    (wiki / "Topics" / "New.md").write_text("New, changed.\n")
    commit_all(wiki)
    r = sources.update(project.load(brain_dir), "proj-wiki")
    assert r.refreshed == ["methods/New.md"]


def test_dry_run_saves_nothing(brain_dir, wiki):
    added(brain_dir, wiki)
    v = brain_dir / "vault"
    (v / "software").mkdir()
    (v / "team-wiki" / "Software.md").replace(v / "software" / "Software.md")
    before = (brain_dir / "brain.lock").read_text()
    (wiki / "Software.md").write_text("Changed.\n")
    commit_all(wiki)
    r = sources.update(project.load(brain_dir), "proj-wiki", dry_run=True)
    assert r.refreshed == ["software/Software.md"]
    assert (brain_dir / "brain.lock").read_text() == before
