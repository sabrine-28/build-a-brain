"""The brain's site/ folder: default template files, --customize, site_folder."""

from brain import project, site
from brain.cli import main
from test_brain import brain_dir, wiki  # noqa: F401  (fixtures)


def test_new_brains_get_site_files_and_untouched_ones_follow_the_template(brain_dir, tmp_path, monkeypatch):
    s = brain_dir / "site"
    assert sorted(p.name for p in s.iterdir()) == ["custom.scss", "quartz.config.ts", "quartz.layout.ts"]
    assert "site/quartz.layout.ts" in project.git(brain_dir, "ls-files").stdout   # committed with the brain
    # build-a-brain's template changes: an untouched copy follows it, an edited one stays
    tpl = tmp_path / "tpl"
    import shutil
    shutil.copytree(site.template(), tpl, ignore=shutil.ignore_patterns("node_modules"))
    (tpl / "quartz" / "styles" / "custom.scss").write_text('@use "./base.scss";\n// newer default\n')
    (s / "quartz.config.ts").write_text((s / "quartz.config.ts").read_text() + "\n// mine\n")
    (tpl / "quartz.config.ts").write_text((tpl / "quartz.config.ts").read_text() + "\n// newer\n")
    out = site.ensure_site_files(project.load(brain_dir), tpl)
    assert "newer default" in (s / "custom.scss").read_text()
    assert "// mine" in (s / "quartz.config.ts").read_text() and "// newer" not in (s / "quartz.config.ts").read_text()
    assert out == ["site/custom.scss updated (the default; edit it or `brain site --customize <file>`)"]


def test_site_files_are_used_and_customize_replaces_them(brain_dir, tmp_path, capsys):
    theme = tmp_path / "my-theme.scss"
    theme.write_text('@use "./base.scss";\n:root { --secondary: #ff00aa; }\n')
    assert main(["--root", str(brain_dir), "site", "--customize", str(theme)]) == 0
    assert "--secondary: #ff00aa" in (brain_dir / "site" / "custom.scss").read_text()
    b = project.load(brain_dir)
    dest = site.prepare(b, site.template())
    assert "--secondary: #ff00aa" in (dest / "quartz" / "styles" / "custom.scss").read_text()
    # a config without the usual lines still builds: brain notes what it could not set
    (brain_dir / "site" / "quartz.config.ts").write_text("export default {}\n")
    capsys.readouterr()
    dest = site.prepare(project.load(brain_dir), site.template())
    assert "could not set pageTitle" in capsys.readouterr().out
    assert (dest / "quartz.config.ts").read_text() == "export default {}\n"
    assert main(["--root", str(brain_dir), "site", "--customize", str(tmp_path / "nope.txt")]) == 1


def test_a_custom_scss_without_the_main_styles_still_gets_them(brain_dir, tmp_path, capsys):
    # a theme written as plain CSS: the build's copy loads base.scss first; the brain's file is untouched
    plain = ":root { --secondary: #7b3fa0; }\n"
    (brain_dir / "site" / "custom.scss").write_text(plain)
    capsys.readouterr()
    built = (site.prepare(project.load(brain_dir), site.template()) / "quartz" / "styles" / "custom.scss").read_text()
    assert built.startswith('@use "./base.scss";') and plain in built
    assert "does not load the main styles" in capsys.readouterr().out
    assert (brain_dir / "site" / "custom.scss").read_text() == plain
    # a file that already loads them is used as it is
    (brain_dir / "site" / "custom.scss").write_text("// mine\n@use './base';\n" + plain)
    built = (site.prepare(project.load(brain_dir), site.template()) / "quartz" / "styles" / "custom.scss").read_text()
    assert built == "// mine\n@use './base';\n" + plain


def test_site_folder_in_brain_yml(brain_dir, tmp_path):
    shared = tmp_path / "shared-site"
    shared.mkdir()
    (shared / "custom.scss").write_text('@use "./base.scss";\n// shared theme\n')
    b = project.load(brain_dir)
    b.config["site_folder"] = str(shared)
    b.save_config()
    dest = site.prepare(project.load(brain_dir), site.template())
    assert "shared theme" in (dest / "quartz" / "styles" / "custom.scss").read_text()
    assert not (shared / "quartz.config.ts").exists()   # a folder of the user's: nothing written there


def test_tabs_in_brain_yml(brain_dir, wiki):
    import pytest
    from brain.project import BrainError
    from test_flat import flattened
    flattened(brain_dir, wiki)
    b = project.load(brain_dir)
    b.config["tabs"] = [{"Home": "index"}, {"Methods": "brain/workflows"}, {"Contents": "contents/index"}]
    b.save_config()
    tabs = site.tabs_for(project.load(brain_dir))
    assert [t["label"] for t in tabs] == ["Home", "Methods", "Contents"]
    assert tabs[0]["match"] == ["index", "brain/", "private/"]
    assert tabs[1] == {"label": "Methods", "slug": "brain/workflows", "match": ["brain/workflows"],
                       "node": "brain/workflows"}
    assert tabs[2]["match"] == ["contents/"]
    layout = (site.prepare(project.load(brain_dir), site.template()) / "quartz.layout.ts").read_text()
    assert 'label: "Methods", slug: "brain/workflows", match: ["brain/workflows"], node: "brain/workflows"' in layout
    b.config["tabs"] = [{"Missing": "brain/nowhere"}]
    b.save_config()
    with pytest.raises(BrainError, match="no page `brain/nowhere`"):
        site.tabs_for(project.load(brain_dir))

def test_a_brains_own_colours_win_over_the_theme():
    # Quartz writes the theme's colours (quartz.config.ts) as `:root { ... }`; they must come
    # before the stylesheets, so a plain `:root { --secondary: ... }` in custom.scss wins.
    theme = (site.template() / "quartz" / "util" / "theme.ts").read_text(encoding="utf-8")
    body = theme[theme.index("export function joinStyles"):]
    assert body.index(":root {") < body.index("${stylesheet.join")
    # and the home page's accent is the theme's, not a colour of its own
    scss = (site.template() / "quartz" / "components" / "styles" / "brain.scss").read_text(encoding="utf-8")
    assert "--b-accent: var(--secondary);" in scss


def test_quartz_is_started_by_node_itself(tmp_path, monkeypatch):
    """Its launcher is not executable, so starting it through npx failed on a second build."""
    from types import SimpleNamespace
    from brain import project, site
    from brain.init import init
    for k in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{k}_NAME", "Ada")
        monkeypatch.setenv(f"GIT_{k}_EMAIL", "ada@example.com")
    init(tmp_path / "b", "B")
    ran, real = [], site.subprocess.run

    def run(cmd, **kw):
        if "--version" in cmd:
            return SimpleNamespace(stdout="v22.0.0", returncode=0)
        if "build" in cmd:
            ran.append((cmd, kw["cwd"]))
            return SimpleNamespace(returncode=0)
        return real(cmd, **kw)
    monkeypatch.setattr(site.shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(site, "_node_modules", lambda *a: None)
    monkeypatch.setattr(site.subprocess, "run", run)
    site.build(project.load(tmp_path / "b"))
    (cmd, cwd), = ran
    assert cmd[0] == "/bin/node" and cmd[1] == str(cwd / "quartz" / "bootstrap-cli.mjs") and cmd[2] == "build"
    assert (cwd / "quartz" / "bootstrap-cli.mjs").is_file()
