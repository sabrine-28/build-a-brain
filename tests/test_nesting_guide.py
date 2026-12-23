"""What README ("How nesting and links work") and AGENTS.md promise about nodes and links."""
import pytest

from brain import flat, project, structure
from test_merge import make, page


def p(name, **keys):
    return page(name, name, **keys)


@pytest.fixture
def root(tmp_path):
    return make(tmp_path / "a", "A", {"projects": "p", "methods": "m"}, {
        "brain/Alpha.md": p("Alpha", node=True, nodes=["projects"]),
        "brain/Alpha-tests.md": p("Alpha tests", node=True, nodes=["Alpha"]),
        "brain/Test-3.md": p("Test 3", nodes=["alpha", "Alpha-tests"]),
        "brain/Both.md": p("Both", nodes=["Alpha", "methods"]),
        "brain/M1.md": p("M1", node=True, nodes=["methods", "M2"]),
        "brain/M2.md": p("M2", node=True, nodes=["methods", "M1"]),
        "brain/Under.md": p("Under", nodes=["Both"]),
        "brain/Linked.md": p("Linked", nodes=["methods"], link=["Alpha"]),
    })


def test_nesting_and_links_work_as_the_guide_says(root):
    structure.refresh(project.load(root))
    pages = flat.site_data(project.load(root))["pages"]

    def linked(name):
        return [r["target"] for r in pages[f"brain/{name}"]["relations"] if r["type"] == "linked"]
    assert pages["brain/Alpha"]["partOf"] == ["projects"]
    assert pages["brain/Alpha-tests"]["partOf"] == ["Alpha"]
    assert pages["brain/Test-3"]["nodes"] == ["Alpha-tests"]              # the deepest, whatever the capitals
    assert pages["brain/Both"]["nodes"] == ["Alpha", "methods"]           # separate branches: both
    assert pages["brain/M1"]["partOf"] == ["methods"]                     # they name each other: linked
    assert linked("M1") + linked("M2")
    assert pages["brain/Under"]["nodes"] == []                            # Both is no node
    assert "`Both`, used by `brain/Under.md`" in (root / "knowledge/tasks.md").read_text()
    assert linked("Linked") == ["brain/Alpha"]
    assert "[Linked](brain/Linked.md)" in (root / "vault/brain/Alpha.md").read_text()
    assert "alpha" in (root / "vault/brain/Test-3.md").read_text().lower().split("---")[1]   # kept as written


def test_an_unedited_agents_file_is_brought_up_to_date_and_an_edited_one_is_not(root):
    agents = root / "AGENTS.md"
    agents.write_text(structure.AGENTS)
    structure.refresh(project.load(root))
    assert agents.read_text() == flat.AGENTS and "## Nesting and links" in flat.AGENTS
    agents.write_text(structure.AGENTS + "\nOur own rule.\n")
    structure.refresh(project.load(root))
    assert agents.read_text().endswith("Our own rule.\n")


def test_a_changed_agents_text_has_its_old_version_listed():
    assert flat._sha16(flat.AGENTS) not in flat.OLD_AGENTS
    assert flat._sha16(flat.AGENTS) == "a55609b249478cfe", "AGENTS changed: add this hash to OLD_AGENTS, then put the new one here"
