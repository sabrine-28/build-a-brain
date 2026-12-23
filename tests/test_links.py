"""`nodes:` puts a page, or a node, under a node; `link:` draws a line between two pages."""
import json

import pytest

from brain import cli, flat, project, structure
from brain.pages import split_front_matter
from test_merge import make, page


def read(root, rel):
    return (root / "vault" / rel).read_text(encoding="utf-8")


def front(root, rel):
    return split_front_matter(read(root, rel))[0]


def site(root):
    return flat.site_data(project.load(root))["pages"]


def lines(root, name):
    return [r["target"] for r in site(root)[f"brain/{name}"]["relations"]]


@pytest.fixture
def root(tmp_path):
    return make(tmp_path / "a", "A", {"materials": "m", "Reader": "r", "theory": "t"}, {
        "brain/Reader.md": page("Reader", "reads", node=True),
        "brain/Sample.md": page("Sample one", "sample", node=True, nodes=["Reader"]),
        "brain/Log.md": page("Log", "log", nodes=["Sample"]),
        "brain/Alone.md": page("Alone", "alone")})


def test_nodes_puts_a_node_under_a_node(root):
    structure.refresh(project.load(root))
    s = site(root)
    assert s["brain/Sample"]["partOf"] == ["Reader"] and s["brain/Sample"]["cluster"] == "Reader"
    assert s["brain/Log"]["cluster"] == "Reader"
    assert "[Sample one](brain/Sample.md)" in read(root, "brain/Reader.md")
    assert "[Log](brain/Log.md)" in read(root, "brain/Sample.md")


def test_part_of_is_rewritten_as_nodes(root):
    path = root / "vault/brain/Sample.md"
    path.write_text(page("Sample one", "sample", node=True, part_of=["Reader"], nodes=["theory"]))
    out = "\n".join(structure.refresh(project.load(root)))
    assert "part_of" in out
    got = front(root, "brain/Sample.md")
    # it stays where it was; the `nodes` a node's page used to ignore only drew a line
    assert "part_of" not in got and got["nodes"] == ["Reader"] and got["link"] == ["theory"]
    assert site(root)["brain/Sample"]["partOf"] == ["Reader"] and lines(root, "Sample") == ["brain/theory"]
    assert "part_of" not in "\n".join(structure.refresh(project.load(root)))


def test_nodes_that_now_sit_under_another_are_listed_once(root):
    lock = json.loads((root / "brain.lock").read_text())       # as an earlier version left it
    lock.pop("nodes_nest", None)
    (root / "brain.lock").write_text(json.dumps(lock))
    assert "Sample (under Reader)" in "\n".join(structure.refresh(project.load(root)))
    assert "Sample (under Reader)" not in "\n".join(structure.refresh(project.load(root)))


def test_nodes_between_two_head_nodes_is_a_link(root):
    path = root / "vault/brain/materials.md"
    path.write_text(page("Materials", "m", node=True, nodes=["Reader"]))
    out = "\n".join(structure.refresh(project.load(root)))
    s = site(root)
    assert s["brain/materials"]["head"] and s["brain/materials"]["partOf"] == [] == s["brain/materials"]["nodes"]
    assert lines(root, "materials") == ["brain/Reader"]
    assert "## Linked to\n\n- [Reader](brain/Reader.md)" in read(root, "brain/materials.md")
    assert "## Linked to\n\n- [Materials](brain/materials.md)" in read(root, "brain/Reader.md")
    pages = read(root, "brain/Reader.md").split("brain:pages start")[1].split("brain:pages end")[0]
    assert "materials.md" not in pages
    assert "materials" in out and "main node" in out


