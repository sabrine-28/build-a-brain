"""`brain site --serve` follows changes of nodes while it runs."""
import json
import threading
import time

import pytest

from brain import project, site
from test_merge import make, page


@pytest.fixture
def served(tmp_path, monkeypatch):
    monkeypatch.setattr(site, "_cache_root", lambda: tmp_path / "cache")
    root = make(tmp_path / "a", "A", {"materials": "m", "theory": "t"}, {
        "brain/Iron.md": page("Iron", "i", node=True, nodes=["materials"]),
        "brain/Test.md": page("Test", "t", nodes=["materials"])})
    return root, site.prepare(project.load(root), site.template())


def data(dest):
    return json.loads((dest / "kb-explorer.json").read_text())


def test_only_a_change_of_nodes_builds_again(served):
    root, dest = served
    layout = dest / "quartz.layout.ts"
    before = layout.stat().st_mtime_ns
    assert not site.refresh_data(project.load(root), dest)
    path = root / "vault/brain/Test.md"
    path.write_text(path.read_text() + "\nMore text.\n")
    assert not site.refresh_data(project.load(root), dest) and layout.stat().st_mtime_ns == before
    text = layout.read_text()
    path.write_text(page("Test", "t", nodes=["Iron"]))
    assert site.refresh_data(project.load(root), dest)
    assert layout.stat().st_mtime_ns == before       # no full build: the pages are only written again
    assert data(dest)["flat"]["pages"]["brain/Test"]["nodes"] == ["Iron"] and layout.read_text() == text


def test_follows_renames_and_brain_yml_and_survives_a_mistake(served, monkeypatch, capsys):
    root, dest = served
    monkeypatch.setattr(site, "_answers", lambda port: True)
    stop = threading.Event()
    thread = threading.Thread(target=site._follow, args=(project.load(root), dest, 0, stop, 0.03))
    thread.start()

    def until(check):
        for _ in range(200):
            time.sleep(0.03)
            try:
                if check():
                    return True
            except ValueError:      # being written
                pass
        return False
    try:
        (root / "vault/brain/Iron.md").rename(root / "vault/brain/Iron-2.md")
        assert until(lambda: data(dest)["flat"]["pages"].get("brain/Iron-2", {}).get("node") == "Iron-2")
        yml = root / "brain.yml"
        good = yml.read_text()
        yml.write_text("head_nodes: [")
        time.sleep(0.4)
        assert thread.is_alive() and data(dest)["flat"]["heads"] == ["materials", "theory"]
        yml.write_text(good)
        brain = project.load(root)
        brain.config["head_nodes"] = brain.config["head_nodes"][:1]
        brain.save_config()
        assert until(lambda: data(dest)["flat"]["heads"] == ["materials"])
    finally:
        stop.set()
        thread.join(5)
    assert not thread.is_alive()


def test_a_change_of_head_nodes_is_a_full_build(served):
    root, dest = served
    layout = dest / "quartz.layout.ts"
    before = layout.stat().st_mtime_ns
    brain = project.load(root)
    brain.config["head_nodes"] = brain.config["head_nodes"][:1]
    brain.save_config()
    assert site.refresh_data(project.load(root), dest) and layout.stat().st_mtime_ns != before
    assert not list(dest.glob("*.tmp"))
