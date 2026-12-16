"""Head nodes: brain build --configure, the guide, node page lists, related pages, tasks."""

import pytest

from brain import moves, pages, project, relevance, site, sources, structure
from brain.project import BrainError
from test_brain import added, brain_dir, commit_all, wiki  # noqa: F401  (fixtures)

NODES = ["materials: Materials we study, FePt alloys and ferroelectric oxides",
         "software: Codes we use, installation of Python environments and tools",
         "workflows: Calculation workflows, data analysis and getting started guides"]


def configured(brain_dir, wiki, nodes=NODES):
    added(brain_dir, wiki)
    structure.configure(project.load(brain_dir), nodes)
    return project.load(brain_dir)


def test_parse_node_forms():
    assert structure.parse_node("materials: what we study") == \
        {"name": "materials", "title": "Materials", "description": "what we study"}
    assert structure.parse_node("Software, codes")["name"] == "software"
    assert structure.parse_node({"name": "hpc", "title": "HPC", "description": "d"})["title"] == "HPC"
    with pytest.raises(BrainError):
        structure.parse_node(": nothing")


def test_configure_creates_the_layout(brain_dir, wiki):
    b = configured(brain_dir, wiki)
    assert [n["name"] for n in structure.head_nodes(b)] == ["materials", "software", "workflows"]
    assert list(b.config)[:3] == ["title", "base_url", "head_nodes"]
    v = brain_dir / "vault"
    assert "title: Materials" in (v / "nodes" / "materials" / "index.md").read_text()
    assert (v / "contents" / "index.md").is_file() and (v / "sources" / ".gitkeep").is_file()
    assert "head node" in (brain_dir / "AGENTS.md").read_text()
    assert (brain_dir / "CLAUDE.md").read_text() == "@AGENTS.md\n"
    assert "AGENTS.md" in (brain_dir / ".github" / "copilot-instructions.md").read_text()
    assert "knowledge/tasks.md" in (brain_dir / ".gitignore").read_text()


def test_configure_again_adds_and_updates_without_overwriting(brain_dir, wiki):
    configured(brain_dir, wiki)
    (brain_dir / "AGENTS.md").write_text("ours\n")
    out = structure.configure(project.load(brain_dir), ["materials: new description", "theory: generic theory"])
    b = project.load(brain_dir)
    nodes = {n["name"]: n for n in structure.head_nodes(b)}
    assert nodes["materials"]["description"] == "new description" and "theory" in nodes
    assert any("Theory" in line for line in out)
    assert (brain_dir / "AGENTS.md").read_text() == "ours\n"


def test_refresh_writes_guide_lists_related_and_tasks(brain_dir, wiki):
    b = configured(brain_dir, wiki)
    v = brain_dir / "vault"
    moves.move(b, "team-wiki/Workflows", "nodes/workflows/")
    (v / "nodes" / "materials" / "FePt.md").write_text("---\ntitle: FePt\n---\nFePt alloys: magnetic anisotropy of FePt.\n")
    (v / "nodes" / "materials" / "FePt-MAE.md").write_text("---\ntitle: FePt MAE\n---\nMagnetic anisotropy of FePt alloys, convergence.\n")
    (v / "sources" / "paper.pdf").write_bytes(b"%PDF")
    out = structure.refresh(project.load(brain_dir))
    assert out[0].startswith("head nodes: 3")
    guide = (v / "contents" / "index.md").read_text()
    assert "<!-- brain:directory start -->" in guide and "[Materials](nodes/materials/index.md)" in guide
    assert "Not yet placed" in guide
    mats = (v / "nodes" / "materials" / "index.md").read_text()
    assert "[FePt MAE](nodes/materials/FePt-MAE.md)" in mats
    fept = (v / "nodes" / "materials" / "FePt.md").read_text()
    assert "## Related" in fept and "nodes/materials/FePt-MAE.md" in fept
    tasks = (brain_dir / "knowledge" / "tasks.md").read_text()
    assert "`team-wiki/Software.md`" in tasks and "Best fit:" in tasks
    assert "`sources/paper.pdf`" in tasks
    assert "**Software**" in tasks            # a head node with no pages yet
    assert "`nodes/" not in tasks.split("## Files to harvest")[0]   # placed pages aren't tasks
    # a second run changes nothing
    before = {p: p.read_bytes() for p in v.rglob("*.md")}
    structure.refresh(project.load(brain_dir))
    assert before == {p: p.read_bytes() for p in v.rglob("*.md")}


def test_harvested_file_leaves_the_task_list(brain_dir, wiki):
    configured(brain_dir, wiki)
    v = brain_dir / "vault"
    (v / "sources" / "paper.pdf").write_bytes(b"%PDF")
    (v / "nodes" / "materials" / "paper.md").write_text(
        "---\ntitle: Paper\nharvested_from: sources/paper.pdf\n---\n[PDF](sources/paper.pdf)\n")
    structure.refresh(project.load(brain_dir))
    tasks = (brain_dir / "knowledge" / "tasks.md").read_text()
    assert "sources/paper.pdf" not in tasks.split("## Files to harvest")[1].split("##")[0]


def test_text_above_generated_sections_is_kept(brain_dir, wiki):
    configured(brain_dir, wiki)
    guide = brain_dir / "vault" / "contents" / "index.md"
    guide.write_text(guide.read_text() + "\nOur own words.\n")
    structure.refresh(project.load(brain_dir))
    structure.refresh(project.load(brain_dir))
    text = guide.read_text()
    assert "Our own words." in text and text.count("<!-- brain:directory start -->") == 1