def test_link_draws_a_line_and_moves_nothing(root):
    path = root / "vault/brain/Alone.md"
    path.write_text(page("Alone", "alone", link=["SAMPLE", "brain/Log.md", "Alone", "Nothing"]))
    structure.refresh(project.load(root))
    s = site(root)
    assert lines(root, "Alone") == ["brain/Sample", "brain/Log"]
    assert s["brain/Alone"]["cluster"] == "" and s["brain/Alone"]["nodes"] == []
    assert "[Alone](brain/Alone.md)" in read(root, "brain/Log.md")
    assert "`Nothing`, used by `brain/Alone.md`" in (root / "knowledge/tasks.md").read_text()
    path.write_text(page("Alone", "alone"))
    structure.refresh(project.load(root))
    assert "Linked to" not in read(root, "brain/Alone.md") + read(root, "brain/Log.md")


def test_a_private_note_is_not_named_on_a_shared_page(root):
    (root / "vault/private").mkdir(exist_ok=True)
    (root / "vault/private/Secret.md").write_text(page("Secret", "s", private=True, link=["Log"]))
    (root / "vault/brain/Alone.md").write_text(page("Alone", "alone", link=["Secret"]))
    structure.refresh(project.load(root))
    assert "[Log](brain/Log.md)" in read(root, "private/Secret.md")
    assert "Secret.md" not in read(root, "brain/Log.md") + read(root, "brain/Alone.md")
    assert lines(root, "Alone") == []


def test_link_follows_renames_and_deleted_nodes(root):
    (root / "vault/brain/Alone.md").write_text(page("Alone", "alone", link=["Log", "Sample", "theory"]))
    structure.refresh(project.load(root))
    v = root / "vault/brain"
    (v / "Log.md").rename(v / "Progress.md")
    structure.refresh(project.load(root))
    assert front(root, "brain/Alone.md")["link"] == ["Progress", "Sample", "theory"]
    (v / "Sample.md").rename(v / "Sample-One.md")
    structure.refresh(project.load(root))
    assert front(root, "brain/Alone.md")["link"] == ["Progress", "Sample-One", "theory"]
    (v / "Sample-One.md").unlink()
    structure.refresh(project.load(root))
    assert front(root, "brain/Alone.md")["link"] == ["Progress", "theory"]


@pytest.mark.parametrize("two, three", [(["Reader", "Three"], ["Reader", "Two"]), (["Three"], ["Two"])])
def test_nodes_of_the_same_rank_are_linked(root, two, three):
    (root / "vault/brain/Two.md").write_text(page("Two", "2", node=True, nodes=two))
    (root / "vault/brain/Three.md").write_text(page("Three", "3", node=True, nodes=three))
    out = "\n".join(structure.refresh(project.load(root)))
    s, top = site(root), ["Reader"] if "Reader" in two else []
    assert s["brain/Two"]["partOf"] == s["brain/Three"]["partOf"] == top
    assert "brain/Three" in lines(root, "Two") and "circle" not in out
    assert "## Linked to\n\n- [Two](brain/Two.md)" in read(root, "brain/Three.md")
    assert front(root, "brain/Two.md")["nodes"] == two


def test_a_node_below_a_smaller_node_still_nests(root):
    (root / "vault/brain/Two.md").write_text(page("Two", "2", node=True, nodes=["Sample", "theory"]))
    structure.refresh(project.load(root))
    assert site(root)["brain/Two"]["partOf"] == ["Sample", "theory"] and lines(root, "Two") == []


def test_a_node_naming_a_node_and_one_below_it_sits_under_the_nearest(root):
    path = root / "vault/brain/Two.md"
    path.write_text(page("Two", "2", node=True, nodes=["Reader", "Sample"]))      # Sample is under Reader
    (root / "vault/brain/Deep.md").write_text(page("Deep", "d", nodes=["Reader", "Sample", "Two"]))
    structure.refresh(project.load(root))
    s = site(root)
    assert s["brain/Two"]["partOf"] == ["Sample"] and s["brain/Two"]["above"] == ["brain/Reader"]
    assert lines(root, "Two") == [] and s["brain/Deep"]["nodes"] == ["Two"]
    assert "Two.md" in read(root, "brain/Sample.md") and "Two.md" not in read(root, "brain/Reader.md")
    assert front(root, "brain/Two.md")["nodes"] == ["Reader", "Sample"]                # as written
    (root / "vault/brain/Sample.md").unlink()                                          # then the next one up
    structure.refresh(project.load(root))
    assert site(root)["brain/Two"]["partOf"] == ["Reader"]


