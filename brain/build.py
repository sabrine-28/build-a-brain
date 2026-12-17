"""`brain build`: make a new brain, in its own new GitLab repository, in one step.

    brain build my-brain.yml                       everything from a recipe file
    brain build my-brain --repo <wiki url> ...     everything from the command line
    brain build my-brain.yml --repo <url>          a recipe plus more on the command line

A recipe has the same keys as a brain's brain.yml, plus the brain's `name`:

    name, title, site, gitlab_group
    sources       wikis, repositories, folders or files   (url, folder, label, branch, path,
                  exclude: pages "Page", folders "Folder/", patterns "Drafts/*")
    applications  docs of software the team uses (same keys; folder applications/<name>;
                  a repository's docs/ folder by default, `path: .` for all of it)

Command-line values for name, title, site and group win over the recipe; sources and
applications from both are added together. AiiDA results are connected afterwards, on the
machine where AiiDA runs: `brain connect aiida --repo <the new brain's git URL> ...`.

Steps: brain init; import each source (brain add); a home page listing the folders; a CI file
that publishes the site if `site` is set; then a push to <gitlab>/<group>/<name>.git,
which creates the GitLab project. If any step fails before the push, the new folder is
removed and nothing is created on GitLab.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
from pathlib import Path

import yaml

from brain import gitsync, project, settings, sources, structure
from brain.init import init
from brain.project import BrainError, git

NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")

EXAMPLE = """\
# A build-a-brain recipe: `brain build <this file>`.
# Local paths are relative to this file. Everything except `name` is optional.

name: materials-brain                  # repository name, and the local folder
title: Materials brain                 # shown on the site
head_nodes:                            # the brain's sections (vault/nodes/<name>/); the description
  - name: materials                    #   tells an AI assistant what belongs there
    description: Materials we study, one folder each, with their results
  - name: software
    description: Codes we use, how to install them, and links to how they are used
# paths: {contents: contents, database: database}   # folder names (these are the defaults)
# site: https://my-group.pages.gitlab.example.com/materials-brain   # publish with GitLab Pages
# gitlab_group: my-group               # default: `group` in your settings (`brain config`)

sources:                               # wikis, repositories, folders or single files
  - url: https://gitlab.example.com/my-group/my-project.wiki.git
    label: My project wiki
    exclude: [Sandbox, Drafts/]        # pages and folders (Folder/) not to import
    place:                             # wiki folder -> where it goes (pages without a rule
      "Materials/": nodes/materials    #   wait in vault/inbox/ to be placed)
      "Installation/": nodes/software
  - url: https://github.com/me/my-tool.git
    path: docs                         # only the repository's docs/ folder
    node: software                     # all of it into one section
    mirror: true                       # nobody edits it here: always follow the source
  - url: ../literature                 # .md pages; PDFs and images as attachments
    folder: literature

applications:                          # docs of software you use, under Applications
  - url: https://github.com/me/my-tool.git
    # path: docs                       # the default when the repository has docs/; . for all of it
    label: My tool
