import os
import subprocess
from pathlib import Path

URL = "https://gitlab.example.com/group/proj/-/wikis/"

WIKI = {
    "Home.md": "Welcome. See [Guides](Guides/Getting-started), [Software](Software) and [Workflows](Workflows).\n",
    "_sidebar.md": "## My wiki\n- [Home](home)\n"
                   "### Guides **section**\n- [Guide](Guides/Getting-started)\n"
                   "  #### Team notes\n  - [Notes](Notes/Meeting notes)\n"
                   "### Mixed\n- [Missing](Tools/Missing-tool)\n- [Workflows](Workflows)\n",
    "Software.md": "Python setup.\n\n```bash\n[not a link](Guides/Nope)\n```\n",
    "Guides/Getting-started.md": (
        "[[_TOC_]]\n\n# Getting started\n\nRead the [analysis page](" + URL + "Workflows/data-analysis-(DA)) first.\n"
        "![plot](uploads/abc/plot.png)\n"
        "External [reference](https://example.org/reference) stays.\n"
        "Anchored [install](" + URL + "Guides/Installing#requirements).\n"
    ),
    "Guides/Installing.md": "Back to [Guide](Guides/Getting-started).\n",
    "Workflows/Data-analysis-(DA).md": "General analysis workflow. Code: `[x](y)`.\n",
    "Workflows.md": "Workflows overview. Start with [analysis](Workflows/Data-analysis-(DA)).\n",
    "Notes/Meeting-notes.md": "Notes.\n",
    "Scratch.md": "Scratch notes.\n",
}


def git(cwd: Path, *args: str) -> None:
    env = {**os.environ, "GIT_AUTHOR_NAME": "Ada", "GIT_AUTHOR_EMAIL": "ada@example.com",
           "GIT_COMMITTER_NAME": "Ada", "GIT_COMMITTER_EMAIL": "ada@example.com",
           "GIT_AUTHOR_DATE": "2025-12-15T10:00:00", "GIT_COMMITTER_DATE": "2025-12-15T10:00:00"}
    subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True)


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _brain_cache(tmp_path_factory, monkeypatch):
    """Site build folders go to a temporary cache, not ~/.cache."""
    monkeypatch.setenv("BUILD_A_BRAIN_CACHE", str(tmp_path_factory.getbasetemp() / "brain-cache"))