def test_generated_sections_do_not_count_as_edits(brain_dir, wiki):
    b = configured(brain_dir, wiki)
    moves.move(b, "team-wiki/Guides", "nodes/workflows/")
    (brain_dir / "vault" / "nodes" / "workflows" / "Notes.md").write_text("Back to the guide: guide notes.\n")
    structure.refresh(project.load(brain_dir))
    page = brain_dir / "vault" / "nodes" / "workflows" / "Guides" / "Installing.md"
    assert "<!-- brain:related start -->" in page.read_text()
    (wiki / "Guides" / "Installing.md").write_text("Changed in the wiki. Getting started guides.\n")
    commit_all(wiki)
    r = sources.update(project.load(brain_dir), "proj-wiki")
    assert r.refreshed == ["nodes/workflows/Guides/Installing.md"] and r.kept_edited == []
    # Seabrain-style knowledge-connections sections are generated too
    data = b"text\n\n<!-- knowledge-connections:start -->\n## K\n<!-- knowledge-connections:end -->\n"
    assert pages.strip_generated(data) == b"text\n"


def test_add_goes_to_inbox_in_a_head_node_brain(brain_dir, wiki, tmp_path):
    configured(brain_dir, wiki)
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "A.md").write_text("A.\n")
    msg = sources.add(project.load(brain_dir), str(notes))
    assert "into vault/inbox/notes/" in msg and "inbox" in msg
    assert (brain_dir / "vault" / "inbox" / "notes" / "A.md").is_file()


def test_site_has_one_brain_tab_for_all_head_nodes(brain_dir, wiki):
    b = configured(brain_dir, wiki)
    tabs = site.tabs_for(b)
    assert [t["label"] for t in tabs] == ["Brain", "Contents", "Database"]
    assert "nodes/" in tabs[0]["match"]
    # the tabs take their pages' titles
    guide = brain_dir / "vault" / "contents" / "index.md"
    guide.write_text(guide.read_text().replace("title: Contents", "title: Knowledge base"))
    assert site.tabs_for(project.load(brain_dir))[1]["label"] == "Knowledge base"


def test_home_graph_groups_by_head_node(brain_dir, wiki):
    import json
    b = configured(brain_dir, wiki)
    dest = site.prepare(b, site.template())
    cfg = json.loads((dest / "kb-explorer.json").read_text())
    assert cfg["labels"] == {"nodes/materials": "Materials", "nodes/software": "Software",
                             "nodes/workflows": "Workflows"}
    assert cfg["rank"]["nodes/software"] == 1


def test_relevance_scores_shared_words():
    idx = relevance.build({"a.md": "magnetic anisotropy energy of FePt",
                           "b.md": "FePt magnetic anisotropy convergence",
                           "c.md": "installing python and compilers"})
    assert idx.related("a.md")[0][0] == "b.md"
    assert all(o != "c.md" for o, _ in idx.related("a.md"))


def test_nodes_folder_is_shown_as_brain(brain_dir, wiki):
    configured(brain_dir, wiki)
    page = brain_dir / "vault" / "nodes" / "index.md"
    assert "title: Brain" in page.read_text()
    structure.refresh(project.load(brain_dir))
    text = page.read_text()
    assert "[Materials](nodes/materials/index.md)" in text
    guide = (brain_dir / "vault" / "contents" / "index.md").read_text()
    assert "head node" not in guide.lower()


def test_folder_names_can_be_changed_and_links_follow(brain_dir, wiki):
    configured(brain_dir, wiki)
    v = brain_dir / "vault"
    (v / "nodes" / "materials" / "Note.md").write_text("See [contents](contents/index.md).\n")
    b = project.load(brain_dir)
    structure.set_paths(b, contents="toc", database="results")
    b.save_config()
    out = structure.configure(project.load(brain_dir), [])
    assert any("renamed vault/toc/" in line for line in out)
    assert (v / "toc" / "index.md").is_file() and not (v / "contents").exists()
    assert (v / "results" / "index.md").is_file() and not (v / "database").exists()
    assert "](toc/index.md)" in (v / "nodes" / "materials" / "Note.md").read_text()
    labels = [t["slug"] for t in site.tabs_for(project.load(brain_dir))]
    assert labels == ["index", "toc/index", "results/index"]
    # applied once: running again changes nothing
    assert not any("renamed" in line for line in structure.configure(project.load(brain_dir), []))


def test_brain_without_paths_keeps_old_folder_names(brain_dir):
    b = project.load(brain_dir)
    b.config.pop("paths")
    assert structure.contents_dir(b) == "guide" and structure.database_dir(b) == "datasets"


def test_attachments_move_beside_the_pages_that_use_them(brain_dir, wiki):
    b = configured(brain_dir, wiki)
    v = brain_dir / "vault"
    moves.move(b, "team-wiki/Guides", "nodes/workflows/")
    (v / "team-wiki" / "uploads" / "unused.png").write_bytes(b"x")
    out = structure.refresh(project.load(brain_dir))
    assert any("moved beside the pages" in line for line in out)
    assert (v / "nodes" / "workflows" / "Guides" / "files" / "plot.png").read_bytes() == b"\x89PNG"
    assert not (v / "team-wiki" / "uploads" / "abc").exists()
    guide = (v / "nodes" / "workflows" / "Guides" / "Getting-started.md").read_text()
    assert "](nodes/workflows/Guides/files/plot.png)" in guide
    tasks = (brain_dir / "knowledge" / "tasks.md").read_text()
    assert "`team-wiki/uploads/unused.png`" in tasks.split("## Files no page uses")[1]
