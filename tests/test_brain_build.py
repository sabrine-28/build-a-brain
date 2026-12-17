"""brain build (recipes, one-step brains), personal settings, and the new source kinds."""

from pathlib import Path

import pytest
import yaml

from brain import build, project, settings, sources
from brain.cli import main
from brain.pages import split_front_matter
from brain.project import BrainError
from conftest import URL, WIKI, git
from test_brain import make_wiki


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    for k, v in (("GIT_AUTHOR_NAME", "Ada"), ("GIT_AUTHOR_EMAIL", "ada@example.com"),
                 ("GIT_COMMITTER_NAME", "Ada"), ("GIT_COMMITTER_EMAIL", "ada@example.com")):
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("BUILD_A_BRAIN_CONFIG", str(tmp_path / "settings" / "config.yml"))
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def wiki(tmp_path):
    return make_wiki(tmp_path / "proj.wiki", WIKI)


@pytest.fixture
def app_repo(tmp_path):
    """A code repository with docs/: README, a page, a PDF, and code that is not imported."""
    repo = tmp_path / "my-tool"
    files = {"docs/README.md": "my-tool docs. See [Guide](usage.md).\n", "docs/usage.md": "Usage.\n",
             "docs/guide.pdf": "%PDF-1.4", "docs/run.py": "print('x')\n", "src/main.py": "x = 1\n"}
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text, encoding="utf-8")
    git(repo, "init", "-q", "-b", "main")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    return repo


# ------------------------------------------------------------------ new source kinds


def test_add_repository_subfolder(tmp_path, app_repo):
    from brain.init import init
    init(tmp_path / "b")
    b = project.load(tmp_path / "b")
    sources.add(b, str(app_repo), folder="applications/my-tool", label="my-tool", path="docs")
    v = tmp_path / "b" / "vault" / "applications" / "my-tool"
    assert "title: my-tool" in (v / "index.md").read_text()            # README is the folder page
    assert "](applications/my-tool/usage.md)" in (v / "index.md").read_text()
    assert (v / "guide.pdf").is_file()                                 # documents kept
    assert not (v / "run.py").exists() and not (v / "main.py").exists()  # code is not
    assert project.load(tmp_path / "b").source("my-tool")["path"] == "docs"


def test_add_single_file_gets_a_folder_page(tmp_path):
    from brain.init import init
    init(tmp_path / "b")
    pdf = tmp_path / "Paper one.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    sources.add(project.load(tmp_path / "b"), str(pdf))
    v = tmp_path / "b" / "vault" / "Paper-one"
    assert (v / "Paper one.pdf").is_file()
    page = (v / "index.md").read_text()
    assert "[Paper one.pdf](<Paper-one/Paper one.pdf>)" in page


# ------------------------------------------------------------------ settings


def test_settings_set_and_show(tmp_path):
    assert settings.load() == {}
    settings.set_value("gitlab", "https://gitlab.example.com/")
    settings.set_value("group", "team")
    assert settings.load() == {"gitlab": "https://gitlab.example.com", "group": "team"}
    assert build.remote_for({"name": "b"}) == "https://gitlab.example.com/team/b.git"
    assert build.remote_for({"name": "b", "gitlab_group": "other"}) == "https://gitlab.example.com/other/b.git"
    with pytest.raises(BrainError, match="unknown setting"):
        settings.set_value("token", "x")


# ------------------------------------------------------------------ recipes


def test_command_line_adds_to_and_overrides_the_recipe(tmp_path, wiki, app_repo):
    (tmp_path / "r.yml").write_text(yaml.safe_dump({"name": "a", "title": "A", "sources": [{"url": "proj.wiki"}]}))
    recipe, base = build.load_recipe(str(tmp_path / "r.yml"))
    merged = build.merge(recipe, name="b", repos=[str(app_repo)])
    r = build.resolve(merged, base)
    assert r["name"] == "b" and r["title"] == "A"
    assert [s["folder"] for s in r["sources"]] == ["proj", "my-tool"]
    assert r["sources"][0]["url"] == str(wiki.resolve())                 # relative to the recipe



def test_recipe_connections_are_refused(tmp_path):
    with pytest.raises(BrainError, match="brain connect aiida --repo"):
        build.resolve({"name": "b", "connections": [{"kind": "aiida", "profile": "p"}]}, tmp_path)


def test_recipe_needs_a_name_and_distinct_folders(tmp_path, wiki):
    with pytest.raises(BrainError, match="needs a name"):
        build.resolve({"sources": []}, tmp_path)
    with pytest.raises(BrainError, match="two sources go into"):
        build.resolve({"name": "b", "sources": [str(wiki), {"url": str(wiki), "id": "x"}]}, tmp_path)


def test_dry_run_creates_nothing(tmp_path, wiki):
    lines = build.build({"name": "b", "sources": [str(wiki)]}, tmp_path, dry_run=True)
    assert any("vault/proj/" in line for line in lines)
    assert not (tmp_path / "b").exists()


# ------------------------------------------------------------------ building


