"""Renames and deletions in a source, brain prune, mirror sources, placement by brain.yml."""

import json

from brain import moves, project, sources, structure, upstream
from brain.init import init
from test_brain import added, brain_dir, commit_all, git, wiki  # noqa: F401  (fixtures)


def files(brain_dir):
    return json.loads((brain_dir / "brain.lock").read_text())["sources"]["proj-wiki"]["files"]


def test_rename_in_the_source_is_followed(brain_dir, wiki):
    added(brain_dir, wiki)
    git(wiki, "mv", "Software.md", "Programs.md")
    commit_all(wiki, "rename")
    r = sources.update(project.load(brain_dir), "proj-wiki")
    assert r.renamed and "Software.md -> Programs.md" in r.renamed[0]
    assert r.added == [] and r.gone_upstream == []
    v = brain_dir / "vault" / "team-wiki"
    assert not (v / "Software.md").exists()          # still in its imported place: renamed too
    page = (v / "Programs.md").read_text()
    assert "source_path: Programs.md" in page and "Python setup." in page
    assert files(brain_dir)["team-wiki/Programs.md"]["from"] == "Programs.md"


def test_rename_follows_a_page_moved_in_the_brain(brain_dir, wiki):
    b = added(brain_dir, wiki)
    moves.move(b, "team-wiki/Software.md", "tools/")
    git(wiki, "mv", "Software.md", "Programs.md")
    commit_all(wiki, "rename")
    r = sources.update(project.load(brain_dir), "proj-wiki")
    assert r.renamed and not (brain_dir / "vault" / "team-wiki" / "Programs.md").exists()
    assert "source_path: Programs.md" in (brain_dir / "vault" / "tools" / "Software.md").read_text()


def test_deleted_pages_are_marked_and_pruned(brain_dir, wiki):
    added(brain_dir, wiki)
    (wiki / "Scratch.md").unlink()          # nothing links to it
    (wiki / "Software.md").unlink()         # Home links to it
    commit_all(wiki, "delete")
    r = sources.update(project.load(brain_dir), "proj-wiki")
    assert r.gone_upstream == ["team-wiki/Scratch.md", "team-wiki/Software.md"]
    assert files(brain_dir)["team-wiki/Scratch.md"]["gone"] is True
    listed = "\n".join(upstream.describe_gone(project.load(brain_dir)))
    assert "`team-wiki/Scratch.md`" in listed and "brain prune" in listed
    assert "linked from 1 pages" in listed
    dry = upstream.prune(project.load(brain_dir), dry_run=True)
    assert dry[0].startswith("would remove 1") and (brain_dir / "vault" / "team-wiki" / "Scratch.md").exists()
    out = upstream.prune(project.load(brain_dir))
    assert "  team-wiki/Scratch.md" in out and any("kept team-wiki/Software.md" in line for line in out)
    assert not (brain_dir / "vault" / "team-wiki" / "Scratch.md").exists()
    assert "team-wiki/Scratch.md" not in files(brain_dir)


def test_a_page_back_in_the_source_is_no_longer_gone(brain_dir, wiki):
    added(brain_dir, wiki)
    (wiki / "Scratch.md").unlink()
    commit_all(wiki, "delete")
    sources.update(project.load(brain_dir), "proj-wiki")
    (wiki / "Scratch.md").write_text("Scratch notes.\n")
    commit_all(wiki, "restore")
    sources.update(project.load(brain_dir), "proj-wiki")
    assert "gone" not in files(brain_dir)["team-wiki/Scratch.md"]


def test_mirror_source_follows_edits_and_deletions(brain_dir, wiki):
    b = added(brain_dir, wiki)
    b.source("proj-wiki")["mirror"] = True
    b.save_config()
    v = brain_dir / "vault" / "team-wiki"
    (v / "Software.md").write_text("Edited here.\n")
    (wiki / "Software.md").write_text("Changed in the wiki.\n")
    (wiki / "Scratch.md").unlink()
    commit_all(wiki)
    r = sources.update(project.load(brain_dir), "proj-wiki")
    assert "Changed in the wiki." in (v / "Software.md").read_text()
    assert r.removed == ["team-wiki/Scratch.md"] and not (v / "Scratch.md").exists()
    assert "team-wiki/Scratch.md" not in files(brain_dir)


def test_brain_yml_places_imported_pages_in_head_nodes(brain_dir, wiki):
    added(brain_dir, wiki)
    structure.configure(project.load(brain_dir), ["workflows: how we work", "software: codes"])
    b = project.load(brain_dir)
    b.source("proj-wiki")["node"] = "workflows"
    b.source("proj-wiki")["place"] = {"Software": "nodes/software"}
    b.save_config()
    out = structure.refresh(project.load(brain_dir))
    assert any("placed in head nodes by brain.yml" in line for line in out)
    v = brain_dir / "vault"
    assert (v / "nodes" / "software" / "Software.md").is_file()                       # rule
    assert (v / "nodes" / "workflows" / "team-wiki" / "Guides" / "Installing.md").is_file()  # node
    assert not (v / "team-wiki" / "Guides").exists()
    # new pages in the source follow the same settings
    (wiki / "Notes" / "Retro.md").write_text("Retro.\n")
    commit_all(wiki)
    r = sources.update(project.load(brain_dir), "proj-wiki")
    assert r.added == ["nodes/workflows/team-wiki/Notes/Retro.md"]


def test_add_with_node_goes_straight_into_it(brain_dir, wiki, tmp_path):
    added(brain_dir, wiki)
    structure.configure(project.load(brain_dir), ["software: codes"])
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "A.md").write_text("A.\n")
    msg = sources.add(project.load(brain_dir), str(notes), node="software", mirror=True)
    assert "into vault/nodes/software/notes/" in msg
    src = project.load(brain_dir).source("notes")
    assert src["node"] == "software" and src["mirror"] is True


def test_init_writes_agents_md(tmp_path):
    init(tmp_path / "b")
    assert (tmp_path / "b" / "AGENTS.md").is_file()
    assert (tmp_path / "b" / "CLAUDE.md").read_text() == "@AGENTS.md\n"