def test_nodes_in_a_circle_are_reported(root):
    for n, o in (("One", "Two"), ("Two", "Three"), ("Three", "One")):
        (root / f"vault/brain/{n}.md").write_text(page(n, n, node=True, nodes=[o]))
    out = "\n".join(structure.refresh(project.load(root)))
    assert "One, Three, Two" in out and "circle" in out and "link" in out


def test_brain_link(root, capsys, monkeypatch):
    monkeypatch.chdir(root)
    assert cli.main(["link", "materials", "reader"]) == 0
    assert front(root, "brain/materials.md")["link"] == ["Reader"]
    assert site(root)["brain/materials"]["head"] and lines(root, "materials") == ["brain/Reader"]
    assert cli.main(["link", "Reader", "materials"]) == 0            # already linked, from the other side
    assert "link" not in front(root, "brain/Reader.md")
    assert cli.main(["link", "reader", "materials", "--remove"]) == 0
    assert "link" not in front(root, "brain/materials.md") and lines(root, "materials") == []
    assert cli.main(["link", "reader", "nowhere"]) != 0


def test_brain_move_writes_nodes_for_a_node_too(root, monkeypatch):
    monkeypatch.chdir(root)
    assert cli.main(["move", "Sample", "--to", "theory"]) == 0
    got = front(root, "brain/Sample.md")
    assert got["nodes"] == ["theory"] and "part_of" not in got
    assert cli.main(["move", "materials", "--to", "theory"]) != 0


# ------------------------------------------------------------------ the deepest node


def test_a_page_is_shown_in_its_deepest_node(root):
    path = root / "vault/brain/Log.md"
    path.write_text(page("Log", "log", nodes=["Reader", "Sample", "theory"]))
    out = "\n".join(structure.refresh(project.load(root)))
    s = site(root)["brain/Log"]
    assert s["nodes"] == ["Sample", "theory"] and s["above"] == ["brain/Reader"] and s["cluster"] == "Reader"
    assert "Log.md" in read(root, "brain/Sample.md") and "Log.md" in read(root, "brain/theory.md")
    assert "Log.md" not in read(root, "brain/Reader.md") and "(1 pages)" in read(root, "brain/Reader.md")
    assert front(root, "brain/Log.md")["nodes"] == ["Reader", "Sample", "theory"]       # as written
    assert "unknown" not in out
    (root / "vault/brain/Sample.md").unlink()                                          # then the next one up
    structure.refresh(project.load(root))
    assert "Log.md" in read(root, "brain/Reader.md") and site(root)["brain/Log"]["nodes"] == ["Reader", "theory"]


def test_a_node_knows_the_nodes_further_up(root):
    (root / "vault/brain/Sub.md").write_text(page("Sub", "s", node=True, nodes=["Sample"]))
    structure.refresh(project.load(root))
    s = site(root)
    assert s["brain/Sub"]["above"] == ["brain/Reader"] and s["brain/Sample"]["above"] == []


def test_nodes_in_a_circle_never_hide_a_page(root):
    for n, o in (("One", "Two"), ("Two", "Three"), ("Three", "One")):
        (root / f"vault/brain/{n}.md").write_text(page(n, n, node=True, nodes=[o]))
    (root / "vault/brain/Log.md").write_text(page("Log", "log", nodes=["One", "Two"]))
    structure.refresh(project.load(root))
    assert site(root)["brain/Log"]["nodes"] == ["One", "Two"]


def test_front_matter_read_twice_is_not_shared():
    text = "---\nnodes: [a]\n---\n\nx\n"
    split_front_matter(text)[0]["nodes"].append("b")
    assert split_front_matter(text)[0]["nodes"] == ["a"]
