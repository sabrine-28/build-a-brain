"""`brain site --theme`: an Obsidian theme, converted by @quartz-themes/core at build time."""

import subprocess

import pytest

from brain import project, site
from brain.cli import main
from test_brain import brain_dir, wiki  # noqa: F401  (fixtures)


def test_theme_is_saved_in_brain_yml_and_can_be_removed(brain_dir, capsys):
    assert main(["--root", str(brain_dir), "site", "--theme", "Pink Muted Rose"]) == 0
    assert "theme: Pink Muted Rose" in capsys.readouterr().out
    assert site.theme_spec(project.load(brain_dir)) == "Pink Muted Rose"
    assert "theme: Pink Muted Rose" in (brain_dir / "brain.yml").read_text(encoding="utf-8")
    assert main(["--root", str(brain_dir), "site", "--theme", "none"]) == 0
    assert site.theme_spec(project.load(brain_dir)) is None
    assert "\ntheme:" not in (brain_dir / "brain.yml").read_text(encoding="utf-8")


def test_theme_and_custom_scss_can_be_given_together(brain_dir, tmp_path):
    css = tmp_path / "mine.scss"
    css.write_text("// mine\n")
    assert main(["--root", str(brain_dir), "site", "--theme", "Minimal", "--customize", str(css)]) == 0
    assert site.theme_spec(project.load(brain_dir)) == "Minimal"
    assert (brain_dir / "site" / "custom.scss").read_text() == "// mine\n"


@pytest.mark.parametrize("value", [None, "", "none", "off", False])
def test_no_theme(brain_dir, value):
    b = project.load(brain_dir)
    b.config["theme"] = value
    assert site.theme_spec(b) is None


def test_theme_given_as_a_path_is_resolved_against_the_brain(brain_dir):
    (brain_dir / "my-theme.css").write_text(".x { color: red }")
    b = project.load(brain_dir)
    b.config["theme"] = "./my-theme.css"
    assert site.theme_spec(b) == str((brain_dir / "my-theme.css").resolve())
    b.config["theme"] = "kepano/obsidian-minimal"        # a repository, not a path
    assert site.theme_spec(b) == "kepano/obsidian-minimal"


def test_use_theme_runs_the_converter_and_leaves_quartz_base_to_the_layered_build(brain_dir, tmp_path, monkeypatch):
    core = tmp_path / "core"
    monkeypatch.setattr(site, "_theme_package", lambda: core)
    monkeypatch.setenv("BUILD_A_BRAIN_CACHE", str(tmp_path / "cache"))
    b = project.load(brain_dir)
    b.config["theme"] = "Pink Muted Rose"
    dest = tmp_path / "build"
    (dest / "quartz" / "styles").mkdir(parents=True)
    custom = dest / "quartz" / "styles" / "custom.scss"
    custom.write_text('@use "./base.scss";\n:root { --secondary: #c0392b; }\n')
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        (dest / site.THEME_CSS).write_text("@layer obsidian { body { color: pink } }")
        return subprocess.CompletedProcess(cmd, 0, stdout='noise\n{"name": "Pink Muted Rose", "version": "1.0.0", "modes": null}\n', stderr="")

    monkeypatch.setattr(site.subprocess, "run", fake_run)
    site.use_theme(b, dest, "node")
    node, helper, package, spec, out, cache = calls[0]
    assert (node, package, spec) == ("node", str(core), "Pink Muted Rose")
    assert helper.endswith("theme_convert.mjs") and out == str(dest / site.THEME_CSS)
    # base.scss now comes from the layered part of the build; the brain's own CSS stays
    assert custom.read_text() == ":root { --secondary: #c0392b; }\n"
    assert (dest / site.THEME_CSS).read_text().startswith("@layer obsidian")


def test_use_theme_does_nothing_without_a_theme(brain_dir, tmp_path):
    dest = tmp_path / "build"
    dest.mkdir()
    site.use_theme(project.load(brain_dir), dest, "node")
    assert list(dest.iterdir()) == []


def test_a_failing_conversion_says_why(brain_dir, tmp_path, monkeypatch):
    monkeypatch.setattr(site, "_theme_package", lambda: tmp_path)
    monkeypatch.setenv("BUILD_A_BRAIN_CACHE", str(tmp_path / "cache"))
    b = project.load(brain_dir)
    b.config["theme"] = "No Such Theme"
    monkeypatch.setattr(site.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 1, stdout="", stderr="theme \"No Such Theme\" not found"))
    with pytest.raises(site.BrainError, match="No Such Theme.*not found"):
        site.use_theme(b, tmp_path, "node")


def test_base_import_is_only_taken_out_when_it_is_the_import(brain_dir):
    strip = site._BASE_USE.sub
    assert strip("", '@use "./base.scss";\na{}') == "a{}"
    assert strip("", "@use './base';\na{}") == "a{}"
    assert strip("", '@use "./base.scss" as *;\na{}') == "a{}"
    assert strip("", '@use "./other.scss";\n') == '@use "./other.scss";\n'