def test_build_everything_locally(tmp_path, wiki, app_repo):
    pdf = tmp_path / "notes.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    recipe = build.merge({"name": "team-brain", "title": "Team brain",
                          "sources": [{"url": str(wiki), "folder": "team-wiki", "label": "Team wiki", "wiki_urls": [URL]}],
                          "applications": [{"url": str(app_repo), "path": "docs"}]},
                         files=[str(pdf)])
    lines = build.build(recipe, tmp_path, push=False)
    root = tmp_path / "team-brain"
    b = project.load(root)
    assert b.title == "Team brain"
    assert [s["folder"] for s in b.sources()] == ["team-wiki", "files/notes", "applications/my-tool"]
    assert (root / "vault" / "team-wiki" / "Guides" / "Getting-started.md").is_file()
    assert (root / "vault" / "applications" / "my-tool" / "usage.md").is_file()
    assert "[my-tool](applications/my-tool/index.md)" in (root / "vault" / "applications" / "index.md").read_text()
    home = (root / "vault" / "index.md").read_text()
    assert "[Team wiki](team-wiki/index.md)" in home and "[Applications](applications/index.md)" in home
    assert "[Database](database/index.md)" in home
    assert not (root / ".gitlab-ci.yml").exists()                     # no site given
    assert project.git(root, "status", "--porcelain").stdout == ""      # all committed
    assert any("Local only" in line for line in lines)


def test_build_pushes_to_a_new_repository(tmp_path, wiki):
    remote_root = tmp_path / "gitlab"
    (remote_root / "team").mkdir(parents=True)
    git(remote_root / "team", "init", "-q", "--bare", "b.git")   # GitLab makes this on the first push
    settings.set_value("gitlab", remote_root.as_uri())
    settings.set_value("group", "team")
    lines = build.build({"name": "b", "sources": [str(wiki)], "site": "https://team.pages.example.com/b"}, tmp_path)
    assert any(line.startswith("Created ") for line in lines)
    assert any("brain runner" in line for line in lines)   # how to publish, for --site
    assert project.git(remote_root / "team" / "b.git", "rev-parse", "main").returncode == 0
    root = tmp_path / "b"
    assert project.load(root).config["base_url"] == "team.pages.example.com/b"
    ci = (root / ".gitlab-ci.yml").read_text()
    assert "$BRAIN site" in ci and "BUILD_A_BRAIN:" in ci and "@" not in ci.split("BUILD_A_BRAIN:")[1].split("git+https://")[-1].split("/")[0]
    # A second build to the same address is refused: it has commits now.
    with pytest.raises(BrainError, match="already exists and has commits"):
        build.build({"name": "b"}, tmp_path, folder=tmp_path / "again")


def test_failed_build_leaves_nothing(tmp_path):
    with pytest.raises(BrainError):
        build.build({"name": "b", "sources": ["https://example.invalid/none.wiki.git"]}, tmp_path, push=False)
    assert not (tmp_path / "b").exists()


def test_cli_example_and_build(tmp_path, wiki, capsys):
    assert main(["build", "--example"]) == 0
    example = yaml.safe_load(capsys.readouterr().out)
    assert example["name"] and example["applications"][0]["label"] == "My tool"
    assert main(["build", "cli-brain", "--repo", str(wiki), "--no-push"]) == 0
    assert (tmp_path / "cli-brain" / "vault" / "proj" / "index.md").is_file()


def test_site_ci_writes_the_ci_file_and_shows_runner_steps(tmp_path, capsys):
    from brain.init import init
    init(tmp_path / "b", remote="https://gitlab.example.com/team/b.git")
    assert main(["--root", str(tmp_path / "b"), "site", "--ci", "https://team.pages.example.com/b"]) == 0
    out = capsys.readouterr().out
    assert "https://gitlab.example.com/team/b/-/settings/ci_cd" in out and "brain runner" in out
    ci = (tmp_path / "b" / ".gitlab-ci.yml").read_text()
    assert "command -v brain" in ci and "$BRAIN site" in ci
    assert project.load(tmp_path / "b").config["base_url"] == "team.pages.example.com/b"


def test_application_defaults_to_its_docs_folder(tmp_path, app_repo):
    build.build(build.merge({"name": "b"}, applications=[str(app_repo)]), tmp_path, push=False)
    v = tmp_path / "b" / "vault" / "applications" / "my-tool"
    assert "my-tool docs" in (v / "index.md").read_text()    # docs/README.md is the page
    assert not (v / "src").exists() and not (v / "docs").exists()
    assert project.load(tmp_path / "b").source("my-tool")["path"] == "docs"
    # path: . takes the whole repository
    build.build({"name": "c", "applications": [{"url": str(app_repo), "path": "."}]}, tmp_path, push=False)
    assert (tmp_path / "c" / "vault" / "applications" / "my-tool" / "docs" / "usage.md").is_file()


