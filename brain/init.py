"""`brain init`: create a new, empty brain."""

from __future__ import annotations

import json
from pathlib import Path

from brain.project import CONFIG, LOCK, Brain, BrainError, git

GITIGNORE = """\
# Local only: source clones, the Quartz build folder, the built site
.brain/
public/
# Obsidian's per-person state
vault/.obsidian/workspace*.json
vault/.obsidian/cache
vault/.trash/
# Written by `brain update`
knowledge/tasks.md
"""

HOME = """\
---
title: {title}
---

The team's shared brain. Write pages anywhere in this vault and link them with
`[[folder/page]]` or ordinary Markdown links; the graph and backlinks come from those
links.

## What is here

| Folder | What it holds |
|---|---|
| [Database](database/index.md) | Results from the databases this brain is connected to |

Imported sources get their own folder, and `brain add` adds a row here for each.
It only adds: rows and text you write stay as they are.
"""

DATASETS = """\
---
title: Database
---

Results from the databases this brain is connected to, as a dashboard and, per
person, a page with the same numbers as a table, so search and agents can cite them by
AiiDA PK. A PK belongs to its person's AiiDA profile: run `verdi process show <pk>`
there.

Connect your AiiDA profile once, where it runs:

```bash
brain connect aiida --profile <profile> --user "First Last" --share <AiiDA group>
```

Then `brain update` refreshes your results and `brain sync` shares them.
"""

README = """\
# {title}

A shared brain built with `brain`. The pages are in `vault/`: open that folder in
Obsidian, or build the site.

```bash
brain status          # sources, connections, what is waiting
brain update          # bring in changes from sources and connected databases
brain sync            # share your changes and get everyone else's (git pull + push)
brain history         # list local update/sync checkpoints
brain undo --dry-run  # preview restoring the state before the last update/sync
brain site --serve    # build the site and open it at http://localhost:8080
```

Write pages anywhere in `vault/`. Imported pages are yours to edit too: `brain update`
never overwrites a page that was edited here.
"""

OBSIDIAN_APP = {
    # Links as full paths from the vault root ([[folder/page]]): unambiguous both in
    # Obsidian and on the site, even when two pages share a name.
    "newLinkFormat": "absolute",
    "useMarkdownLinks": False,
    "alwaysUpdateLinks": True,
}


def init(path: Path, title: str | None = None, remote: str | None = None) -> str:
    path = path.expanduser().resolve()
    if (path / CONFIG).exists():
        raise BrainError(f"{path} is already a brain ({CONFIG} exists)")
    if path.exists() and any(p.name != ".git" for p in path.iterdir()):
        raise BrainError(f"{path} is not empty; `brain init` needs an empty or new folder")
    path.mkdir(parents=True, exist_ok=True)
    title = title or path.name
    brain = Brain(path, {"title": title, "base_url": "", "paths": {"contents": "contents", "database": "database"},
                         "sources": [], "connections": []}, {"paths": {"contents": "contents", "database": "database"}})
    brain.save_config()
    brain.save_lock()
    files = {
        ".gitignore": GITIGNORE,
        "README.md": README.format(title=title),
        "vault/index.md": HOME.format(title=title),
        "vault/database/index.md": DATASETS,
        "vault/.obsidian/app.json": json.dumps(OBSIDIAN_APP, indent=2) + "\n",
    }
    from brain.structure import agent_files
    files.update(agent_files())
    for rel, text in files.items():
        target = path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
    from brain import site
    site.ensure_site_files(brain)   # site/: the template files people change
    if not (path / ".git").exists():
        git(path, "init", "--quiet", "-b", "main", check=True)
    git(path, "add", "-A", check=True)
    git(path, "commit", "--quiet", "-m", f"Create brain: {title}", check=True)
    if remote:
        git(path, "remote", "add", "origin", remote, check=True)
    where = f", remote {remote}" if remote else " (no remote yet: `git remote add origin <url>`)"
    return f"Created brain `{title}` in {path}{where}. Next: `brain add <wiki url or folder>`."
