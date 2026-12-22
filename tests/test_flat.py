"""A flat brain: every page in vault/brain/, nodes by front matter, private notes."""

import json

import pytest

from brain import flat, moves, pages, project, site, sources, structure
from brain.pages import split_front_matter
from brain.project import BrainError
from conftest import git
from test_brain import added, brain_dir, commit_all, make_wiki, wiki  # noqa: F401  (fixtures)
from test_structure import NODES


def front(path):
    return split_front_matter(path.read_text(encoding="utf-8"))[0]


def folder_brain(brain_dir, wiki):
    """A brain organised by folders: the wiki's Guides under workflows, Software under software."""
    added(brain_dir, wiki)
    structure.configure(project.load(brain_dir), NODES)
    b = project.load(brain_dir)
    moves.move(b, "team-wiki/Guides", "nodes/workflows")
    moves.move(project.load(brain_dir), "team-wiki/Software.md", "nodes/software")
    return project.load(brain_dir)


def flattened(brain_dir, wiki):
    folder_brain(brain_dir, wiki)
    flat.flatten(project.load(brain_dir))
    structure.refresh(project.load(brain_dir))
    return project.load(brain_dir)


# ------------------------------------------------------------------ front matter


def test_brain_keys_do_not_count_as_edits():
    text = "---\ntitle: A\nsource: w\n---\n\nBody.\n"
    data = text.encode()
    recorded = pages.content_sha(data)
    tagged = pages.set_front(text, nodes=["fept", "theory"], suggested_nodes=["software"])
    assert "nodes: [fept, theory]" in tagged and "title: A" in tagged
    assert pages.unedited(tagged.encode(), recorded)
    assert not pages.unedited(tagged.replace("Body", "Edited").encode(), recorded)
    assert pages.strip_keys(tagged) == text


def test_carry_keys_keeps_nodes_on_refresh():
    old = b"---\ntitle: A\nnodes:\n- fept\n---\n\nOld.\n"
    new = b"---\ntitle: A\n---\n\nNew.\n"
    out = pages.carry_keys(old, new).decode()
    assert split_front_matter(out)[0]["nodes"] == ["fept"] and "New." in out


def test_names_are_unique_without_case():
    names = flat.Names(["brain/Defects.md", "brain/theory.md"])
    # taken: the title; title taken too: "<node> - <title>"
    assert names.page("nodes/materials/Ferroelectrics/Theory.md", title="Ferroelectricity and recording",
                      node="Ferroelectrics") == "brain/Ferroelectricity-and-recording.md"
    assert names.page("nodes/workflows/DFT/Defects.md", title="Defects", node="DFT") == "brain/DFT - Defects.md"
    assert names.page("nodes/materials/FePt/defects.md") == "brain/FePt - defects.md"
    assert names.page("nodes/materials/FePt/index.md") == "brain/FePt.md"
    assert names.page("x/Odd.md", title="Odd") == "brain/Odd.md"
    assert names.page("y/Odd.md", title="A: odd / page?") == "brain/A-odd-page.md"
    assert names.file("nodes/materials/FePt/files/image.png") == "raw/image.png"
    assert names.file("nodes/workflows/DFT/files/image.png") == "raw/DFT-image.png"


# ------------------------------------------------------------------ flatten


def test_flatten_turns_folders_into_nodes_and_links_follow(brain_dir, wiki):
    b = flattened(brain_dir, wiki)
    v = brain_dir / "vault"
    assert b.config["layout"] == "flat"
    assert not (v / "nodes").exists() and not (v / "team-wiki").exists()
    assert front(v / "brain" / "workflows.md")["node"] is True
    guides = front(v / "brain" / "Guides.md")
    assert guides["node"] is True and guides["part_of"] == ["workflows"]
    assert front(v / "brain" / "Getting-started.md")["nodes"] == ["Guides"]
    # brain/software.md (the head node) has its name and title, without case: "<node> - <title>"
    assert front(v / "brain" / "software - Software.md")["nodes"] == ["software"]
    # pages left in the source's folder are loose: in no node
    assert "nodes" not in front(v / "brain" / "Scratch.md")
    text = (v / "brain" / "Getting-started.md").read_text()
    assert "brain/Installing.md#requirements" in text
    assert "raw/plot.png" in text and (v / "raw" / "plot.png").is_file()
    files = b.lock["sources"]["proj-wiki"]["files"]
    assert "brain/Getting-started.md" in files and "raw/plot.png" in files
    assert b.lock["redirects"]["nodes/workflows/Guides/Getting-started.md"] == "brain/Getting-started.md"
    assert "vault/private/" in (brain_dir / ".gitignore").read_text()
    assert "vault/brain/" in (brain_dir / "AGENTS.md").read_text()


