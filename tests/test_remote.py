"""Sharing AiiDA results without a clone: brain connect aiida --repo, brain push-results."""

import json
import socket

import pytest

from brain import project, remote, site
from brain.init import init
from brain.project import BrainError
from conftest import git


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("BUILD_A_BRAIN_CONFIG", str(tmp_path / "settings" / "config.yml"))
    for k, v in (("GIT_AUTHOR_NAME", "Ada"), ("GIT_AUTHOR_EMAIL", "ada@example.com"),
                 ("GIT_COMMITTER_NAME", "Ada"), ("GIT_COMMITTER_EMAIL", "ada@example.com")):
        monkeypatch.setenv(k, v)


@pytest.fixture
def shared(tmp_path):
    """A brain on a 'server' (a bare repository), with a big folder people do not need."""
    bare = tmp_path / "server" / "brain.git"
    bare.parent.mkdir()
    git(bare.parent, "init", "-q", "--bare", "-b", "main", bare.name)
    init(tmp_path / "local", remote=str(bare))
    wiki = tmp_path / "local" / "vault" / "wiki"
    wiki.mkdir()
    (wiki / "Page.md").write_text("A wiki page.\n")
    git(tmp_path / "local", "add", "-A")
    git(tmp_path / "local", "commit", "-q", "-m", "wiki")
    git(tmp_path / "local", "push", "-q", "origin", "main")
    return str(bare)


def collector(pk):
    return lambda settings, share: {"user": settings["user"], "generated": "2026-12-01T00:00:00+00:00",
                                    "source": {"profile": settings["profile"]},
                                    "processes": [{"pk": pk, "label": "run", "status": "finished"}]}


def on_server(url, tmp_path, name):
    out = tmp_path / name
    git(tmp_path, "clone", "-q", url, name)
    return out


def test_connect_with_repo_pushes_connection_and_results(tmp_path, shared, monkeypatch):
    monkeypatch.setenv("BUILD_A_BRAIN_CACHE", str(tmp_path / "cache-ada"))
    lines = remote.connect(shared, profile="p", user="Ada Lovelace", share=["runs"], machine="ws1",
                           collect=collector(1))
    assert any("shared with" in line for line in lines)
    copy = remote.cache_dir(shared)
    assert (copy / "brain.yml").is_file() and not (copy / "vault" / "wiki").exists()   # sparse
    server = on_server(shared, tmp_path, "check")
    b = project.load(server)
    assert b.connection("aiida-ada-lovelace")["machine"] == "ws1"
    data = json.loads((server / "vault" / "database" / "aiida" / "ada-lovelace.json").read_text())
    assert data["processes"][0]["pk"] == 1
    assert not (server / "vault" / "database" / "aiida" / "index.json").exists()   # brain site writes it


def test_push_results_refreshes_this_machine(tmp_path, shared, monkeypatch):
    monkeypatch.setenv("BUILD_A_BRAIN_CACHE", str(tmp_path / "cache-ada"))
    host = socket.gethostname()
    remote.connect(shared, profile="p", user="Ada", share=["runs"], collect=collector(1))
    assert remote.push_results(shared, collect=collector(1))[-1] == "nothing new to share"
    assert remote.push_results(shared, collect=collector(2))[-1].startswith("shared with")
    server = on_server(shared, tmp_path, "check")
    assert json.loads((server / "vault/database/aiida/ada.json").read_text())["processes"][0]["pk"] == 2
    assert project.load(server).connection("aiida-ada")["machine"] == host


def test_two_people_share_results_without_conflicts(tmp_path, shared, monkeypatch):
    monkeypatch.setenv("BUILD_A_BRAIN_CACHE", str(tmp_path / "cache-ada"))
    remote.connect(shared, profile="p", user="Ada", share=["runs"], machine="ws1", collect=collector(1))
    monkeypatch.setenv("BUILD_A_BRAIN_CACHE", str(tmp_path / "cache-grace"))
    remote.connect(shared, profile="q", user="Grace", share=["runs"], machine="ws2", collect=collector(5))
    monkeypatch.setenv("BUILD_A_BRAIN_CACHE", str(tmp_path / "cache-ada"))
    remote.push_results(shared, ids=["aiida-ada"], collect=collector(3))   # Ada's copy is behind
    server = on_server(shared, tmp_path, "check")
    folder = server / "vault" / "database" / "aiida"
    assert sorted(p.name for p in folder.glob("*.json")) == ["ada.json", "grace.json"]
    assert {c["id"] for c in project.load(server).connections()} == {"aiida-ada", "aiida-grace"}


