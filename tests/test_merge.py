"""brain merge: two flat brains into one of them, or into a new one."""

import json
import shutil
from pathlib import Path

import pytest

from brain import build, connections, history, merge, project, sources, structure
from brain.check import check
from brain.cli import main
from brain.init import init
from brain.pages import set_front, split_front_matter
from brain.project import BrainError
from conftest import URL, WIKI, git
from test_brain import make_wiki


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    for k in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{k}_NAME", "Ada")
        monkeypatch.setenv(f"GIT_{k}_EMAIL", "ada@example.com")
    monkeypatch.setenv("BUILD_A_BRAIN_CONFIG", str(tmp_path / "settings" / "config.yml"))
    monkeypatch.chdir(tmp_path)


def make(folder: Path, title: str, heads: dict, pages: dict) -> Path:
    init(folder, title)
    b = project.load(folder)
    b.config.update(layout="flat", head_nodes=[{"name": n, "description": d} for n, d in heads.items()])
    b.save_config()
    for rel, text in pages.items():
        path = b.vault / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode())
    structure.refresh(project.load(folder))
    save(folder)
    return folder


def save(folder):
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "--allow-empty", "-m", "save")


def page(title, body, **front):
    return set_front(f"{body}\n", title=title, **front)


def read(folder, rel):
    return (folder / "vault" / rel).read_text(encoding="utf-8")


def front(folder, rel):
    return split_front_matter(read(folder, rel))[0]


def tree(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*")
            if p.is_file() and ".git" not in p.parts and p.name != "tasks.md"}   # tasks.md: not in checkpoints


@pytest.fixture
def one(tmp_path):
    return make(tmp_path / "one", "Lab", {"materials": "what we study", "software": "codes"}, {
        "brain/Iron.md": page("Iron", "Iron is a metal. ![p](raw/plot.png)", nodes=["materials"]),
        "brain/Shared.md": page("Shared", "The same words.", nodes=["materials"], tags=["a"]),
        "brain/Setup.md": page("Setup", "Install with pip.", nodes=["software"]),
        "raw/plot.png": b"one", "raw/same.png": b"same"})


@pytest.fixture
def two(tmp_path):
    return make(tmp_path / "two", "Office", {"materials": "stock we buy", "people": "who does what"}, {
        "brain/Setup.md": page("Setup", "Ask Bo for a laptop.", nodes=["people"]),
        "brain/Bo.md": page("Bo", "See [setup](brain/Setup.md) and [[brain/Setup]], not `[[Setup]]`. "
                                  "![p](raw/plot.png) ![[plot.png]]", nodes=["people", "suppliers"]),
        "brain/Shared.md": page("Shared", "The same words.", nodes=["people"], tags=["b"]),
        "brain/suppliers.md": page("Suppliers", "Who sells.", node=True, part_of=["materials"]),
        "raw/plot.png": b"two", "raw/same.png": b"same"})


def merged_ok(folder):
    """What every merge of the two fixtures gives, whichever is the host."""
    assert check(project.load(folder))[0] == []
    assert sorted(front(folder, "brain/Shared.md")["nodes"]) == ["materials", "people"]
    assert sorted(front(folder, "brain/Shared.md")["tags"]) == ["a", "b"]
    names = {n["name"]: n["description"] for n in structure.head_nodes(project.load(folder))}
    assert set(names) == {"materials", "software", "people"}
    assert "what we study" in names["materials"] and "stock we buy" in names["materials"]
    assert front(folder, "brain/suppliers.md")["nodes"] == ["materials"]
    assert "brain/Iron.md" in read(folder, "brain/materials.md") and "brain/suppliers.md" in read(folder, "brain/materials.md")
    assert len(list((folder / "vault/raw").glob("same*.png"))) == 1


def test_into_one_of_the_two(one, two, capsys):
    before = tree(two)
    assert main(["merge", str(one), str(two), str(one)]) == 0
    assert tree(two) == before
    merged_ok(one)
    # different pages and files with one name are both kept, and links follow
    assert "pip" in read(one, "brain/Setup.md") and "laptop" in read(one, "brain/Setup-office.md")
    assert front(one, "brain/Setup-office.md")["title"] == "Setup (Office)"
    bo = read(one, "brain/Bo.md")
    assert "(brain/Setup-office.md)" in bo and "[[brain/Setup-office|Setup]]" in bo and "`[[Setup]]`" in bo
    assert "(raw/plot-office.png)" in bo and "![[plot-office.png]]" in bo
    assert (one / "vault/raw/plot-office.png").read_bytes() == b"two"
    report = next((one / "knowledge").glob("merged-office-*.md")).read_text()
    assert "`brain/Setup.md` and `brain/Setup-office.md`" in report
    assert "brain undo" in capsys.readouterr().out


def test_host_can_be_the_second(one, two):
    merge.merge(str(one), str(two), str(two))
    merged_ok(two)
    assert "pip" in read(two, "brain/Setup-lab.md")
    assert not (one / "vault/brain/Bo.md").exists()