def test_flatten_a_brain_made_before_head_nodes(brain_dir, wiki):
    """A brain with only source folders: head nodes and rules written in brain.yml."""
    added(brain_dir, wiki)
    b = project.load(brain_dir)
    b.config["head_nodes"] = [{"name": "workflows", "description": "how we work"},
                              {"name": "software", "description": "codes we use"}]
    source = b.config["sources"][0]
    source["node"] = "workflows"
    source["place"] = {"Guides/": "workflows/guides", "Software": "software"}
    b.save_config()
    flat.flatten(project.load(brain_dir))
    structure.refresh(project.load(brain_dir))
    v = brain_dir / "vault"
    assert front(v / "brain" / "guides.md") == {"title": "guides", "node": True, "part_of": ["workflows"]}
    assert front(v / "brain" / "Getting-started.md")["nodes"] == ["guides"]
    assert front(v / "brain" / "team-wiki - Software.md")["nodes"] == ["software"]
    assert front(v / "brain" / "Scratch.md")["nodes"] == ["workflows"]       # the source's node
    assert front(v / "brain" / "workflows.md")["node"] is True
    assert project.load(brain_dir).source(source["id"])["place"]["Guides/"] == "workflows/guides"


def test_raw_holds_attachments_and_files_to_harvest(brain_dir, wiki):
    folder_brain(brain_dir, wiki)
    v = brain_dir / "vault"
    (v / "sources").mkdir(exist_ok=True)                 # a brain from before vault/raw/
    (v / "sources" / "review.pdf").write_bytes(b"%PDF-1.4 review")
    (v / "sources" / "old.pdf").write_bytes(b"%PDF-1.4 old")
    (v / "nodes" / "workflows" / "Old-note.md").write_text(
        "---\ntitle: Old note\nharvested_from: sources/old.pdf\n---\n\nSummary of [old](sources/old.pdf).\n")
    flat.flatten(project.load(brain_dir))
    structure.refresh(project.load(brain_dir))
    assert not (v / "sources").exists() and not (v / "files").exists()
    assert (v / "raw" / "review.pdf").is_file() and (v / "raw" / "plot.png").is_file()
    assert front(v / "brain" / "Old-note.md")["harvested_from"] == "raw/old.pdf"
    (v / "raw" / "stray.png").write_bytes(b"png")
    structure.refresh(project.load(brain_dir))
    tasks = (brain_dir / "knowledge" / "tasks.md").read_text()
    harvest = tasks.split("## Files to harvest")[1].split("##")[0]
    unused = tasks.split("## Files no page uses")[1]
    assert "`raw/review.pdf`" in harvest and "old.pdf" not in harvest and "stray" not in harvest
    assert "`raw/stray.png`" in unused and "plot.png" not in unused
    # a document dropped into vault/private/: harvested into a private note
    (v / "private").mkdir(exist_ok=True)
    (v / "private" / "draft-results.xlsx").write_bytes(b"xlsx")
    structure.refresh(project.load(brain_dir))
    tasks = (brain_dir / "knowledge" / "tasks.md").read_text()
    assert "`private/draft-results.xlsx` -> `private/draft-results.md` **(private" in tasks.split("## Files to harvest")[1].split("##")[0]
    assert "draft-results" not in project.git(brain_dir, "status", "--porcelain", "-uall").stdout
    (v / "private" / "Draft-results.md").write_text(
        "---\ntitle: Draft results\nprivate: true\nharvested_from: private/draft-results.xlsx\n---\n\nSummary.\n")
    structure.refresh(project.load(brain_dir))
    assert "draft-results.xlsx" not in (brain_dir / "knowledge" / "tasks.md").read_text()


def test_flatten_dry_run_changes_nothing(brain_dir, wiki):
    folder_brain(brain_dir, wiki)
    out = flat.flatten(project.load(brain_dir), dry_run=True)
    assert "dry run" in out[-1]
    assert (brain_dir / "vault" / "nodes" / "workflows" / "Guides").is_dir()
    assert project.load(brain_dir).config.get("layout") is None