def test_push_results_needs_a_connection_for_this_machine(tmp_path, shared, monkeypatch):
    monkeypatch.setenv("BUILD_A_BRAIN_CACHE", str(tmp_path / "cache"))
    with pytest.raises(BrainError, match="no AiiDA connection for this machine"):
        remote.push_results(shared, collect=collector(1))


def test_repo_that_is_not_a_brain(tmp_path, monkeypatch):
    monkeypatch.setenv("BUILD_A_BRAIN_CACHE", str(tmp_path / "cache"))
    with pytest.raises(BrainError, match="could not reach"):
        remote.connect(str(tmp_path / "nowhere.git"), profile="p", user="Ada", share=["g"])


def test_site_writes_the_datasets_list_and_untracks_an_older_committed_copy(tmp_path):
    init(tmp_path / "b")
    b = project.load(tmp_path / "b")
    folder = b.vault / "database" / "aiida"
    folder.mkdir(parents=True)
    (folder / "ada.json").write_text("{}")
    (folder / "index.json").write_text('{"files": []}')
    git(b.root, "add", "-A")
    git(b.root, "commit", "-q", "-m", "an older brain committed the list")
    site._datasets_manifest(b)
    assert json.loads((folder / "index.json").read_text()) == {"files": ["ada.json"]}
    # left on disk (so Quartz's build can still copy it in), but no longer tracked
    tracked = project.git(b.root, "ls-files", "vault/database/aiida").stdout.split()
    assert tracked == ["vault/database/aiida/ada.json"]
    # and not added to .gitignore: that would also hide it from Quartz's build
    assert "vault/database/aiida/index.json" not in (b.root / ".gitignore").read_text().splitlines()


def test_a_brain_that_ignored_the_datasets_list_gets_it_back_on_the_site(tmp_path):
    init(tmp_path / "b")
    b = project.load(tmp_path / "b")
    ignore = b.root / ".gitignore"
    rel = "vault/database/aiida/index.json"
    ignore.write_text(ignore.read_text() + f"{site.MANIFEST_NOTE}\n{rel}\n")   # an older build's line
    folder = b.vault / "database" / "aiida"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "ada.json").write_text("{}")
    site._datasets_manifest(b)
    assert rel not in ignore.read_text() and site.MANIFEST_NOTE not in ignore.read_text()
    assert rel in (b.root / ".git" / "info" / "exclude").read_text().splitlines()
    status = project.git(b.root, "status", "--porcelain", "--untracked-files=all").stdout
    assert "index.json" not in status                     # git leaves it alone
    site._datasets_manifest(b)                            # a second build changes nothing
    assert (b.root / ".git" / "info" / "exclude").read_text().splitlines().count(rel) == 1


def test_connect_remembers_and_push_results_needs_no_repo(tmp_path, shared, monkeypatch):
    from brain import settings
    monkeypatch.setenv("BUILD_A_BRAIN_CACHE", str(tmp_path / "cache-ada"))
    remote.connect(shared, profile="p", user="Ada", share=["runs"], machine="container-1234",
                   collect=collector(1))
    assert settings.results() == [{"repo": shared, "id": "aiida-ada"}]
    # Like `dftflow run` after submitting: share the new group and push, with no --repo or --id
    # (the container's host name no longer matches, the remembered id does).
    lines = remote.push_remembered(collect=collector(2), add_share=["new_batch"])
    assert any("now sharing group new_batch" in line for line in lines)
    assert any("shared with" in line for line in lines)
    server = on_server(shared, tmp_path, "check")
    assert project.load(server).connection("aiida-ada")["share"] == ["group:runs", "group:new_batch"]
    # A group already covered by a pattern is not added again.
    b_lines = remote.push_remembered(collect=collector(2), add_share=["runs"])
    assert not any("now sharing" in line for line in b_lines)


def test_push_remembered_without_connections(tmp_path, monkeypatch):
    with pytest.raises(BrainError, match="no brain yet"):
        remote.push_remembered(collect=collector(1))


def no_aiida(settings, share):
    raise AssertionError("configure must not export results")