def test_dry_run_and_undo(one, two):
    before = tree(one)
    out = "\n".join(merge.merge(str(one), str(two), str(one), dry_run=True))
    assert "brain/Setup.md -> brain/Setup-office.md" in out and tree(one) == before
    assert "nothing created" in merge.merge(str(one), str(two), "both", dry_run=True)[-1]
    assert not Path("both").exists() and tree(one) == before
    merge.merge(str(one), str(two), str(one))
    history.undo(history.load(one))
    now = {k: v for k, v in tree(one).items() if not k.startswith(".brain/")}
    assert now == {k: v for k, v in before.items() if not k.startswith(".brain/")}


def test_merging_again_adds_only_what_is_new(one, two):
    merge.merge(str(one), str(two), str(one))
    save(one)
    # joined by hand after the first merge
    (one / "vault/brain/Setup-office.md").unlink()
    (one / "vault/brain/Bo.md").write_text(read(one, "brain/Bo.md").replace("Setup-office", "Setup") + "\nMore.\n")
    structure.refresh(project.load(one))
    (two / "vault/brain/New.md").write_text(page("New", "Fresh.", nodes=["people"]))
    before = set(tree(one))
    merge.merge(str(one), str(two), str(one))
    added = {f for f in set(tree(one)) - before if f.startswith("vault/")}
    assert added == {"vault/brain/New.md"}
    assert "More." in read(one, "brain/Bo.md")


def test_into_a_new_brain(one, two, tmp_path):
    before = tree(one), tree(two)
    out = merge.merge(str(one), str(two), "both", title="Both", head_nodes=["ideas: loose ideas"])
    both = tmp_path / "both"
    assert (tree(one), tree(two)) == before
    assert project.load(both).title == "Both" and "ideas" in str(project.load(both).config["head_nodes"])
    assert "Local only" in "\n".join(out)
    assert not project.git(both, "status", "--porcelain").stdout.strip()
    b = project.load(both)
    b.config["head_nodes"] = [n for n in b.config["head_nodes"] if n["name"] != "ideas"]
    b.save_config()
    (both / "vault/brain/ideas.md").unlink()
    structure.refresh(project.load(both))
    merged_ok(both)


def test_new_brain_from_a_recipe_is_pushed(one, two, tmp_path, monkeypatch):
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    monkeypatch.setattr(build, "remote_for", lambda recipe: str(remote))
    (tmp_path / "team.yml").write_text("name: team\ntitle: Team\nsite: https://team.example.com/brain\n"
                                       "paths: {contents: overview}\n")
    merge.merge(str(one), str(two), "team.yml")
    team = tmp_path / "team"
    assert project.load(team).config["base_url"] == "team.example.com/brain"
    assert (team / ".gitlab-ci.yml").is_file() and (team / "vault/overview/index.md").is_file()
    pushed = project.git(remote, "ls-tree", "-r", "--name-only", "main").stdout
    assert "vault/brain/Bo.md" in pushed


def test_refusals(one, two, tmp_path):
    def refused(why, *args, **kw):
        with pytest.raises(BrainError, match=why):
            merge.merge(*map(str, args), **kw)
    refused("two different", one, one, one)
    refused("not a brain", one, one / "vault", one)
    third = make(tmp_path / "three", "Three", {"x": "y"}, {})
    refused("another brain", one, two, third)
    refused("not an empty", one, two, tmp_path)
    refused("inside", one, two, one / "new")
    refused("for a new host", one, two, one, title="x")
    init(tmp_path / "folders", "Folders")
    refused("brain flatten", one, tmp_path / "folders", one)