def test_flatten_needs_head_nodes_and_runs_once(brain_dir, wiki):
    added(brain_dir, wiki)
    with pytest.raises(BrainError, match="head nodes"):
        flat.flatten(project.load(brain_dir))
    structure.configure(project.load(brain_dir), NODES)
    flat.flatten(project.load(brain_dir))
    with pytest.raises(BrainError, match="already flat"):
        flat.flatten(project.load(brain_dir))


def test_pages_renamed_by_hand_are_followed(brain_dir, wiki):
    flattened(brain_dir, wiki)
    v = brain_dir / "vault"
    (v / "brain" / "Installing.md").rename(v / "brain" / "Installation.md")
    out = "\n".join(structure.refresh(project.load(brain_dir)))
    assert "renamed by hand: Installing -> Installation" in out
    assert "brain/Installation.md#requirements" in (v / "brain" / "Getting-started.md").read_text()
    b = project.load(brain_dir)
    assert b.lock["redirects"]["brain/Installing.md"] == "brain/Installation.md"
    assert "brain/Installation.md" in b.lock["sources"]["proj-wiki"]["files"]
    # a node: its pages follow, and it is not taken for a deleted node
    (v / "brain" / "Guides.md").rename(v / "brain" / "Tutorials.md")
    out = "\n".join(structure.refresh(project.load(brain_dir)))
    assert "deleted" not in out
    assert front(v / "brain" / "Getting-started.md")["nodes"] == ["Tutorials"]
    assert "[Guides](brain/Tutorials.md)" in (v / "brain" / "workflows.md").read_text()
    # a head node: brain.yml follows, and its page is not written again under the old name
    (v / "brain" / "workflows.md").rename(v / "brain" / "methods.md")
    structure.refresh(project.load(brain_dir))
    b = project.load(brain_dir)
    assert [n["name"] for n in structure.head_nodes(b)] == ["materials", "software", "methods"]
    assert front(v / "brain" / "Tutorials.md")["part_of"] == ["methods"]
    assert not (v / "brain" / "workflows.md").exists()


def test_move_puts_pages_in_a_node(brain_dir, wiki, capsys):
    from brain.cli import main
    flattened(brain_dir, wiki)
    v = brain_dir / "vault"
    root = ["--root", str(brain_dir)]
    assert main(root + ["move", "Scratch", "Data-analysis-*", "--to", "software"]) == 0
    assert front(v / "brain" / "Scratch.md")["nodes"] == ["software"]
    assert front(v / "brain" / "Data-analysis-(DA).md")["nodes"] == ["software"]
    main(root + ["move", "Scratch", "--add-node", "materials"])
    assert front(v / "brain" / "Scratch.md")["nodes"] == ["software", "materials"]
    main(root + ["move", "Scratch", "--none"])
    assert "nodes" not in front(v / "brain" / "Scratch.md")
    # a node's page: the nodes it sits under, never under itself
    main(root + ["move", "Guides", "--to", "software", "--to", "workflows"])
    assert front(v / "brain" / "Guides.md")["part_of"] == ["software", "workflows"]
    assert "[Guides](brain/Guides.md)" in (v / "brain" / "software.md").read_text()
    capsys.readouterr()
    assert main(root + ["move", "workflows", "--to", "Guides"]) == 1
    assert "head node" in capsys.readouterr().err
    assert main(root + ["move", "Scratch", "--to", "nowhere"]) == 1


def test_changing_node_and_place_in_brain_yml_moves_pages(brain_dir, wiki):
    from brain.cli import main
    flattened(brain_dir, wiki)
    v = brain_dir / "vault"
    b = project.load(brain_dir)
    source = b.config["sources"][0]
    source["place"] = {"Notes/": "workflows/howtos", "Guides/": "software"}
    source["node"] = "software"
    b.save_config()
    structure.refresh(project.load(brain_dir))
    assert front(v / "brain" / "Meeting-notes.md")["nodes"] == ["howtos"]   # was in no node
    assert front(v / "brain" / "howtos.md")["part_of"] == ["workflows"]
    assert front(v / "brain" / "Scratch.md")["nodes"] == ["software"]
    # filed by hand in a folder before flattening: keeps its node
    assert front(v / "brain" / "Getting-started.md")["nodes"] == ["Guides"]
    # change the rules again: the pages they placed follow
    b = project.load(brain_dir)
    b.config["sources"][0]["place"] = {"Notes/": "materials/minutes"}
    b.save_config()
    structure.refresh(project.load(brain_dir))
    assert front(v / "brain" / "Meeting-notes.md")["nodes"] == ["minutes"]
    # a page someone placed keeps its node when the rules change
    main(["--root", str(brain_dir), "move", "Scratch", "--to", "materials"])
    b = project.load(brain_dir)
    b.config["sources"][0]["node"] = "workflows"
    b.save_config()
    structure.refresh(project.load(brain_dir))
    assert front(v / "brain" / "Scratch.md")["nodes"] == ["materials"]
    assert front(v / "brain" / "team-wiki - Workflows.md")["nodes"] == ["workflows"]