def test_configure_saves_the_brain_without_groups_and_dftflow_push_works(tmp_path, shared, monkeypatch):
    from brain import settings
    monkeypatch.setenv("BUILD_A_BRAIN_CACHE", str(tmp_path / "cache-ada"))
    lines = remote.connect(shared, profile="p", user="Ada", share=[], configure=True, collect=no_aiida)
    assert any("nothing shared yet" in line for line in lines)
    assert settings.results() == [{"repo": shared, "id": "aiida-ada"}]
    server = on_server(shared, tmp_path, "check")
    assert project.load(server).connection("aiida-ada")["share"] == []
    assert not (server / "vault/database/aiida/ada.json").exists()
    # Nothing shared yet: a plain push-results (cron) writes nothing.
    assert remote.push_remembered(collect=no_aiida)[-1].endswith("nothing new to share")
    # Like `dftflow run`: the first group is added and the results pushed.
    lines = remote.push_remembered(collect=collector(7), add_share=["batch1"])
    assert any("now sharing group batch1" in line for line in lines)
    server = on_server(shared, tmp_path, "check2")
    assert project.load(server).connection("aiida-ada")["share"] == ["group:batch1"]
    assert json.loads((server / "vault/database/aiida/ada.json").read_text())["processes"][0]["pk"] == 7


def test_configure_another_brain_adds_it_and_reconfiguring_keeps_groups(tmp_path, shared, monkeypatch):
    from brain import settings
    monkeypatch.setenv("BUILD_A_BRAIN_CACHE", str(tmp_path / "cache-ada"))
    other = tmp_path / "server" / "other.git"
    git(other.parent, "init", "-q", "--bare", "-b", "main", other.name)
    init(tmp_path / "local2", remote=str(other))
    git(tmp_path / "local2", "push", "-q", "origin", "main")
    remote.connect(shared, profile="p", user="Ada", share=["runs"], collect=collector(1))
    remote.connect(str(other), profile="p", user="Ada", share=[], configure=True, collect=no_aiida)
    assert settings.results() == [{"repo": shared, "id": "aiida-ada"}, {"repo": str(other), "id": "aiida-ada"}]
    # Configuring the first brain again (no --share) keeps the groups it already shares.
    remote.connect(shared, profile="p2", user="Ada", share=[], configure=True, collect=no_aiida)
    conn = project.load(on_server(shared, tmp_path, "check")).connection("aiida-ada")
    assert conn["share"] == ["group:runs"] and conn["profile"] == "p2"
    lines = remote.push_remembered(collect=collector(2), add_share=["b2"])
    assert sum("shared with" in line for line in lines) == 2


def test_connect_cli_share_is_optional():
    from brain.cli import build_parser
    args = build_parser().parse_args(["connect", "aiida", "--profile", "p", "--user", "Ada",
                                      "--repo", "x", "--configure"])
    assert args.group == [] and args.dir == [] and args.configure


def test_connect_prints_the_cron_line(tmp_path, shared, monkeypatch):
    monkeypatch.setenv("BUILD_A_BRAIN_CACHE", str(tmp_path / "cache-ada"))
    monkeypatch.setattr(remote, "in_container", lambda: False)
    lines = remote.connect(shared, profile="p", user="Ada", share=[], configure=True, collect=no_aiida)
    assert any(line.strip().startswith("*/5 * * * *") and "push-results" in line for line in lines)
    assert not any("docker exec" in line for line in lines)


def test_cron_line_in_a_container_runs_docker_exec_on_the_host(monkeypatch):
    monkeypatch.setattr(remote, "in_container", lambda: True)
    monkeypatch.setattr(remote.socket, "gethostname", lambda: "abc123")
    lines = remote.cron_hint("https://gitlab.example.com/g/brain.git")
    assert any("docker exec abc123 bash -lc" in line for line in lines)
    assert any("HOST" in line for line in lines) and any("SSH" in line for line in lines)
    assert not any("SSH" in line for line in remote.cron_hint("git@gitlab.example.com:g/brain.git"))


# ------------------------------------------------------------------ sharing by folder


DFT = "dftflow.brain_export:collect"