def test_a_failed_new_brain_leaves_nothing(one, two, tmp_path, monkeypatch):
    monkeypatch.setattr(merge, "_knowledge", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        merge.merge(str(one), str(two), "both")
    assert not (tmp_path / "both").exists()


# ------------------------------------------------------------------ nodes


def test_a_node_with_the_name_of_a_page_is_renamed(one, tmp_path):
    other = make(tmp_path / "other", "Other", {"iron": "all about it"},
                 {"brain/Ore.md": page("Ore", "Dug up.", nodes=["iron"])})
    merge.merge(str(one), str(other), str(one))
    assert "iron-other" in {n["name"] for n in structure.head_nodes(project.load(one))}
    assert front(one, "brain/Ore.md")["nodes"] == ["iron-other"]
    assert "is a metal" in read(one, "brain/Iron.md")


def test_node_pages_that_both_say_something(one, two):
    for folder, text in ((one, "Our own words on materials."), (two, "Other words on stock.")):
        path = folder / "vault/brain/materials.md"
        path.write_text(path.read_text().replace("what we study", text).replace("stock we buy", text))
    merge.merge(str(one), str(two), str(one))
    assert "Our own words" in read(one, "brain/materials.md")
    kept = front(one, "brain/materials-office.md")
    assert kept["nodes"] == ["materials"] and "node" not in kept
    assert "Other words" in read(one, "brain/materials-office.md")


def test_nodes_never_sit_under_themselves(tmp_path):
    a = make(tmp_path / "a", "A", {"top": "t"}, {"brain/x.md": page("x", "x", node=True, part_of=["y"]),
                                                 "brain/y.md": page("y", "y", node=True, part_of=["top"])})
    b = make(tmp_path / "b", "B", {"top": "t"}, {"brain/y.md": page("y", "y", node=True, part_of=["x"]),
                                                 "brain/x.md": page("x", "x", node=True, part_of=["top"])})
    merge.merge(str(a), str(b), str(a))
    assert front(a, "brain/x.md")["nodes"] == ["y", "top"] and front(a, "brain/y.md")["nodes"] == ["top"]


@pytest.fixture
def related(tmp_path):
    text = "Ferroelectric hysteresis polarisation switching domains, sample {}."
    return [make(tmp_path / n, n.upper(), {"work": "all"},
                 {f"brain/{n}{i}.md": page(f"{n}{i}", text.format(i), nodes=["work"]) for i in range(3)})
            for n in ("a", "b")]


def test_new_nodes_across_both(related):
    a, b = related
    asked = []
    out = "\n".join(merge.merge(str(a), str(b), str(a), ask=lambda g, titles: asked.append(g)))
    assert len(asked) == 1 and len(asked[0]["pages"]) == 6 and "could become nodes" in out
    assert "Possible nodes" in next((a / "knowledge").glob("merged-*.md")).read_text()
    history.undo(history.load(a))
    merge.merge(str(a), str(b), str(a), ask=lambda g, titles: "Ferroelectrics: switching")
    assert front(a, "brain/ferroelectrics.md")["nodes"] == ["work"]
    assert front(a, "brain/b1.md")["nodes"] == ["work", "ferroelectrics"]
    assert "brain/b1.md" in read(a, "brain/ferroelectrics.md")


def test_groups_one_brain_already_had_are_not_offered(related, tmp_path):
    a, _b = related
    shutil.copytree(a, tmp_path / "fork")
    (tmp_path / "fork/vault/brain/other.md").write_text(page("Other", "Unlike.", nodes=["work"]))
    out = "\n".join(merge.merge(str(a), str(tmp_path / "fork"), str(a), new_nodes=True))
    assert "could become nodes" not in out
    assert all(split_front_matter(f.read_text())[0].get("node") is not True or f.stem in ("top", "work") for f in (a / "vault/brain").glob("*.md"))


def test_new_nodes_without_asking(related):
    a, b = related
    merge.merge(str(a), str(b), str(a), new_nodes=True)
    made = [p for p in (a / "vault/brain").glob("*.md") if {"node": True, "nodes": ["work"]}.items() <= split_front_matter(p.read_text())[0].items()]
    assert len(made) == 1


# ------------------------------------------------------------------ sources


def test_a_source_both_import_is_one_source(tmp_path):
    wiki = make_wiki(tmp_path / "proj.wiki", WIKI)
    a = make(tmp_path / "a", "A", {"work": "all"}, {})
    b = make(tmp_path / "b", "B", {"work": "all"}, {})
    for folder in (a, b):
        sources.add(project.load(folder), str(wiki), wiki_urls=[URL], node="work")
        structure.refresh(project.load(folder))
    edited = b / "vault/brain/Installing.md"
    edited.write_text(edited.read_text() + "\nEdited in B.\n")
    merge.merge(str(a), str(b), str(a))
    brain = project.load(a)
    assert len(brain.sources()) == 1
    assert not (a / "vault/brain/Getting-started-b.md").exists()
    copy = front(a, "brain/Installing-b.md")
    assert "Edited in B." in read(a, "brain/Installing-b.md") and "source_path" not in copy
    assert sources.update(brain, brain.sources()[0]["id"]).kept_edited == []


def test_a_new_source_keeps_being_updated(tmp_path, one):
    files = {"Home.md": "Home.\n", "Setup.md": "From the wiki.\n", "Use.md": "See [setup](Setup).\n"}
    wiki = make_wiki(tmp_path / "other.wiki", files)
    b = make(tmp_path / "b", "B", {"work": "all"}, {})
    sources.add(project.load(b), str(wiki), node="work")
    structure.refresh(project.load(b))
    merge.merge(str(one), str(b), str(one))
    assert "brain/Setup-b.md" in read(one, "brain/Use.md")      # renamed, links rewritten: still not edited
    (wiki / "Setup.md").write_text("Newer.\n")
    (wiki / "Use.md").write_text("Now see [setup](Setup).\n")
    git(wiki, "commit", "-qam", "newer")
    brain = project.load(one)
    report = sources.update(brain, brain.sources()[0]["id"])
    assert report.kept_edited == [], report
    assert "Newer." in read(one, "brain/Setup-b.md")
    assert "Now see" in read(one, "brain/Use.md") and "brain/Setup-b.md" in read(one, "brain/Use.md")
    assert "pip" in read(one, "brain/Setup.md")


# ------------------------------------------------------------------ private notes and the rest


def test_private_notes_and_ignored_files_stay_out_of_a_shared_brain(one, two):
    (two / "vault/private").mkdir(exist_ok=True)
    (two / "vault/private/salary.md").write_text(page("Salary", "Shh.", private=True))
    (two / ".gitignore").write_text((two / ".gitignore").read_text() + "vault/raw/secret.png\n")
    (two / "vault/raw/secret.png").write_bytes(b"x")
    out = "\n".join(merge.merge(str(one), str(two), str(one)))
    assert "1 files that Office's git ignores were left out" in out
    assert not (one / "vault/raw/secret.png").exists()
    git(one, "add", "-A")
    staged = project.git(one, "diff", "--cached", "--name-only").stdout + (one / "brain.lock").read_text()
    assert (one / "vault/private/salary.md").is_file() and "salary" not in staged


def test_reviewed_connections_come_along(one, two):
    rel = [{"source": "brain/Bo.md", "target": "brain/Setup.md", "type": "wrote", "reason": "Bo wrote it."}]
    (two / "knowledge/relationships.json").write_text(json.dumps(rel))
    merge.merge(str(one), str(two), str(one))
    assert json.loads((one / "knowledge/relationships.json").read_text())[0]["target"] == "brain/Setup-office.md"
    assert "Bo wrote it." in read(one, "brain/Bo.md") and check(project.load(one))[0] == []


def test_old_sources_folder_goes_to_raw(one, two):
    (two / "vault/sources").mkdir()
    (two / "vault/sources/report.txt").write_text("r")
    (two / "vault/brain/Bo.md").write_text(page("Bo", "See [r](sources/report.txt).", nodes=["people"]))
    merge.merge(str(one), str(two), str(one))
    assert "(raw/report.txt)" in read(one, "brain/Bo.md") and (one / "vault/raw/report.txt").is_file()
    assert (two / "vault/sources").is_dir()


def test_private_brains_are_refused(one, two, tmp_path):
    b = project.load(two)
    b.config["private"] = True
    b.save_config()
    before = tree(one)
    for host in (one, two, "new"):
        with pytest.raises(BrainError, match="is private"):
            merge.merge(str(one), str(two), str(host))
    assert tree(one) == before and not (tmp_path / "new").exists()


# ------------------------------------------------------------------ git URLs


@pytest.fixture
def urls(one, two, tmp_path):
    out = []
    for folder in (one, two):
        save(folder)
        bare = tmp_path / "remotes" / f"{folder.name}-brain.git"
        git(tmp_path, "clone", "-q", "--bare", str(folder), str(bare))
        out.append(bare.as_uri())
    return out


def heads(tmp_path):
    return [project.git(r, "rev-parse", "main").stdout for r in sorted((tmp_path / "remotes").iterdir())]


@pytest.fixture
def temp(tmp_path, monkeypatch):
    folder = tmp_path / "temp"
    folder.mkdir()
    monkeypatch.setattr(merge.tempfile, "tempdir", str(folder))
    return folder


def test_a_url_into_a_folder(one, urls, temp, tmp_path):
    before = heads(tmp_path)
    assert main(["merge", str(one), urls[1], str(one)]) == 0
    merged_ok(one)
    assert (one / "vault/brain/Setup-office.md").is_file()
    assert heads(tmp_path) == before and not list(temp.iterdir())


def test_two_urls_into_a_new_brain(urls, temp, tmp_path):
    merge.merge(*urls, "both", push=False)
    merged_ok(tmp_path / "both")
    assert not list(temp.iterdir())


def test_a_url_as_the_host(urls, temp, tmp_path):
    before = heads(tmp_path)
    out = "\n".join(merge.merge(*urls, urls[1].removesuffix(".git")))
    here = tmp_path / "two-brain"
    merged_ok(here)
    assert "Nothing was pushed" in out and str(here) in out
    assert heads(tmp_path) == before and not list(temp.iterdir())
    history.undo(history.load(here))
    assert not project.git(here, "status", "--porcelain").stdout.strip()
    with pytest.raises(BrainError, match="already exists"):
        merge.merge(*urls, urls[1])
    merge.merge(*urls, urls[1], folder=Path("elsewhere"))
    merged_ok(tmp_path / "elsewhere")
    assert main(["--root", str(tmp_path / "elsewhere"), "sync"]) == 0        # and then it can be shared
    assert heads(tmp_path) != before


def test_dry_run_with_urls_keeps_nothing(urls, temp, tmp_path):
    before = set(tmp_path.iterdir())
    out = "\n".join(merge.merge(*urls, urls[0], dry_run=True))
    assert urls[0] in out and "brain/Setup.md -> brain/Setup-office.md" in out
    assert set(tmp_path.iterdir()) == before and not list(temp.iterdir())


def test_url_refusals_leave_nothing(urls, one, temp, tmp_path, monkeypatch):
    before = set(tmp_path.iterdir())
    def refused(why, *args, **kw):
        with pytest.raises(BrainError, match=why) as e:
            merge.merge(*map(str, args), **kw)
        assert set(tmp_path.iterdir()) == before and not list(temp.iterdir())
        return str(e.value)
    refused("two different", urls[0], urls[0].removesuffix(".git"), "new")
    refused("one of the two brains", *urls, "https://example.com/other.git")
    refused("for a new host", *urls, urls[0], title="x")
    refused("could not clone", one, (tmp_path / "nothing.git").as_uri(), one)
    said = refused("could not clone", one, "https://me:s3cret@127.0.0.1:9/x/brain.git", one)
    assert "s3cret" not in said and "127.0.0.1:9/x/brain.git" in said
    monkeypatch.setattr(merge, "_apply", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        merge.merge(*urls, urls[0])
    assert set(tmp_path.iterdir()) == before


def test_a_url_brain_that_has_to_be_flattened(one, temp, tmp_path):
    init(tmp_path / "folders", "Folders")
    url = (tmp_path / "folders").as_uri()
    with pytest.raises(BrainError, match="a clone of file://.*brain sync"):
        merge.merge(str(one), url, str(one))


@pytest.mark.parametrize("text, key, name", [
    ("https://gitlab.com/Ada/My-Brain.git", "gitlab.com/ada/my-brain", "My-Brain"),
    ("git@gitlab.com:ada/my-brain.git", "gitlab.com/ada/my-brain", "my-brain"),
    ("ssh://git@gitlab.com/ada/my-brain/", "gitlab.com/ada/my-brain", "my-brain"),
    ("https://me:token@gitlab.com/ada/my-brain", "gitlab.com/ada/my-brain", "my-brain")])
def test_addresses_of_one_repository(text, key, name):
    assert merge._is_url(text) and merge._url_key(text) == key and merge._repo_name(text) == name
    assert "token" not in merge._shown(text)


def test_folders_are_not_urls():
    assert not any(merge._is_url(p) for p in ("my-brain", "../a/b", "C:\\brains\\one", "team.yml", "~/x@y"))


# ------------------------------------------------------------------ settings


LOOK = {"theme": "Pink Muted Rose", "sidebar": "directories", "graph": {"links": False}, "tabs": [{"People": "brain/people.md"}],
        "search_suggestions": ["laptop"], "task_limit": 5}


def configure(folder, **keys):
    b = project.load(folder)
    b.config.update(keys)
    b.save_config()
    save(folder)


def test_the_host_keeps_its_own_look(one, two, tmp_path):
    configure(two, **LOOK, publish=["raw/plot.png"])
    (two / "site").mkdir(exist_ok=True)
    (two / "site/custom.scss").write_text("body { color: red }\n")
    site = {p.name: p.read_bytes() for p in (one / "site").iterdir()}
    merge.merge(str(one), str(two), "new", push=False)
    assert not set(LOOK) & set(project.load(tmp_path / "new").config)
    merge.merge(str(one), str(two), str(one))
    config = project.load(one).config
    assert not set(LOOK) & set(config) and config["title"] == "Lab"
    assert config["publish"] == ["raw/plot-office.png"]         # about its files: comes along
    assert {p.name: p.read_bytes() for p in (one / "site").iterdir()} == site


def test_a_host_with_a_look_of_its_own_keeps_all_of_it(one, two):
    configure(one, theme="Minimal", tabs=[{"Iron": "brain/Iron.md"}])
    configure(two, **LOOK)
    merge.merge(str(one), str(two), str(one))
    config = project.load(one).config
    assert config["theme"] == "Minimal" and config["tabs"] == [{"Iron": "brain/Iron.md"}] and "sidebar" not in config


# ------------------------------------------------------------------ the database page


def share(folder, user, runs, *, profile="main", groups=("g",), when="2026-01-01", database=None):
    """AiiDA results as `brain update` writes them. `runs`: {uuid: status}."""
    b = project.load(folder)
    if database:
        structure.set_paths(b, database=database)
        b.save_config()
        structure.apply_paths(b)
        b = project.load(folder)
    conn = {"id": f"aiida-{user}", "kind": "aiida", "profile": profile, "user": user, "share": [f"group:{g}" for g in groups]}
    b.config["connections"] = [conn]
    b.save_config()
    connections.refresh(b, conn, collect=lambda s, _: export(user, runs, profile, groups, when))
    save(folder)


def export(user, runs, profile="main", groups=("g",), when="2026-01-01"):
    return {"user": user, "generated": when, "source": {"profile": profile, "machine": "m", "groups": list(groups)},
            "processes": [{"pk": i, "uuid": u, "status": s} for i, (u, s) in enumerate(runs.items())]}


def results(folder):
    b = project.load(folder)
    return {f.stem: {r["uuid"]: r["status"] for r in json.loads(f.read_text())["processes"]}
            for f in (b.vault / connections.results_dir(b)).glob("*.json") if f.name != "index.json"}


def test_results_of_one_person_are_joined(one, two):
    share(one, "ada", {"u1": "running"}, groups=["a"])
    share(two, "ada", {"u1": "finished", "u2": "finished"}, groups=["a", "b"], when="2026-02-01")
    merge.merge(str(one), str(two), str(one))
    assert results(one) == {"ada": {"u1": "finished", "u2": "finished"}}
    assert read(one, "database/aiida/ada.md").count("| finished |") == 2
    conns = project.load(one).connections()
    assert len(conns) == 1 and conns[0]["share"] == ["group:a", "group:b"]
    before = tree(one)
    merge.merge(str(one), str(two), str(one))
    assert {k: v for k, v in tree(one).items() if "database/" in k} == {k: v for k, v in before.items() if "database/" in k}


def test_an_empty_export_does_not_hide_results(one, two):
    share(one, "ada", {}, when="2026-03-01")
    share(two, "ada", {"u1": "finished"}, database="results")
    merge.merge(str(one), str(two), str(one))
    assert results(one) == {"ada": {"u1": "finished"}} and not (one / "vault/results").exists()


def test_results_from_two_profiles_stay_apart(one, two):
    share(one, "ada", {"u1": "finished"}, profile="laptop")
    share(two, "ada", {"u2": "finished"}, profile="cluster")
    merge.merge(str(one), str(two), str(one))
    both = {"ada": {"u1": "finished"}, "ada-office": {"u2": "finished"}}
    assert results(one) == both
    b = project.load(one)
    for c, runs in zip(b.connections(), ({"u1": "finished"}, {"u2": "finished"})):      # and an update keeps it so
        connections.refresh(b, c, collect=lambda s, _: export("ada", runs, c["profile"]))
    assert results(one) == both


def test_the_database_page(one, two, tmp_path):
    shutil.copytree(one, tmp_path / "bare")
    for folder, title in ((one, "Runs"), (two, "Data")):
        path = folder / "vault/database/index.md"
        path.write_text(path.read_text().replace("title: Database", f"title: {title}"))
    path.write_text(path.read_text() + "\nAsk Bo about these.\n")
    save(two)
    merge.merge(str(one), str(two), str(one))
    assert "Ask Bo" in read(one, "database/index.md") and front(one, "database/index.md")["title"] == "Runs"
    # both written in: both kept
    (one / "vault/database/index.md").write_text("---\ntitle: Runs\n---\n\nOur own words.\n")
    path.write_text(path.read_text() + "\nOr Cy.\n")
    for _ in range(2):
        merge.merge(str(one), str(two), str(one))
        assert "Our own words" in read(one, "database/index.md") and "Or Cy" in read(one, "database/index-office.md")
        assert not (one / "vault/database/index-office-2.md").exists()
    # a host without the page gets it
    bare = tmp_path / "bare"
    shutil.rmtree(bare / "vault/database")
    save(bare)
    merge.merge(str(bare), str(two), str(bare))
    assert "Ask Bo" in read(bare, "database/index.md") and check(project.load(bare))[0] == []


# ------------------------------------------------------------------ Windows


def windows(folder):
    """Its text files as git checks them out on Windows."""
    for f in [*(folder / "vault").rglob("*.md"), *(folder / "knowledge").rglob("*")]:
        if f.is_file():
            f.write_bytes(f.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))


def pages(folder):
    return {f.name: f.read_bytes().replace(b"\r\n", b"\n").decode() for f in (folder / "vault/brain").glob("*.md")}


@pytest.mark.parametrize("which", [("two",), ("one", "two")])
def test_windows_line_endings_change_nothing(one, two, tmp_path, which):
    for name in ("one", "two"):
        shutil.copytree(tmp_path / name, tmp_path / "win" / name)
        if name in which:
            windows(tmp_path / "win" / name)
    merge.merge(str(one), str(two), str(one))
    win = tmp_path / "win/one"
    merge.merge(str(win), str(tmp_path / "win/two"), str(win))
    assert pages(win) == pages(one)
    assert all(text.count("\n---\n") <= 1 for text in pages(win).values())
    merged_ok(win)


def test_an_import_checked_out_on_windows_is_not_edited(tmp_path):
    wiki = make_wiki(tmp_path / "w.wiki", {"Home.md": "Home.\n", "Setup.md": "Old.\n"})
    b = make(tmp_path / "b", "B", {"work": "all"}, {})
    sources.add(project.load(b), str(wiki), node="work")
    structure.refresh(project.load(b))
    windows(b)
    (wiki / "Setup.md").write_text("New.\n")
    git(wiki, "commit", "-qam", "new")
    report = sources.update(project.load(b), "w-wiki")
    assert report.kept_edited == [] and "brain/Setup.md" in report.refreshed
    assert front(b, "brain/Setup.md")["nodes"] == ["work"] and "New." in read(b, "brain/Setup.md")


@pytest.mark.parametrize("end", ["\n", "\r\n"])
def test_update_repairs_pages_given_a_second_header(one, end):
    head = '---\ntitle: Toolkit\nsource: w\nnode: true\npart_of: [software]\nnodes: [materials]\n---\n\nWhat it does.\n'
    rule = "---\ntitle: Rule\nnodes: [software]\n---\n\n---\n\nA line above, not a header.\n\n---\n\nMore.\n"
    (one / "vault/brain/toolkit.md").write_bytes(("---\n\nnode: true\nnodes: [software]\n---\n\n" + head.replace("\n", end)).encode())
    (one / "vault/brain/Rule.md").write_text(rule)
    out = "\n".join(structure.refresh(project.load(one)))
    assert "1 pages had two headers" in out and "vault/brain/toolkit.md" in out
    text = read(one, "brain/toolkit.md")
    got = front(one, "brain/toolkit.md")
    assert text.count("---\n") == 2 and text.count("node: true") == 1 and "What it does." in text
    assert (got["title"], got["source"], got["nodes"], got["link"]) == ("Toolkit", "w", ["software"], ["materials"])
    assert "\n---\n\nA line above, not a header.\n\n---\n" in read(one, "brain/Rule.md")
    assert "two headers" not in "\n".join(structure.refresh(project.load(one)))


def test_turning_mirror_on_brings_in_what_was_kept(tmp_path):
    wiki = make_wiki(tmp_path / "w.wiki", {"Home.md": "Home.\n", "Setup.md": "Old.\n", "Gone.md": "Gone.\n", "Tool.md": "Tool.\n"})
    b = make(tmp_path / "b", "B", {"work": "all"}, {})
    sources.add(project.load(b), str(wiki), node="work")
    structure.refresh(project.load(b))
    for name in ("Setup", "Gone"):
        path = b / f"vault/brain/{name}.md"
        path.write_text(path.read_text() + "\nMine.\n")
    path = b / "vault/brain/Tool.md"
    path.write_text(set_front(path.read_text(), node=True, part_of=["work"], nodes=None))
    (wiki / "Setup.md").write_text("New.\n")
    (wiki / "Tool.md").write_text("New tool.\n")
    (wiki / "Gone.md").unlink()
    git(wiki, "commit", "-qam", "new")
    assert sources.update(project.load(b), "w-wiki").kept_edited == ["brain/Setup.md"]
    assert sources.update(project.load(b), "w-wiki").refreshed == []         # nothing new in the source
    brain = project.load(b)
    brain.source("w-wiki")["mirror"] = True
    brain.save_config()
    report = sources.update(project.load(b), "w-wiki")
    assert report.refreshed == ["brain/Setup.md"] and report.removed == ["brain/Gone.md"]
    assert "New." in read(b, "brain/Setup.md") and "Mine." not in read(b, "brain/Setup.md")
    assert front(b, "brain/Setup.md")["nodes"] == ["work"]
    assert "New tool." not in read(b, "brain/Tool.md")                       # a node's page: the brain's own
    assert "up to date" in "\n".join(sources.update(project.load(b), "w-wiki").lines())


# ------------------------------------------------------------------ pages deleted in the host


@pytest.fixture
def fork(tmp_path):
    """A brain and a copy of it, both with an imported wiki."""
    wiki = make_wiki(tmp_path / "w.wiki", {"Home.md": "Home.\n", "Setup.md": "Setup text.\n", "Use.md": "Use text.\n"})
    a = make(tmp_path / "a", "A", {"work": "all"}, {
        "brain/Own.md": page("Own", "Own words.", nodes=["work"]),
        "brain/Links.md": page("Links", "See [own](brain/Own.md).", nodes=["work"])})
    sources.add(project.load(a), str(wiki), node="work")
    structure.refresh(project.load(a))
    save(a)
    shutil.copytree(a, tmp_path / "b")
    return a, tmp_path / "b"


@pytest.mark.parametrize("committed", [True, False])
def test_pages_deleted_in_the_host_stay_deleted(fork, committed):
    a, b = fork
    windows(b)
    for n in ("Own", "Setup"):
        (a / f"vault/brain/{n}.md").unlink()
    if committed:
        save(a)
    out = "\n".join(merge.merge(str(a), str(b), str(a)))
    assert not (a / "vault/brain/Own.md").exists() and not (a / "vault/brain/Setup.md").exists()
    assert "2 pages were deleted in" in out and "brain/Own.md" in out and "brain/Setup.md" in out


def test_a_deleted_page_that_was_changed_in_the_other_brain_comes(fork):
    a, b = fork
    for n in ("Own", "Setup"):
        (a / f"vault/brain/{n}.md").unlink()
        path = b / f"vault/brain/{n}.md"
        path.write_text(path.read_text().replace("Own words.", "Better words.").replace("Setup text.", "Better text."))
    save(a)
    merge.merge(str(a), str(b), str(a))
    assert "Better words." in read(a, "brain/Own.md") and "Better text." in read(a, "brain/Setup.md")


def test_a_page_renamed_in_the_host_does_not_come_back(fork):
    a, b = fork
    (a / "vault/brain/Setup.md").rename(a / "vault/brain/Installing.md")       # an import, by its front matter
    (a / "vault/brain/Own.md").rename(a / "vault/brain/Ours.md")
    structure.refresh(project.load(a))                                         # follows the second
    save(a)
    (b / "vault/brain/New.md").write_text(page("New", "See [own](brain/Own.md) and [setup](brain/Setup.md).", nodes=["work"]))
    out = "\n".join(merge.merge(str(a), str(b), str(a)))
    assert "were deleted in" not in out
    assert not (a / "vault/brain/Setup.md").exists() and not (a / "vault/brain/Own.md").exists()
    assert "(brain/Ours.md)" in read(a, "brain/New.md") and "(brain/Installing.md)" in read(a, "brain/New.md")
    assert check(project.load(a))[0] == []


# ------------------------------------------------------------------ nodes removed after a merge


def edit_config(root, change):
    brain = project.load(root)
    change(brain.config)
    brain.save_config()


def update(root):
    out = []
    for s in project.load(root).sources():
        out += sources.update(project.load(root), s["id"]).lines()
    return "\n".join(out + structure.refresh(project.load(root)))


@pytest.fixture
def ruled(tmp_path):
    """A brain merged with one whose imported wiki is filed into nodes by `place` and `node`."""
    wiki = make_wiki(tmp_path / "w.wiki", {"Setup.md": "Setup text.\n", "Use.md": "Use text.\n", "Other.md": "Other text.\n"})
    a = make(tmp_path / "a", "A", {"work": "all"}, {})
    b = make(tmp_path / "b", "B", {"junk": "unwanted", "tools": "t"}, {"brain/In.md": page("In", "Inside.", nodes=["junk"])})
    sources.add(project.load(b), str(wiki), node="junk")
    edit_config(b, lambda c: c["sources"][0].update(place={"Setup": "junk/deep", "Use": "tools/one"}))
    structure.refresh(project.load(b))
    for root in (a, b):
        save(root)
    merge.merge(str(a), str(b), str(a))
    save(a)
    return a, b


def remove_junk(a):
    edit_config(a, lambda c: c.update(head_nodes=[n for n in c["head_nodes"] if structure.parse_node(n)["name"] != "junk"]))
    (a / "vault/brain/junk.md").unlink()


def test_a_deleted_node_does_not_come_back(ruled):
    a, b = ruled
    remove_junk(a)
    out = update(a)
    assert "junk" in out and "brain.yml" in out
    for _ in range(3):
        assert not (a / "vault/brain/junk.md").exists()
        source = project.load(a).sources()[0]
        assert source["place"] == {"Setup": "deep", "Use": "tools/one"} and "node" not in source
        assert front(a, "brain/Setup.md")["nodes"] == ["deep"]
        assert "junk" not in str([front(a, f"brain/{n}.md") for n in ("In", "Other", "deep")])
        update(a)
    save(a)
    merge.merge(str(a), str(b), str(a))                      # nor with the next merge
    update(a)
    assert not (a / "vault/brain/junk.md").exists()
    assert "junk" not in [n["name"] for n in structure.head_nodes(project.load(a))]
    assert "junk" not in str(front(a, "brain/In.md"))


def test_a_deleted_node_leaves_its_pages_in_the_node_above(ruled):
    a, _ = ruled
    (a / "vault/brain/one.md").unlink()
    update(a)
    update(a)
    assert not (a / "vault/brain/one.md").exists()
    assert front(a, "brain/Use.md")["nodes"] == ["tools"]


def test_a_node_still_in_head_nodes_says_why_it_is_back(ruled):
    a, _ = ruled
    (a / "vault/brain/junk.md").unlink()
    out = update(a)
    assert (a / "vault/brain/junk.md").exists() and "head_nodes" in out


@pytest.mark.parametrize("retitle", [False, True])
def test_empty_nodes_renamed_together(ruled, retitle):
    a, _ = ruled
    for old, new in (("deep", "deeper"), ("one", "first")):
        path = a / f"vault/brain/{new}.md"
        (a / f"vault/brain/{old}.md").rename(path)
        if retitle:
            path.write_text(set_front(path.read_text(), title=new))
    out = update(a)
    if retitle:                                               # nothing tells which is which
        assert "deep" in out and "one at a time" in out
        assert front(a, "brain/Setup.md")["nodes"] == ["deep"] and front(a, "brain/Use.md")["nodes"] == ["one"]
    else:
        assert not (a / "vault/brain/deep.md").exists() and not (a / "vault/brain/one.md").exists()
        assert front(a, "brain/Setup.md")["nodes"] == ["deeper"] and front(a, "brain/Use.md")["nodes"] == ["first"]