def test_deleting_a_node_takes_it_out_of_its_pages(brain_dir, wiki):
    flattened(brain_dir, wiki)
    v = brain_dir / "vault"
    (v / "brain" / "Guides.md").unlink()
    out = "\n".join(structure.refresh(project.load(brain_dir)))
    assert "node Guides deleted" in out
    assert "nodes" not in front(v / "brain" / "Getting-started.md")
    assert "Guides" not in (brain_dir / "knowledge" / "tasks.md").read_text().split("## Unknown nodes")[1]


def test_update_asks_before_pruning_and_keeps_by_default(brain_dir, wiki, monkeypatch, capsys):
    import sys
    from brain.cli import main
    flattened(brain_dir, wiki)
    commit_all(brain_dir)
    git(wiki, "rm", "-q", "Scratch.md")
    commit_all(wiki, "delete a page")
    scratch = brain_dir / "vault" / "brain" / "Scratch.md"
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt="": "")      # Enter: the default, No
    main(["--root", str(brain_dir), "update"])
    out = capsys.readouterr().out
    assert "Remove these 1 pages now? [y/N]" not in out              # input() prints the prompt
    assert "brain/Scratch.md" in out and "Kept." in out and scratch.is_file()
    # asked again only for pages deleted since: yes now removes it with `brain prune`
    from brain import upstream
    upstream.prune(project.load(brain_dir), only={"brain/Scratch.md"})
    assert not scratch.exists()


def test_pages_deleted_in_the_source_are_listed_and_pruned(brain_dir, wiki):
    from brain import upstream
    flattened(brain_dir, wiki)
    commit_all(brain_dir)
    git(wiki, "rm", "-q", "Scratch.md")
    commit_all(wiki, "delete a page")
    report = sources.update(project.load(brain_dir), "proj-wiki")
    assert report.gone_upstream == ["brain/Scratch.md"]
    structure.refresh(project.load(brain_dir))
    assert "`brain/Scratch.md` (from proj-wiki: `Scratch.md`)" in (brain_dir / "knowledge" / "tasks.md").read_text()
    upstream.prune(project.load(brain_dir))
    assert not (brain_dir / "vault" / "brain" / "Scratch.md").exists()


# ------------------------------------------------------------------ updates from sources


def test_update_refreshes_flat_pages_and_keeps_their_nodes(brain_dir, wiki):
    flattened(brain_dir, wiki)
    commit_all(brain_dir)
    (wiki / "Guides" / "Getting-started.md").write_text("Updated guide. See [Installing](Guides/Installing).\n")
    (wiki / "Guides" / "Upgrading.md").write_text("How to upgrade.\n")
    commit_all(wiki, "wiki change")
    report = sources.update(project.load(brain_dir), "proj-wiki")
    v = brain_dir / "vault"
    assert "brain/Getting-started.md" in report.refreshed
    page = (v / "brain" / "Getting-started.md").read_text()
    assert "Updated guide" in page and "brain/Installing.md" in page
    assert front(v / "brain" / "Getting-started.md")["nodes"] == ["Guides"]
    # a new page beside the Guides goes into their node
    assert "brain/Upgrading.md" in report.added
    assert front(v / "brain" / "Upgrading.md")["nodes"] == ["Guides"]


def test_add_into_a_flat_brain(brain_dir, wiki, tmp_path):
    flattened(brain_dir, wiki)
    other = tmp_path / "notes"
    other.mkdir()
    (other / "Cluster.md").write_text("Cluster notes.\n")
    out = sources.add(project.load(brain_dir), str(other), node="software")
    assert "vault/brain/" in out
    assert front(brain_dir / "vault" / "brain" / "Cluster.md")["nodes"] == ["software"]
    with pytest.raises(BrainError, match="no node"):
        sources.add(project.load(brain_dir), str(other), sid="again", node="nowhere")


