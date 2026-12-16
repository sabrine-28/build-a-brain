# build-a-brain

Build and share a team's knowledge **brain**: one place for what the team knows,
gathered from wikis, repositories, documents and AiiDA results. A brain is an
[Obsidian](https://obsidian.md) vault you can write in and a
[Quartz](https://quartz.jzhao.xyz) website you can search, with a graph of how pages
link.

**A brain is its own git repository.** Wikis, repositories and files are *sources*:
`brain` imports pages from them, and from then on the pages belong to the brain and can be
edited there. `brain update` brings in what is new in a source without overwriting your
edits, and `brain sync` shares the brain between team members.

- [Walkthrough: from nothing to a published brain](#walkthrough-from-nothing-to-a-published-brain)
- [When something goes wrong](#when-something-goes-wrong)
- [Reference](#reference): recipes, commands, publishing by hand, AiiDA, files

---

## Walkthrough: from nothing to a published brain

The steps below take a brain from nothing to a website on GitLab Pages that rebuilds
after every change, with AiiDA results on its Datasets page. Examples use
`gitlab.example.com`, the group `my-group` and the brain `my-brain`: use your own.

### What you need

- **On your computer:** Python 3.10+, git, [Node.js](https://nodejs.org) 22+ (only to
  see the site locally), and a GitLab account that can create projects in a group (or
  your own account).
- **For the permanent website:** a Linux machine that stays on (a workstation or
  server) with [GitLab Runner](https://docs.gitlab.com/runner/install/) and Docker, and
  sudo on it.
- **For AiiDA results:** the machine where your AiiDA profile runs.

### Step 1. Install build-a-brain

```bash
pip install "build-a-brain @ git+https://github.com/sabrine-28/build-a-brain.git"
brain --help
```

If `brain` is not found, the folder pip installs commands into is not on your `PATH`
(on Windows, activate the Python environment you installed into).

### Step 2. Tell brain where brains go (once)

These are personal settings, kept in `~/.config/build-a-brain/config.yml` and never in a
brain:

```bash
brain config gitlab https://gitlab.example.com     # your GitLab
brain config group my-group                        # account or group new brains go into
brain config pages pages.example.com               # your GitLab Pages domain (optional)
```

The Pages domain is the part after the group in a GitLab Pages address
(`https://my-group.pages.example.com/...`). Ask whoever runs your GitLab, or look at the
address of any Pages site there.

### Step 3. Write a recipe

A recipe says what goes into the brain. Start from the example, or copy this:

```bash
brain build --example > my-brain.yml
```

```yaml
name: my-brain                      # the GitLab project, and the local folder
title: My team's brain              # shown on the site
search_suggestions: [setup, results, methods]   # offered under the home page's search box

sources:                            # wikis, repositories, folders, files
  - id: example
    url: https://gitlab.example.com/my-group/my-project.wiki.git
    folder: my-project              # where its pages go in the brain
    label: My project wiki          # its name on the site
    exclude: [Sandbox, Drafts/]     # pages and folders not to import
    branch: main

applications:                       # software the team uses: its docs/ folder
  - id: tool
    url: https://github.com/me/my-tool.git
    label: My tool
    path: docs
```

More keys are in [Recipe keys and options](#recipe-keys-and-options).

### Step 4. Build the brain

See what will happen, then build:

```bash
brain build my-brain.yml --dry-run
brain build my-brain.yml
```

This creates the folder `my-brain`, imports every source into its own folder, writes a
home page, and pushes to `https://gitlab.example.com/my-group/my-brain.git`. GitLab
creates the project on that first push (where your GitLab allows it), using the sign-in
git already has: no token. If anything fails before the push, the folder is removed and
nothing is created on GitLab.

### Step 5. Look at it on your computer

```bash
cd my-brain
brain site --serve                  # http://localhost:8080; Ctrl+C to stop
```

The first time, this installs Quartz's packages (a few minutes); later builds take
seconds. Open `vault/` in Obsidian to write pages; link them with `[[folder/page]]`.

### Step 6. Publish it permanently

A permanent site needs a **runner**: a program on a machine that stays on, which builds
the site whenever the brain changes. Each brain can have its own. In the brain:

```bash
brain runner
```

It writes the CI file (`.gitlab-ci.yml`) if the brain has none, works out the site's
address (with `brain config pages`), writes a setup script, and prints a numbered
checklist for this brain. In short:

1. **Copy the setup script to the runner's machine.** Keep the colon at the end of the
   address, or `scp` makes a local copy instead:

   ```bash
   scp my-brain/.brain/setup-runner.sh <user>@<machine>:
   ```

2. **Run it there:**

   ```bash
   bash setup-runner.sh
   ```

   It checks GitLab Runner and Docker, makes the runner trust your GitLab's certificate
   (including company certificate authorities, by fetching the missing ones), asks for
   the token, checks it, registers the runner and checks it again. It uses sudo for
   GitLab Runner's files.

3. **Give it the token.** In GitLab, open the brain's project → Settings → CI/CD →
   expand **Runners**:
   - newer GitLab: **New project runner**, tick **Run untagged jobs**, **Create runner**,
     copy the token (`glrt-...`);
   - older GitLab: under **Specific runners**, copy the **registration token**.

   Use the copy button, and paste the token into the script. It stays on that machine.
   If pasting is awkward: `RUNNER_TOKEN='...' bash setup-runner.sh`.

4. **Check the runner** shows on that page with a green dot. If other runners are
   enabled for the project and take untagged jobs, they may build instead: disable them
   for this project to use yours.

5. **Only if the checklist asks for it:** while build-a-brain's repository is private,
   each build needs a read-only token to install it. On GitHub: Settings → Developer
   settings → Fine-grained tokens → Generate new token, only the build-a-brain
   repository, Contents: read-only. In GitLab: Settings → CI/CD → Variables → Add
   variable, key `GITHUB_TOKEN`, **Mask variable** ticked.

6. **Start the first build** from the brain:

   ```bash
   brain sync
   ```

   Watch it in GitLab under Build → Pipelines. When it passes, the site is at
   `https://my-group.pages.example.com/my-brain/` (Deploy → Pages shows the address).
   From now on every `brain sync` rebuilds it.

The address follows the GitLab project. To change the name in it, rename the project's
path (Settings → General → Advanced → Change path), run
`git remote set-url origin <new git URL>` and `brain runner` again. A different domain
is a custom domain under Deploy → Pages.

### Step 7. Share AiiDA results on the Datasets page

On the machine where your AiiDA profile runs, no clone of the brain is needed:

```bash
pip install "build-a-brain[aiida] @ git+https://github.com/sabrine-28/build-a-brain.git"
brain connect aiida --repo https://gitlab.example.com/my-group/my-brain.git \
  --profile my-profile --user "Ada Lovelace" --share my-aiida-group
```

That saves the connection, writes your results, commits and pushes; the site rebuilds
with them.

**No group to share yet?** `--share` is optional. To only point this machine at a brain, so
that later `dftflow run` calls (which run `brain push-results --add-group <group>`) push
there, configure it once:

```bash
brain connect aiida --configure --repo https://gitlab.example.com/my-group/my-brain.git \
  --profile my-profile --user "Ada Lovelace"
```

This pushes only the connection (no results, and AiiDA need not be installed yet) and
remembers the brain in your personal settings. Run it again with another `--repo` to add
another brain: `brain push-results` pushes to all of them. Running it again for the same
brain updates the profile or name and keeps the groups it already shares. Check it with
`cat ~/.config/build-a-brain/config.yml` (a `results:` entry per brain).
Both forms end by printing the crontab line below for this machine, with the full path to
`brain` (cron's `PATH` rarely has it), or the host-side `docker exec` line when run inside a
container.

The machine remembers the connection, so to keep the Datasets page up to date,
run `brain push-results` (no arguments) from cron:

```
*/5 * * * *  brain push-results >> ~/brain-results.log 2>&1
```

It pushes to every brain this machine is connected to, only when something changed. Each
person shares their own results; several people can push at the same time. With AiiDA in
a container, run it inside: `docker exec <container> bash -lc 'brain push-results'`.
Where cron has no other way to sign in to GitLab, use the brain's SSH address
(`git@gitlab.example.com:my-group/my-brain.git`) for `--repo`.

### Step 8. Everyday use

| You want to | Do |
|---|---|
| Write or edit pages | Edit `vault/` (in Obsidian or any editor), then `brain sync` |
| Bring in what changed in the sources | `brain update`, then `brain sync` |
| Add another wiki, repository or folder | `brain add <url or folder> --label "..."` (add `--folder applications/<name>` to file it under Applications), then `brain sync`. The new folder is linked from its parent page, or from the home page |
| Organise pages by topic | `brain move <page or folder> <folder or new path>`, then `brain sync`. Links, connections and the page's updates from its source follow it |
| Give the brain head nodes (top-level sections) | `brain build --configure` (asks for them), then ask your AI assistant to update the brain. See "Head nodes" below |
| Harvest a PDF, spreadsheet or slides | Drop it in `vault/sources/`, then `brain update`: it is listed under "Files to harvest" in `knowledge/tasks.md` for your AI assistant (or you) |
| Get everyone else's changes | `brain sync` |
| Join a brain someone else made | `git clone <its git URL>`, `cd` into it, `brain sync` from then on |
| See what is waiting | `brain status` |

`brain update` never overwrites a page that was edited in the brain: it lists it
instead. If two people change the same lines, `brain sync` stops and names the files: fix
them and run `brain sync` again.

---

## When something goes wrong

| What you see | What it means | What to do |
|---|---|---|
| `brain: command not found` | pip's command folder isn't on your `PATH` | Activate the environment you installed into, or add its `bin` (`Scripts` on Windows) folder to `PATH` |
| `brain build` says `repository: (none: local only ...)` | No `gitlab`/`group` settings | Step 2, or push by hand: `git remote add origin <git URL>` in the brain, then `brain sync` |
| `fatal: not a git repository` | A git command ran outside the brain's folder | `cd` into the brain first |
| The pipeline says **pending** / **stuck** | No runner has picked the job up | Check the runner is listed with a green dot (step 6.4); if it has a tag, the CI file needs the same tag under `tags:` |
| `x509: certificate signed by unknown authority`, or curl errors 60/77 in the setup script | The runner's machine doesn't trust your GitLab's certificate | Run the setup script again: it fetches the missing certificate authorities. If it still stops, ask IT for the company root certificate |
| `Verifying runner... is removed` / `403 Forbidden` | GitLab doesn't know the token | Use a fresh token, copied with the copy button; the script shows its start and length so a bad paste is visible |
| `scp` made a file called `user@machine` next to the script | The address had no colon at the end | Delete that file and use `<user>@<machine>:` |
| The build fails at installing build-a-brain | No access to build-a-brain's repository | Add the `GITHUB_TOKEN` variable (step 6.5), or check the runner's machine can reach github.com |
| GitLab says the variable "can't be masked" | Older GitLab masks only some characters | Use a classic GitHub token (Tokens (classic), only the `repo` scope, short expiry) |
| A page you excluded is still in the brain | It was imported before you excluded it | Delete it in `vault/`, then `brain sync`; `brain update` won't bring it back |

---

## Reference

### Recipe keys and options

`brain build` takes a recipe, command-line options, or both:

```bash
brain build my-brain \
  --repo https://gitlab.example.com/my-group/my-project.wiki.git \
  --application https://github.com/me/my-tool.git \
  --source ~/papers/review.pdf \
  --database aiida:my-profile --share my-group
```

| Option | Recipe key | What it adds |
|---|---|---|
| `<name>` | `name:` | Repository and folder name |
| `--title` | `title:` | Name shown on the site (default: the name) |
| `--repo` | `sources:` | A wiki or repository, into its own top-level folder |
| `--application` | `applications:` | Docs of software the team uses, under `applications/<name>/`: the repository's `docs/` folder if it has one (its README becomes the application's page), else all of it. `path:` picks another folder; `path: .` takes all of it |
| `--source` | `sources:` | A local folder or file. On the command line a file goes under `files/<name>/` |
| `--database aiida:<profile> --share <group>` | `connections:` | An AiiDA profile for the Datasets page (where AiiDA is installed) |
| `--site` | `site:` | Where the site is published; also writes the GitLab Pages CI file |
| `--group` | `gitlab_group:` | Another account or group than your setting |
| `--no-push` | | Build on your computer only |
| | `exclude:` (per source) | Pages (`Sandbox`), folders (`Drafts/`) or patterns (`Notes/*`) not to import, now or in later updates |
| `--head-node "name: description"` | `head_nodes:` | The brain's sections, `vault/nodes/<name>/` (asked for if none are given) |
| | `paths:` | Folder names: `contents`, `database` (these are the defaults) |
| | `node:` (per source) | The section all its pages go in (`vault/nodes/<node>/<folder>/`) |
| | `place:` (per source) | Source folder or page -> where it goes, e.g. `"FePt/": nodes/materials/FePt`; pages without a rule or `node` wait in `inbox/` |
| | `mirror: true` (per source) | Always follow the source: edits here are overwritten, pages deleted there are removed |
| | `search_suggestions:` | Words offered under the search box on the home page |

The command line wins for name, title, site and group; sources and connections from both
are added together. Local paths in a recipe are relative to the recipe file. A source can
also have `branch:`, `label:`, `id:`, `path:` and `exclude:`.

`exclude`: `Page` leaves out one page, `Folder/` a whole folder (a page named like the
folder stays unless listed too), and `*` patterns match page names and file paths. Case,
spaces and hyphens are matched as GitLab does. Adding a page to `exclude` later stops
updates to it; the copy already in the brain stays until you delete it.

### Building step by step instead

```bash
brain init my-brain --title "My brain"       # an empty brain (a git repository)
cd my-brain
brain add https://gitlab.example.com/my-group/my-project.wiki.git --label "Project wiki" --exclude Sandbox
brain add ~/papers                           # a folder of Markdown, PDFs, images
git remote add origin <git URL>
brain sync
```

### Commands

| Command | What it does |
|---|---|
| `brain build <recipe or name> ...` | Makes a new brain in a new repository in one step. `--head-node "name: description"` (repeatable, or `head_nodes:` in the recipe; asked for if none) organises it by head nodes |
| `brain build --configure [--head-node "name: description"]...` | For an existing brain: adds head nodes (asks for them if none are given) and creates `vault/nodes/<name>/`, `vault/guide/`, `vault/sources/` and `AGENTS.md` with pointer files for Claude, Copilot and Gemini. Never removes a head node or overwrites a page |
| `brain config [<key> <value>]` | Your settings: `gitlab`, `group`, `pages` (Pages domain), and an optional CI `runner_tag` |
| `brain init <folder>` | Creates an empty brain: `brain.yml`, `vault/` with a home page and a Datasets page, Obsidian settings, a first commit |
| `brain add <url, folder or file>` | Imports a source into a **new** vault folder (`--path docs` for one folder of it, `--exclude` for pages not to import) and links it from its parent folder's page or the home page (`--no-link` skips that). Changes no existing page except adding that link |
| `brain update [<id>]` | Brings in changes from sources and connected databases (all by default). See below |
| `brain update --new-only` | Adds only a source's new pages; refreshes nothing |
| `brain move <path> <dest> [--dry-run]` | Moves or renames a page, file or folder in `vault/`: into `dest` if it is an existing folder (or ends with `/`), else to that new path. Rewrites links to it in every page (and its own relative links), keeps its record in `brain.lock` so `brain update` still refreshes it, updates `knowledge/relationships.json` if there is one, and keeps the old path as a redirect in `brain.lock`. Undo with `brain undo` |
| `brain add <url or folder> --node <head node> [--mirror]` | Imports straight into a head node (`vault/nodes/<node>/<folder>/`); `--mirror` makes the source always win (see below) |
| `brain prune [<id>] [--dry-run]` | Removes pages deleted in their source that were not edited here, are not linked from other pages and have no typed connections; lists the rest and why. Undo with `brain undo` |
| `brain remove <id>` | Forgets a source. Its pages stay in the brain |
| `brain connect aiida --profile P --user "First Last" [--share <group>...]` | Connects an AiiDA profile in a cloned brain; `brain update` then writes that person's runs to the Datasets page |
| `brain connect aiida --repo <url> ...` | The same without a clone: connects, writes the results, commits and pushes |
| `brain connect aiida --configure --repo <url> --profile P --user "First Last"` | Only saves the connection and remembers the brain on this machine; groups come later with `brain push-results --add-group` (as `dftflow run` does) |
| `brain push-results [--repo <url>] [--add-group G]` | Refreshes and pushes this machine's AiiDA results to every brain it is connected to (or one), without a clone (e.g. from cron); `--add-group` shares another group first |
| `brain sync` | Commits your changes, pulls everyone else's, pushes. If two people changed the same lines, it stops and lists the files; fix them and run it again |
| `brain site [--serve]` | Builds the website into `public/`: a top-bar tab per vault folder, the graph home page, the Datasets dashboard |
| `brain site --ci <address>` | Writes the GitLab Pages CI file for publishing at that address |
| `brain runner [--executor shell] [--site <address>]` | Gives the brain its own GitLab runner: prints a checklist and writes a setup script for the runner's machine |
| `brain status` | Sources, connections and unshared changes |

### What `brain update` does with a source's changes

| In the source | In the brain | Result |
|---|---|---|
| New page | — | Added, and placed (below) |
| Page changed | Not edited (wherever it has been moved) | Refreshed |
| Page changed | Edited | Brain's copy kept; listed |
| Page changed | Deleted | Not restored; listed |
| Page renamed | — | The brain's copy follows the rename (no duplicate); if it is still where it was imported, it takes the new name too |
| Page deleted | — | Kept, marked as deleted, listed under "Deleted in the source" in `knowledge/tasks.md`; `brain prune` removes the unedited, unlinked ones |

A source with `mirror: true` in `brain.yml` (or `brain add --mirror`) always follows the
source: changes overwrite the brain's copy even if it was edited, and pages deleted in the
source are removed. Use it for things nobody edits in the brain, such as a tool's docs.

Pages are found by where they came from, not by where they are: with `brain move`, or
moved by hand (in Obsidian), a page keeps its `source` and `source_path` front matter, and
`brain update` finds it there. Links in refreshed pages point at where the linked pages
are now.

A page new in the source is placed, in this order:

1. by a rule in the source's `place` setting in `brain.yml`, for example
   `place: {"Troubleshooting/": nodes/software/troubleshooting}` (a folder, a page name or a
   `*` pattern, matched as for `exclude`);
2. next to the pages beside it: if the other pages from its folder in the source were all
   moved to one place, it goes there too;
3. in the source's head node, if it has `node:` (`vault/nodes/<node>/<folder>/...`);
4. in its usual place, while the source's own vault folder still holds its pages;
5. otherwise in `inbox/`, listed by `brain update`, to place with `brain move`.

`place` and `node` also apply to pages already imported: with head nodes, `brain update`
moves every imported page that is not yet in a head node to where `brain.yml` says, so a
brain can be reorganised by editing `brain.yml` alone:

```yaml
sources:
  - id: team-wiki
    url: https://gitlab.example.com/team/project.wiki.git
    folder: team-wiki
    node: workflows                        # everything from this wiki, unless a rule says otherwise
    place:
      "FePt/": nodes/materials/FePt        # this wiki folder goes here
      "Software": nodes/software           # and this page here
  - id: my-tool
    url: https://github.com/me/my-tool.git
    folder: my-tool
    node: software
    mirror: true                           # nobody edits these here: always follow the source
```

Pages that need judgement (no rule, no `node`) go to `inbox/` and the task list.

### Head nodes

A brain can be organised by head nodes: its top-level sections, set in `brain.yml` with a
description of what belongs in each.

```yaml
head_nodes:
  - name: materials
    description: Materials we study, one folder each, with their results
  - name: software
    description: Installation of the codes we use, with links to how they are used
```

```
vault/
  index.md          home page
  nodes/<name>/     one folder per head node: all part of the one brain (the Brain tab)
  contents/         a directory of the brain (its list is written by brain update)
  database/         the Database page and AiiDA results
  sources/          files to harvest (PDF, Excel, slides): not pages; each gets a note
  inbox/            pages not yet placed (new imports land here)
AGENTS.md           instructions for any AI assistant (CLAUDE.md etc. only point to it)
knowledge/tasks.md  what needs judgement, written by brain update (not committed)
```

With head nodes, `brain update` also:

- writes the guide's directory of head nodes, and each head node's page list with
  "Related pages elsewhere";
- adds a **Related** list to each page: pages that share its words (TF-IDF, computed
  locally; no AI model). These are suggestions and are rewritten on every update;
- moves attachments (images, scripts, a wiki's uploads) outside the head nodes into a
  `files/` folder beside the pages that use them, links following; no AI assistant needed;
- writes `knowledge/tasks.md`: pages outside the head nodes (with the best-fitting head
  node), files in `sources/` without a note, new head nodes with no pages yet, and
  attachments no page uses.

Folder names are set in `brain.yml`:

```yaml
paths:
  contents: contents    # brains made before this setting: guide
  database: database    # brains made before this setting: datasets
```

Change one (or use `brain build --configure --contents-folder <name>` /
`--database-folder <name>`) and the next `brain update` renames the folder; links, the
Database dashboard and `brain push-results` follow.

Every brain gets `AGENTS.md` (from `brain init`, `brain build` or `brain build --configure`),
with `CLAUDE.md`, `.github/copilot-instructions.md` and `GEMINI.md` pointing to it, so any AI
assistant can work on the brain. Placing pages, harvesting files, filling new head nodes and
deciding about pages deleted upstream need judgement: ask any AI
assistant that reads `AGENTS.md` to update the brain (it runs `brain update`, works
through the tasks with `brain move`, and runs `brain update` again), or do them by hand.
Adding a head node later (`brain build --configure --head-node ...`) lists it as a task,
with the pages that may belong there.

Sections between `<!-- brain:... start -->` and `<!-- brain:... end -->` (and Seabrain-style
`knowledge-connections` sections) are generated: they never make an imported page count as
edited, so it keeps being refreshed from its source.

### What an import changes

- Front matter: `title`, `source`, `source_path`.
- Internal links point at the imported copy, as vault paths ending in `.md`. GitLab wiki
  links (full wiki URLs, case differences, spaces) are resolved as GitLab resolves them.
- GitLab's `[[_TOC_]]` marker is removed, and `_sidebar.md` isn't imported.
- A wiki's Home page (or a repository's README) becomes the folder's `index.md`, and a
  page with a same-named folder becomes that folder's `index.md`. A source without
  either gets a folder page listing its pages and files.
- From repositories and folders, `brain` takes Markdown pages plus documents and images
  (PDF, Office files, CSV, pictures), not code. A wiki keeps all its uploads. PDFs are
  attachments: their text is not searched yet.

### Publishing by hand

What `brain runner` and its script do, for other setups:

1. **The CI file.** `brain build --site <address>` or `brain site --ci <address>` writes
   `.gitlab-ci.yml`; `brain runner` writes it when missing. The job runs `brain site` and
   publishes `public/` with GitLab Pages. It uses the `brain` installed on the runner's
   machine if there is one (shell runner), and otherwise installs build-a-brain from
   `BUILD_A_BRAIN` (docker runner; with a `GITHUB_TOKEN` variable for a private
   repository).
2. **The runner.** Install [GitLab Runner](https://docs.gitlab.com/runner/install/) and
   register it for the project:

   ```bash
   # newer GitLab (glrt- token from New project runner)
   sudo gitlab-runner register --non-interactive --url https://gitlab.example.com \
     --token <token> --executor docker --docker-image node:22
   # older GitLab (registration token from Specific runners)
   sudo gitlab-runner register --non-interactive --url https://gitlab.example.com \
     --registration-token <token> --run-untagged=true --executor docker --docker-image node:22
   ```

   Add `--tls-ca-file <file>` if your GitLab uses a company certificate authority.

   | | Shell (`--executor shell`) | Docker |
   |---|---|---|
   | The machine needs | build-a-brain and Node 22, usable by the runner's user (check with `sudo -u gitlab-runner brain --help`) | Docker |
   | Each job installs | nothing | build-a-brain and Quartz's packages |
   | Network access needed | none beyond GitLab | the build-a-brain repository and the npm registry |

   One machine can serve many brains (register once per brain). A group runner serves
   every brain in a group. A runner already working for another project can be enabled
   for this one (Runners → Other available runners → Enable for this project); put its
   tag under `tags:` in `.gitlab-ci.yml`, or `brain config runner_tag <tag>` before
   `brain runner`.
3. **The address.** GitLab Pages publishes at `https://<group>.<pages domain>/<project>/`.
   The brain's `base_url` in `brain.yml` should match it (without `https://`), so links
   and previews are right: `brain runner` sets it with the `pages` setting or `--site`.

### AiiDA results

In a cloned brain, each person connects their own profile, where it runs:

```bash
brain connect aiida --profile my-profile --user "Ada Lovelace" --share my-group
brain update        # writes vault/datasets/aiida/ada-lovelace.json and .md
brain sync
```

`--repo` (step 7) does the same without a clone, using a small hidden copy in
`~/.cache/build-a-brain/brains/` with only `brain.yml` and `vault/datasets/` (no
history, no other pages). The connection is remembered in your personal settings, so
`brain push-results` needs no arguments; it refreshes this machine's connections (`--id`
picks others), pushes only when something changed, and tries again if someone pushed in
between. A tool can call `brain push-results --add-group <group>` after submitting runs
(dftflow's `dftflow run` does). The Datasets list (`index.json`) is written by `brain site`, never
committed, so people pushing results never conflict.

The built-in export lists every process in the shared groups: label, process type,
state, dates, computer, the formula of a structure input, and scalar outputs (numbers and
strings, including the top level of Dict outputs). The Datasets dashboard shows them with
filters, a column chooser, CSV download and a Python snippet. To export other columns,
point the connection at your own function, `--exporter my_package.export:collect`,
called as `collect(settings, share)`; it returns the same structure and may describe its
columns in a `columns` list (key, name, unit, group, num, dp, def).

### A brain's files

```
brain.yml        settings: title, site address (base_url), sources, connections
brain.lock       what was last imported from each source (written only by brain)
vault/           the pages: an Obsidian vault and the site's content
.gitlab-ci.yml   publishes the site with GitLab Pages (brain runner / --site)
.brain/          local cache: source clones, the runner setup script (not committed)
public/          the built site (not committed)
```

## Licence

The Quartz template in `brain/quartz/` is Quartz 4.5.2 (MIT licence, `brain/quartz/LICENSE.txt`)
with added components (graph home page, top bar, Datasets dashboard).

## Undo an update or sync

`brain update` and `brain sync` now save a local checkpoint before changing the
brain. One update command is one action, even when it imports several sources or
only some sources succeed.

```bash
brain history
brain undo --dry-run
brain undo
```

Local undo restores the files changed by the most recent recorded update/sync,
including imported assets and `brain.lock`. It also restores the pre-sync Git
HEAD and staging state. Edits that existed before sync remain local edits, and
unrelated edits made afterward remain in place. If later edits overlap affected
files, or Git history/staging has changed, undo stops instead of overwriting them.
Repeated undo walks backward through recorded actions when their states still
match. It cannot undo actions from before checkpoints were installed.

A local undo does **not** undo a push on the server. The next sync may bring those
remote changes back. To reverse the changes you shared instead:

```bash
brain undo --shared --dry-run
brain undo --shared
# Review the corrective commit, then:
brain sync
```

Shared undo creates a new revert commit for the local commit made by the latest
sync. It preserves commits pulled from teammates, never force-pushes, and never
pushes automatically. It requires a clean working tree and stops if the revert
conflicts. A sync that only pulled changes has no local commit to reverse.
Finishing a previously conflicted merge is not treated as a new personal commit.

Checkpoints are stored in `.brain/history/`, outside the published vault and Git
history. They include private copies of tracked/unignored project files and vault
files, with identical content stored once. They do not modify upstream sources
or AiiDA databases. Generated `public/` output and source caches are excluded;
rebuild the site after undo. Keep `.brain/` ignored and do not delete its history
if you need recovery. There is no automatic retention/pruning yet.

Each undo saves another recovery checkpoint before restoring anything. Normal
command failures and merge conflicts are recorded and can be undone. If a process
is forcibly killed, inspect the PID in `.brain/history/operation.lock` and ensure
it is no longer running before removing that lock. An incomplete final checkpoint
requires manual recovery from the saved objects; do not guess a Git reset.
Symlinked content and non-file repository entries are rejected before the action.
Do not run Git or edit affected files concurrently with an update, sync or undo.