def test_recipe_exclude(tmp_path, wiki):
    build.build({"name": "b", "sources": [{"url": str(wiki), "exclude": ["Scratch", "Notes/"]}]},
                tmp_path, push=False)
    v = tmp_path / "b" / "vault" / "proj"
    assert (v / "index.md").is_file() and not (v / "Scratch.md").exists() and not (v / "Notes").exists()


def test_runner_writes_ci_file_and_setup_script(tmp_path, capsys):
    import shutil
    import subprocess
    from brain import runner
    from brain.init import init
    init(tmp_path / "b", remote="git@gitlab.example.com:team/b.git")
    with pytest.raises(BrainError, match="must be one of"):
        runner.setup(project.load(tmp_path / "b"), executor="kubernetes")
    assert main(["--root", str(tmp_path / "b"), "runner"]) == 0
    out = capsys.readouterr().out
    assert "https://gitlab.example.com/team/b/-/settings/ci_cd" in out and "New project runner" in out
    assert "written now" in out and (tmp_path / "b" / ".gitlab-ci.yml").is_file()
    script = tmp_path / "b" / ".brain" / "setup-runner.sh"
    text = script.read_text()
    assert 'GITLAB="https://gitlab.example.com"' in text and 'EXECUTOR="${EXECUTOR:-docker}"' in text
    assert "read -rsp" in text and "--tls-ca-file" in text
    bash = shutil.which("bash")
    if bash:
        assert subprocess.run([bash, "-n", str(script)], capture_output=True).returncode == 0
    # A second run keeps the CI file, and a shell runner asks for brain and node instead of Docker.
    main(["--root", str(tmp_path / "b"), "runner", "--executor", "shell"])
    assert "is there" in capsys.readouterr().out
    assert 'EXECUTOR="${EXECUTOR:-shell}"' in script.read_text()


def test_runner_needs_a_remote(tmp_path):
    from brain import runner
    from brain.init import init
    init(tmp_path / "b")
    with pytest.raises(BrainError, match="no GitLab project yet"):
        runner.setup(project.load(tmp_path / "b"))


def test_runner_works_out_or_takes_the_site_address(tmp_path, capsys):
    from brain.init import init
    init(tmp_path / "b", remote="https://gitlab.example.com/Team/my-brain.git")
    root = ["--root", str(tmp_path / "b")]
    main(root + ["runner"])
    assert "Deploy -> Pages after the first build" in capsys.readouterr().out
    settings.set_value("pages", "pages.example.com")
    main(root + ["runner"])
    assert "Site address: https://team.pages.example.com/my-brain/" in capsys.readouterr().out
    assert project.load(tmp_path / "b").config["base_url"] == "team.pages.example.com/my-brain"
    main(root + ["runner", "--site", "https://brain.example.org/"])
    assert "Site address: https://brain.example.org/" in capsys.readouterr().out
    assert project.load(tmp_path / "b").config["base_url"] == "brain.example.org"


def test_build_a_head_node_brain_from_a_recipe(tmp_path, wiki, app_repo):
    recipe = {
        "name": "b", "title": "My brain",
        "head_nodes": [{"name": "workflows", "description": "how we work"},
                       {"name": "software", "description": "codes we use"}],
        "sources": [{"url": str(wiki), "id": "proj-wiki", "place": {"Guides/": "nodes/workflows/guides"}},
                    {"url": str(app_repo), "path": "docs", "node": "software", "mirror": True}],
    }
    build.build(recipe, tmp_path, push=False)
    root, v = tmp_path / "b", tmp_path / "b" / "vault"
    b = project.load(root)

    def front(p):
        return split_front_matter((v / p).read_text(encoding="utf-8"))[0]
    assert b.config["layout"] == "flat"
    assert [n["name"] for n in b.config["head_nodes"]] == ["workflows", "software"]
    assert front("brain/workflows.md")["node"] is True
    assert front("brain/Getting-started.md")["nodes"] == ["guides"]                  # place rule
    assert front("brain/guides.md") == {"title": "guides", "node": True, "part_of": ["workflows"]}
    assert "nodes" not in front("brain/proj - Software.md")                            # no rule: loose
    assert front("brain/usage.md")["nodes"] == ["software"]                          # node
    assert not (v / "nodes").exists() and not (v / "inbox").exists()
    tool = next(s for s in b.sources() if s["url"] == str(app_repo))
    assert tool["node"] == "software" and tool["mirror"] is True
    assert b.source("proj-wiki")["place"] == {"Guides/": "nodes/workflows/guides"}
    assert (v / "contents" / "index.md").is_file() and (v / "database" / "index.md").is_file()
    assert "vault/brain/" in (root / "AGENTS.md").read_text()
    assert "Pages to place" not in (root / "knowledge" / "tasks.md").read_text()
    assert project.git(root, "status", "--porcelain").stdout.strip() == ""   # all committed


def test_recipe_node_must_be_a_head_node(tmp_path, wiki):
    with pytest.raises(BrainError, match="not one of the recipe's head_nodes"):
        build.build({"name": "b", "head_nodes": ["software: codes"],
                     "sources": [{"url": str(wiki), "node": "materials"}]}, tmp_path, push=False)