# ------------------------------------------------------------------ brain update


def test_refresh_lists_pages_in_their_nodes(brain_dir, wiki):
    flattened(brain_dir, wiki)
    v = brain_dir / "vault"
    workflows = (v / "brain" / "workflows.md").read_text()
    assert "[Guides](brain/Guides.md)" in workflows
    guides = (v / "brain" / "Guides.md").read_text()
    assert "[Getting started](brain/Getting-started.md)" in guides
    assert "[Software](<brain/software - Software.md>)" in (v / "brain" / "software.md").read_text()
    contents = (v / "contents" / "index.md").read_text()
    assert "[Workflows](brain/workflows.md)" in contents
    assert "[Workflows](brain/workflows.md)" in (v / "brain" / "index.md").read_text()
    assert "Pages to place" not in (brain_dir / "knowledge" / "tasks.md").read_text()


def test_loose_pages_get_suggestions_and_rejections_are_remembered(brain_dir, wiki):
    flattened(brain_dir, wiki)
    page = brain_dir / "vault" / "brain" / "Python-tools.md"
    page.write_text("---\ntitle: Python tools\n---\n\nInstallation of Python environments and tools we use: "
                    "codes, installation, environments.\n", encoding="utf-8")
    structure.refresh(project.load(brain_dir))
    assert front(page)["suggested_nodes"] == ["software"]
    assert "Python tools" in (brain_dir / "vault" / "brain" / "software.md").read_text()
    # someone removes the suggestion: it is not made again
    page.write_text(pages.set_front(page.read_text(), suggested_nodes=None), encoding="utf-8")
    structure.refresh(project.load(brain_dir))
    assert "suggested_nodes" not in front(page)
    assert project.load(brain_dir).lock["rejected"]["brain/Python-tools.md"] == ["software"]


def test_connected_pages_are_proposed_as_a_node(brain_dir, wiki):
    flattened(brain_dir, wiki)
    names = ["Alpha", "Beta", "Gamma", "Delta"]
    for n in names:
        links = " ".join(f"[{m}](brain/{m}.md)" for m in names if m != n)
        (brain_dir / "vault" / "brain" / f"{n}.md").write_text(f"---\ntitle: {n}\n---\n\nMagnon notes. {links}\n")
    structure.refresh(project.load(brain_dir))
    tasks = (brain_dir / "knowledge" / "tasks.md").read_text()
    assert "## Possible nodes" in tasks
    assert all(f"brain/{n}.md" in tasks.split("## Possible nodes")[1].split("##")[0] for n in names)


def test_unknown_nodes_are_listed(brain_dir, wiki):
    flattened(brain_dir, wiki)
    (brain_dir / "vault" / "brain" / "Odd.md").write_text("---\ntitle: Odd\nnodes: [nowhere]\n---\n\nOdd.\n")
    structure.refresh(project.load(brain_dir))
    assert "`nowhere`, used by `brain/Odd.md`" in (brain_dir / "knowledge" / "tasks.md").read_text()


# ------------------------------------------------------------------ private notes


def test_private_notes_stay_local_and_can_be_shared(brain_dir, wiki):
    flattened(brain_dir, wiki)
    commit_all(brain_dir)
    note = brain_dir / "vault" / "brain" / "Getting-started-idea.md"
    note.write_text("---\ntitle: My idea\nprivate: true\n---\n\nGetting started guide idea: installing "
                    "first, then analysis. See [Installing](brain/Installing.md).\n", encoding="utf-8")
    structure.refresh(project.load(brain_dir))
    v = brain_dir / "vault"
    assert not note.exists() and (v / "private" / "Getting-started-idea.md").is_file()
    status = project.git(brain_dir, "status", "--porcelain").stdout
    assert "private" not in status
    for p in (v / "brain").glob("*.md"):
        assert "private/" not in p.read_text(), p.name
    data = flat.site_data(project.load(brain_dir))
    assert data["pages"]["private/Getting-started-idea"]["private"] is True
    flat.share(project.load(brain_dir), "Getting-started-idea")
    shared = v / "brain" / "Getting-started-idea.md"
    assert shared.is_file() and "private" not in front(shared)
    assert "brain/Getting-started-idea.md" in project.git(brain_dir, "status", "--porcelain", "-uall").stdout