def test_connect_and_push_results_share_folders(tmp_path, shared, monkeypatch):
    """--dir shares runs by the folder they were submitted from, next to --group; the export
    comes from the workflow tool installed here, with nothing to name."""
    monkeypatch.setenv("BUILD_A_BRAIN_CACHE", str(tmp_path / "cache-ada"))
    monkeypatch.setattr(remote.connections, "installed_exporters", lambda: {"dftflow": DFT})
    seen = []

    def collect(settings, share):
        seen.append(list(share))
        return collector(3)(settings, share)
    materials = tmp_path / "work" / "FePt"
    remote.connect(shared, profile="p", user="Ada", groups=["g1"], dirs=[str(materials)], collect=collect)
    conn = project.load(on_server(shared, tmp_path, "c1")).connection("aiida-ada")
    assert conn["share"] == ["group:g1", f"dir:{materials.resolve()}"]
    assert "exporter" not in conn                 # found where the results are written, not stored
    # Runs that already exist in another folder: the same flags on push-results.
    other = tmp_path / "work" / "CoPt"
    lines = remote.push_remembered(collect=collect, dirs=[str(other), str(materials / "mp-1")],
                                   groups=["g1"])
    assert any(f"now sharing folder {other.resolve()}" in line for line in lines)
    assert not any("mp-1" in line or "group g1" in line for line in lines)   # already covered
    assert seen[-1] == ["group:g1", f"dir:{materials.resolve()}", f"dir:{other.resolve()}"]


def test_dftflow_run_passes_folders_as_targets(tmp_path, shared, monkeypatch):
    monkeypatch.setenv("BUILD_A_BRAIN_CACHE", str(tmp_path / "cache-ada"))
    monkeypatch.setattr(remote.connections, "installed_exporters", lambda: {"dftflow": DFT})
    remote.connect(shared, profile="p", user="Ada", configure=True, collect=no_aiida)
    folder = tmp_path / "mats"
    remote.push_remembered(collect=collector(1), add_share=["batch1", f"dir:{folder}"])
    conn = project.load(on_server(shared, tmp_path, "c")).connection("aiida-ada")
    assert conn["share"] == ["group:batch1", f"dir:{folder.resolve()}"]


def test_folder_without_a_folder_export_is_refused(tmp_path, shared, monkeypatch):
    monkeypatch.setenv("BUILD_A_BRAIN_CACHE", str(tmp_path / "cache-ada"))
    monkeypatch.setattr(remote.connections, "installed_exporters", lambda: {})
    with pytest.raises(BrainError, match="sharing a folder .* needs the export"):
        remote.connect(shared, profile="p", user="Ada", dirs=[str(tmp_path)], collect=collector(1))
    remote.connect(shared, profile="p", user="Ada", configure=True, collect=no_aiida)
    lines = remote.push_remembered(collect=collector(1), dirs=[str(tmp_path)])
    assert "ERROR" in lines[0] and "needs the export" in lines[0]


def test_several_exports_must_be_picked(monkeypatch):
    monkeypatch.setattr(remote.connections, "installed_exporters", lambda: {"a": "a:collect", "b": "b:collect"})
    with pytest.raises(BrainError, match="several tools"):
        remote.connections.exporter_name(None)
    assert remote.connections.exporter_name("mine:collect") == "mine:collect"


def test_paths_given_to_share_are_folders(tmp_path):
    t = remote.connections.targets_from(share=["runs", str(tmp_path), "dir:./x", "custom:abc"])
    assert t[0] == "group:runs" and t[1] == f"dir:{tmp_path.resolve()}"
    assert t[2].startswith("dir:") and t[2].endswith("x") and t[3] == "custom:abc"


def test_cli_group_and_dir_flags():
    from brain.cli import build_parser
    args = build_parser().parse_args(["push-results", "--group", "g1", "g2", "--directory", "/w/a",
                                      "--dir", "/w/b"])
    assert args.group == ["g1", "g2"] and args.dir == ["/w/a", "/w/b"]
    args = build_parser().parse_args(["connect", "aiida", "--profile", "p", "--user", "Ada",
                                      "--dir", "/w/a", "--group", "g"])
    assert args.dir == ["/w/a"] and args.group == ["g"]
    for gone in (["connect", "aiida", "--profile", "p", "--user", "A", "--share", "g"],
                 ["connect", "aiida", "--profile", "p", "--user", "A", "--exporter", "m:f"],
                 ["push-results", "--add-group", "g"]):
        with pytest.raises(SystemExit):
            build_parser().parse_args(gone)