"""


# ------------------------------------------------------------------ the recipe


def load_recipe(target: str | None) -> tuple[dict, Path]:
    """(recipe, folder its local paths are relative to). A target that is not a file is a name."""
    if target and (target.endswith((".yml", ".yaml")) or Path(target).is_file()):
        path = Path(target).expanduser()
        if not path.is_file():
            raise BrainError(f"recipe {path} not found")
        try:
            recipe = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise BrainError(f"{path} could not be read: {exc}") from exc
        if not isinstance(recipe, dict):
            raise BrainError(f"{path} must be a mapping")
        return recipe, path.resolve().parent
    return ({"name": target} if target else {}), Path.cwd()


def merge(recipe: dict, *, name=None, title=None, site=None, group=None, repos=(), applications=(),
          files=()) -> dict:
    out = dict(recipe)
    for key, value in (("name", name), ("title", title), ("site", site), ("gitlab_group", group)):
        if value:
            out[key] = value
    out["sources"] = list(recipe.get("sources") or []) + [{"url": u} for u in repos] \
        + [{"url": f, "folder": f"files/{sources.default_folder(f)}"} for f in files]
    out["applications"] = list(recipe.get("applications") or []) + [{"url": u} for u in applications]
    return out


def resolve(recipe: dict, base: Path) -> dict:
    """Check the recipe and fill in defaults; local paths become absolute."""
    name = str(recipe.get("name") or "")
    if not NAME_RE.fullmatch(name):
        raise BrainError("the brain needs a name (letters, digits, . _ -): "
                         "`brain build <name>` or `name:` in the recipe")
    entries, ids, folders = [], set(), set()
    names = {structure.parse_node(n)["name"] for n in recipe.get("head_nodes") or []}
    for kind, items in (("source", recipe.get("sources") or []),
                        ("application", recipe.get("applications") or [])):
        for item in items:
            item = {"url": item} if isinstance(item, str) else dict(item)
            if not item.get("url"):
                raise BrainError(f"a {kind} in the recipe has no url")
            item["url"] = _local_or_url(str(item["url"]), base)
            default = sources.default_folder(item["url"])
            if item.get("node"):
                if item["node"] not in names:
                    raise BrainError(f"{item['url']}: node `{item['node']}` is not one of the recipe's "
                                     f"head_nodes ({', '.join(sorted(names)) or 'none'})")
                item.setdefault("folder", f"nodes/{item['node']}/{default}")
            if kind == "application":
                item.setdefault("label", default)
                item.setdefault("folder", f"inbox/{default}" if recipe.get("head_nodes")
                                else f"applications/{default}")
            # With head nodes, imports wait in the inbox to be placed in them.
            item.setdefault("folder", f"inbox/{default}" if recipe.get("head_nodes") else default)
            item["id"] = _unique(item.get("id") or sources.default_id(item["url"]), ids)
            item["docs_first"] = kind == "application"
            if item["folder"] in folders:
                raise BrainError(f"two sources go into vault/{item['folder']}/; give one a `folder:`")
            folders.add(item["folder"])
            entries.append(item)
    if recipe.get("connections"):
        raise BrainError("`connections:` is not a recipe key: build the brain, then connect AiiDA "
                         "where it runs, with `brain connect aiida --repo <the brain's git URL> ...`")
    return {**recipe, "name": name, "title": recipe.get("title") or name, "sources": entries}


def remote_for(recipe: dict) -> str | None:
    mine = settings.load()
    gitlab = str(recipe.get("gitlab") or mine.get("gitlab") or "").rstrip("/")
    group = str(recipe.get("gitlab_group") or mine.get("group") or "").strip("/")
    if not gitlab or not group:
        return None
    return f"{gitlab}/{group}/{recipe['name']}.git"


def describe(recipe: dict, folder: Path, remote: str | None) -> list[str]:
    out = [f"Brain `{recipe['title']}` in {folder}",
           f"  repository: {remote or '(none: local only; set `brain config gitlab` and `group`)'}"]
    if recipe.get("site"):
        out.append(f"  site: {recipe['site']} (CI file written)")
    for s in recipe["sources"]:
        extra = f" ({s['path']})" if s.get("path") else ""
        out.append(f"  vault/{s['folder']}/  <- {s['url']}{extra}")
    for item in recipe.get("head_nodes") or []:
        n = structure.parse_node(item)
        out.append(f"  head node vault/nodes/{n['name']}/  {n['description']}")
    return out


# ------------------------------------------------------------------ building


def build(recipe: dict, base: Path, *, folder: Path | None = None, push: bool = True,
          dry_run: bool = False) -> list[str]:
    recipe = resolve(recipe, base)
    folder = (folder or Path.cwd() / recipe["name"]).expanduser().resolve()
    remote = remote_for(recipe) if push else None
    plan = describe(recipe, folder, remote)
    if dry_run:
        return plan + ["(dry run: nothing created)"]
    if folder.exists() and any(folder.iterdir()):
        raise BrainError(f"{folder} already exists and is not empty")
    if remote:
        _check_new(remote)

    out = list(plan)
    created = not folder.exists()
    try:
        out.append(init(folder, recipe["title"], remote))
        brain = project.load(folder)
        if recipe.get("site"):
            brain.config["base_url"] = re.sub(r"^https?://", "", str(recipe["site"])).rstrip("/")
            brain.save_config()
        if recipe.get("paths"):
            structure.set_paths(brain, **{k: v for k, v in recipe["paths"].items() if k in ("contents", "database")})
            brain.save_config()
        if recipe.get("head_nodes"):
            # A brain with head nodes is flat: every page in vault/brain/, in nodes by its
            # front matter. Head nodes first, so sources can go straight into theirs.
            brain.config["layout"] = "flat"
            brain.save_config()
            out += structure.configure(brain, recipe["head_nodes"])
            brain = project.load(folder)
        for s in recipe["sources"]:
            out.append(sources.add(brain, s["url"], sid=s["id"], folder=s["folder"], label=s.get("label"),
                                   branch=s.get("branch"), wiki_urls=s.get("wiki_urls"), path=s.get("path"),
                                   docs_first=s.get("docs_first", s["folder"].startswith("applications/")),
                                   exclude=s.get("exclude"), link=False, node=s.get("node"),
                                   mirror=bool(s.get("mirror")), place=s.get("place")))
            brain = project.load(folder)
            if s.get("place"):
                brain.source(s["id"])["place"] = dict(s["place"])
                brain.save_config()
        if recipe.get("head_nodes"):
            # place rules, attachments beside their pages, the contents list, related pages
            out += structure.refresh(project.load(folder))
            brain = project.load(folder)
        else:
            _write_home(brain)
        if recipe.get("site"):
            out.append(_write_ci(brain, settings.load().get("runner_tag")))
    except BaseException:
        if created:
            _remove(folder)
        raise
    if remote:
        out += gitsync.sync(brain, f"Build brain: {recipe['title']}")
        out.append(f"Created {remote.removesuffix('.git')}")
    else:
        git(folder, "add", "-A", check=True)
        git(folder, "commit", "--quiet", "-m", f"Build brain: {recipe['title']}")
        out.append("Local only: no GitLab repository (set `brain config gitlab <url>` and "
                   "`brain config group <group>`, or `git remote add origin <url>`, then `brain sync`).")
    out.append(f"Next: cd {folder} and `brain site --serve` to see it.")
    if recipe.get("site"):
        out.append(runner_steps(remote, recipe["site"]))
    return out


def _check_new(remote: str) -> None:
    proc = git(Path.cwd(), "ls-remote", remote)
    if proc.returncode == 0 and proc.stdout.strip():
        raise BrainError(f"{remote} already exists and has commits; choose another name")


def _write_home(brain: project.Brain) -> None:
    """The home page lists the folders: written once, when the brain is built."""
    labels = {}
    for s in brain.sources():
        top = s["folder"].split("/")[0]
        labels.setdefault(top, "Applications" if top == "applications" else (s.get("label") or top))
    rows = [f"| [{label}]({top}/index.md) | Imported with `brain add` |" for top, label in labels.items()]
    rows.append(f"| [Database]({structure.database_dir(brain)}/index.md) | Results from the databases this "
                "brain is connected to |")
    for top in labels:
        page = brain.vault / top / "index.md"
        if top == "applications" and not page.exists():
            apps = [s for s in brain.sources() if s["folder"].startswith("applications/")]
            links = "\n".join(f"- [{s.get('label') or s['folder']}]({s['folder']}/index.md)" for s in apps)
            page.write_text(f"---\ntitle: Applications\n---\n\n{links}\n", encoding="utf-8", newline="\n")
    home = brain.vault / "index.md"
    text = home.read_text(encoding="utf-8")
    text = re.sub(r"\| \[(?:Datasets|Database)\]\([\w.-]+/index\.md\) \|[^\n]*", "\n".join(rows), text, count=1)
    text = text.replace("Imported sources get their own folder, and `brain add` adds a row here for each.\n"
                        "It only adds: rows and text you write stay as they are.",
                        "Sources added later get their own folder, and `brain add` adds a row here for\n"
                        "each. It only adds: rows and text you write stay as they are.")
    home.write_text(text, encoding="utf-8", newline="\n")


CI = """\
# Publishes this brain's site with GitLab Pages after every push to the default branch.
# Written by `brain build`; edit freely. Needs a runner for this project (README of
# build-a-brain, "Publish the site"):
# - shell runner on a machine where `brain` and Node 22 are installed: uses that brain;
# - docker runner: node:22, and pip installs BUILD_A_BRAIN (a private repository needs a
#   read token: add it as a masked CI variable GITHUB_TOKEN, used for github.com).
pages:
{tags}  image: node:22
  variables:
    BUILD_A_BRAIN: "{tool}"
  script:
    - |
      if command -v brain > /dev/null 2>&1; then
        BRAIN=brain
      else
        if ! python3 -c "import ensurepip" > /dev/null 2>&1 && command -v apt-get > /dev/null; then
          apt-get update -qq && apt-get install -y -qq python3-venv > /dev/null
        fi
        SPEC="$BUILD_A_BRAIN"
        if [ -n "$GITHUB_TOKEN" ]; then
          SPEC=$(printf '%s' "$SPEC" | sed "s#https://github.com/#https://x-access-token:$GITHUB_TOKEN@github.com/#")
        fi
        python3 -m venv .brain-venv && .brain-venv/bin/pip install --quiet "$SPEC"
        BRAIN=.brain-venv/bin/brain
      fi
      $BRAIN check
      $BRAIN site
  artifacts:
    paths: [public]
  rules:
    - if: $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH
"""

RUNNER_STEPS = """To publish the site{at}, the brain needs a runner. In the brain, run:
    brain runner
It tells you where to get the token in GitLab ({settings}) and writes a script
that sets the runner up on the machine that will build the site."""


def _write_ci(brain: project.Brain, runner_tag: str | None) -> str:
    tool = _tool_spec()
    tags = f"  tags: [{runner_tag}]\n" if runner_tag else ""
    (brain.root / ".gitlab-ci.yml").write_text(CI.format(tool=tool, tags=tags), encoding="utf-8", newline="\n")
    return "CI file written: publishes the site with GitLab Pages once the project has a runner"


def runner_steps(remote: str | None, site: str | None) -> str:
    project_url = remote.removesuffix(".git") if remote else "<the brain's GitLab project>"
    gitlab = "/".join(project_url.split("/")[:3]) if remote else "<GitLab address>"
    return RUNNER_STEPS.format(at=f" at {site}" if site else "", settings=f"{project_url}/-/settings/ci_cd",
                               gitlab=gitlab)


def _tool_spec() -> str:
    """What CI should pip install: the git repository and branch this copy came from,
    or the released package."""
    here = Path(__file__).resolve().parent.parent
    url = git(here, "remote", "get-url", "origin").stdout.strip()
    # The repository's default branch, not whichever branch this copy is on: a working
    # branch disappears once it is merged.
    head = git(here, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").stdout.strip()
    ref = head.split("/", 1)[1] if "/" in head else "main"
    if not url:
        return "build-a-brain"
    m = re.match(r"^(?:ssh://)?git@([^:/]+)[:/](.+)$", url)
    if m:
        url = f"https://{m.group(1)}/{m.group(2)}"
    url = re.sub(r"^https://[^@/]+@", "https://", url)  # never write credentials
    return f"git+{url}@{ref}"


# ------------------------------------------------------------------ helpers


def _local_or_url(url: str, base: Path) -> str:
    if "://" in url or url.startswith("git@"):
        return url
    p = Path(url).expanduser()
    p = p if p.is_absolute() else base / p
    if not p.exists():
        raise BrainError(f"{url}: no such folder or file (relative paths are from {base})")
    return str(p.resolve())


def _unique(sid: str, ids: set) -> str:
    out, n = sid, 2
    while out in ids:
        out, n = f"{sid}-{n}", n + 1
    ids.add(out)
    return out


def _remove(folder: Path) -> None:
    def onerror(func, path, _):
        os.chmod(path, stat.S_IWRITE)  # git makes some files read-only on Windows
        func(path)
    shutil.rmtree(folder, onerror=onerror)