# ------------------------------------------------------------------ the site


def test_site_draws_a_flat_brain_from_its_nodes(brain_dir, wiki):
    b = flattened(brain_dir, wiki)
    tabs = site.tabs_for(b)
    assert "brain/" in tabs[0]["match"]
    data = flat.site_data(b)
    page = data["pages"]["brain/Getting-started"]
    assert page["nodes"] == ["Guides"] and page["cluster"] == "workflows"
    assert "brain/Installing" in page["links"]
    assert data["pages"]["brain/Guides"]["partOf"] == ["workflows"]
    assert data["pages"]["brain/workflows"]["head"] is True
    dest = site.prepare(b, site.template())
    explorer = json.loads((dest / "kb-explorer.json").read_text())
    assert explorer["rank"]["brain/workflows"] == 2 and "brain/Getting-started" in explorer["flat"]["pages"]
    assert explorer["labels"]["brain"] == "Brain"
    assert 'ignorePatterns: [".trash"' in (dest / "quartz.config.ts").read_text()
    assert '"private"' not in (dest / "quartz.config.ts").read_text().split("ignorePatterns")[1].split("]")[0]


def test_a_changed_harvested_file_is_listed_until_its_note_is_updated(brain_dir, wiki):
    flattened(brain_dir, wiki)
    v = brain_dir / "vault"
    (v / "raw" / "report.pdf").write_bytes(b"%PDF-1.4 first")
    note = v / "brain" / "Report.md"
    note.write_text("---\ntitle: Report\nharvested_from: raw/report.pdf\n---\n\nSummary: value 1.\n", encoding="utf-8")

    def again():
        structure.refresh(project.load(brain_dir))
        tasks = (brain_dir / "knowledge" / "tasks.md").read_text(encoding="utf-8")
        return tasks.split("## Files to harvest again")[1].split("##")[0]
    assert "report.pdf" not in again()                    # first seen: recorded
    (v / "raw" / "report.pdf").write_bytes(b"%PDF-1.4 second")
    listed = again()
    assert "`raw/report.pdf` changed: update [Report](brain/Report.md)" in listed
    assert "report.pdf" in again()                        # still listed until the note changes
    note.write_text(note.read_text(encoding="utf-8").replace("value 1", "value 2"), encoding="utf-8")
    assert "report.pdf" not in again()


def test_private_files_stay_out_of_the_shared_lock(brain_dir, wiki):
    # brain.lock is committed: what brain remembers about vault/private/ goes to
    # .brain/private.lock on this computer, and still works (a changed private file is listed)
    import json
    flattened(brain_dir, wiki)
    v = brain_dir / "vault"
    (v / "private").mkdir(exist_ok=True)
    (v / "private" / "draft.pdf").write_bytes(b"%PDF-1.4 first")
    note = v / "private" / "Draft.md"
    note.write_text("---\ntitle: Draft\nprivate: true\nharvested_from: private/draft.pdf\n---\n\nSummary.\n",
                    encoding="utf-8")

    def again():
        structure.refresh(project.load(brain_dir))
        return (brain_dir / "knowledge" / "tasks.md").read_text(encoding="utf-8")
    again()
    assert "private/" not in (brain_dir / "brain.lock").read_text(encoding="utf-8")
    local = json.loads((brain_dir / ".brain" / "private.lock").read_text(encoding="utf-8"))
    assert "private/draft.pdf" in local["harvested"] and "private/Draft.md" in local["pages"]
    assert "private/draft.pdf" in project.load(brain_dir).lock["harvested"]   # merged back on load
    (v / "private" / "draft.pdf").write_bytes(b"%PDF-1.4 second")
    assert "`private/draft.pdf` changed" in again()
    assert "private/" not in (brain_dir / "brain.lock").read_text(encoding="utf-8")
    # an older brain.lock that still names private files: moved out on the next save
    lock = json.loads((brain_dir / "brain.lock").read_text(encoding="utf-8"))
    lock["harvested"]["private/old.pdf"] = {"file": "x", "note": "y"}
    (brain_dir / "brain.lock").write_text(json.dumps(lock), encoding="utf-8")
    b = project.load(brain_dir)
    b.save_lock()
    assert "private/" not in (brain_dir / "brain.lock").read_text(encoding="utf-8")
    assert "private/old.pdf" in json.loads((brain_dir / ".brain" / "private.lock").read_text())["harvested"]


def test_notes_follow_raw_folders_and_folders_never_change_nodes(brain_dir, wiki):
    import json
    from brain.cli import main
    flattened(brain_dir, wiki)
    v = brain_dir / "vault"
    (v / "raw" / "project_1" / "source_files").mkdir(parents=True)
    (v / "raw" / "project_1" / "source_files" / "report.pdf").write_bytes(b"%PDF-1.4")
    structure.refresh(project.load(brain_dir))
    tasks = (brain_dir / "knowledge" / "tasks.md").read_text(encoding="utf-8")
    assert "`raw/project_1/source_files/report.pdf` -> `brain/project_1/source_files/report.md`" in tasks
    # the note, in that folder: in Guides by its front matter, not by its folder
    note = v / "brain" / "project_1" / "source_files" / "report.md"
    note.parent.mkdir(parents=True)
    note.write_text("---\ntitle: Report\nharvested_from: raw/project_1/source_files/report.pdf\n"
                    "nodes: [Guides]\n---\n\nSummary.\n", encoding="utf-8")
    structure.refresh(project.load(brain_dir))
    assert "[Report](brain/project_1/source_files/report.md)" in (v / "brain" / "Guides.md").read_text(encoding="utf-8")
    data = flat.site_data(project.load(brain_dir))
    assert data["pages"]["brain/project_1/source_files/report"]["cluster"] == "workflows"
    assert main(["--root", str(brain_dir), "move", "report", "--to", "software"]) == 0
    assert front(note)["nodes"] == ["software"]
    # sidebar: nodes by default; directories when brain.yml says so
    b = project.load(brain_dir)
    dest = site.prepare(b, site.template())
    assert json.loads((dest / "kb-explorer.json").read_text())["flat"]["sidebar"] == "nodes"
    b.config["sidebar"] = "directories"
    b.save_config()
    dest = site.prepare(project.load(brain_dir), site.template())
    assert json.loads((dest / "kb-explorer.json").read_text())["flat"]["sidebar"] == "directories"
    b.config["sidebar"] = "folders"
    b.save_config()
    with pytest.raises(BrainError, match="nodes .* or directories"):
        site.prepare(project.load(brain_dir), site.template())


@pytest.mark.parametrize("old_record", [False, True])
def test_pages_imported_into_a_node_keep_being_refreshed(tmp_path, brain_dir, old_record):
    wiki = make_wiki(tmp_path / "w.wiki", {"Home.md": "Home.\n", "Setup.md": "From the wiki.\n",
                                           "Use.md": "See [setup](Setup).\n"})
    b = brain_dir
    brain = project.load(b)
    brain.config.update(layout="flat", head_nodes=[{"name": "work", "description": "all"}])
    brain.save_config()
    structure.refresh(project.load(b))

    def read(rel):
        return (b / "vault" / rel).read_text(encoding="utf-8")
    sources.add(project.load(b), str(wiki), node="work")
    if old_record:     # as brains recorded it before: the page's nodes counted
        brain = project.load(b)
        for f, r in brain.lock["sources"]["w-wiki"]["files"].items():
            r.setdefault("src", r["sha"])
            r["sha"] = sources.sha((b / "vault" / f).read_bytes())
        brain.save_lock()
    for text in ("Newer.", "Newest."):
        structure.refresh(project.load(b))
        assert "brain:related" in read("brain/Setup.md")
        (wiki / "Setup.md").write_text(text + "\n")
        git(wiki, "commit", "-qam", text)
        report = sources.update(project.load(b), "w-wiki")
        assert report.refreshed == ["brain/Setup.md"] and report.kept_edited == []
        assert text in read("brain/Setup.md") and front(b / "vault/brain/Setup.md")["nodes"] == ["work"]
    structure.refresh(project.load(b))
    path = b / "vault/brain/Setup.md"
    path.write_text(path.read_text().replace("Newest.", "Mine."))      # a real edit is still kept
    (wiki / "Setup.md").write_text("Later.\n")
    git(wiki, "commit", "-qam", "later")
    assert sources.update(project.load(b), "w-wiki").kept_edited == ["brain/Setup.md"]
