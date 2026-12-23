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

**A brain is flat.** Every page sits in one folder; you define a few top-level **head
nodes** (projects, methods, tools, ...), pages belong to nodes through their front
matter, and the nodes below the head nodes form as the brain grows and pages connect.
Nothing has to be filed. See [A flat brain](#a-flat-brain).

- [Walkthrough: from nothing to a published brain](#walkthrough-from-nothing-to-a-published-brain)
- [A flat brain](#a-flat-brain): pages, nodes and private notes, with examples
- [If your brain is organised in folders](#if-your-brain-is-organised-in-folders)
- [Customising your brain](#customising-your-brain): tabs, logo, theme, home page, what each index.md is
- [When something goes wrong](#when-something-goes-wrong)
- [Reference](#reference): recipes, commands, publishing by hand, AiiDA, files

---

## Walkthrough: from nothing to a published brain

The steps below take a brain from nothing to a website that rebuilds after every change,
on GitLab (GitLab Pages) or GitHub (GitHub Pages), with AiiDA results on its Datasets
page. Examples use `gitlab.example.com` or `github.com`, the group or account `my-group`
and the brain `my-brain`: use your own.

### What you need

- **On your computer:** Python 3.10+, git, [Node.js](https://nodejs.org) 22+ (only to
  see the site locally), and a GitLab or GitHub account that can create repositories in a
  group or organisation (or your own account).
- **For the permanent website:** on GitHub, nothing more (GitHub Actions builds it). On
  GitLab, a Linux machine that stays on (a workstation or server) with
  [GitLab Runner](https://docs.gitlab.com/runner/install/) and Docker, and sudo on it,
  unless your GitLab already offers shared runners.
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

**On GitHub** skip these settings: `brain` cannot create a GitHub repository on its own.
Create an empty one first (on github.com: New repository, no README; or
`gh repo create my-group/my-brain --private`), then build with `--no-push` in step 4.

### Step 3. Write a recipe

A recipe says what goes into the brain. Start from the example, or copy this:

```bash
brain build --example > my-brain.yml
```

```yaml
name: my-brain                      # the GitLab project, and the local folder
title: My team's brain              # shown on the site
search_suggestions: [setup, results, methods]   # offered under the home page's search box

head_nodes:                         # the brain's top-level nodes, and what belongs in each
  - name: projects
    description: Our projects, one node each, with their results
  - name: methods
    description: How we work, from getting started on
  - name: tools
    description: Installing and using the software we use

sources:                            # wikis, repositories, folders, files
  - id: example
    url: https://gitlab.example.com/my-group/my-project.wiki.git
    label: My project wiki          # its name on the site
    exclude: [Sandbox, Drafts/]     # pages and folders not to import
    branch: main
    place:                          # optional: wiki folder or page -> node
      "Alpha/": projects/Alpha      # a node Alpha under projects (created for you)
      "Methods/": methods

applications:                       # software the team uses: its docs/ folder
  - id: tool
    url: https://github.com/me/my-tool.git
    label: My tool
    path: docs
    node: tools                     # optional: all its pages in one node
```

`place:` and `node:` are optional: pages without them start in no node, `brain update`
suggests one for each, and an AI assistant or you confirm them. If the recipe has no
`head_nodes`, `brain build` asks for them. More keys are in
[Recipe keys and options](#recipe-keys-and-options).

### Step 4. Build the brain

See what will happen, then build:

```bash
brain build my-brain.yml --dry-run
brain build my-brain.yml
```

This creates the folder `my-brain`, imports every source's pages into `vault/brain/`
(every other file into `vault/raw/`) with the nodes your rules give them, writes a page for
each head node, the home page and the contents page, and pushes to
`https://gitlab.example.com/my-group/my-brain.git`. GitLab
creates the project on that first push (where your GitLab allows it), using the sign-in
git already has: no token. If anything fails before the push, the folder is removed and
nothing is created on GitLab.

**On GitHub**, build it on your computer and push it to the empty repository you created:

```bash
brain build my-brain.yml --no-push
cd my-brain
git remote add origin https://github.com/my-group/my-brain.git
brain sync
```

### Step 5. Look at it on your computer

```bash
cd my-brain
brain site --serve                  # http://localhost:8080; Ctrl+C to stop
```

The first time, this installs Quartz's packages (a few minutes); later builds take
seconds. Open `vault/` in Obsidian to write pages in `vault/brain/`; link them with
`[[page]]`, and put them in nodes with `nodes: [...]` (see [A flat brain](#a-flat-brain)).
Then ask your AI assistant to "update the brain": it gives pages in no node their nodes
and makes new nodes from groups of connected pages (`AGENTS.md`).

While it runs, the site follows what you change: text, `nodes:`, `link:`, page names and the
nodes in `brain.yml`. Run `brain update` to also refresh the lists it writes in pages. Restart it
for a new theme or a change in `site/`.

### Step 6. Publish it permanently

#### On GitLab: GitLab Pages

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

#### On GitHub: GitHub Pages

GitHub Actions builds the site; no runner of your own is needed.

1. In the repository on GitHub: Settings → Pages → Source: **GitHub Actions**.
2. Set the site's address in `brain.yml`, without `https://`:

   ```yaml
   base_url: my-group.github.io/my-brain
   ```

3. Add `.github/workflows/pages.yml` to the brain:

   ```yaml
   name: Publish the brain
   on:
     push:
       branches: [main]
   permissions:
     contents: read
     pages: write
     id-token: write
   jobs:
     pages:
       runs-on: ubuntu-latest
       environment: github-pages
       steps:
         - uses: actions/checkout@v4
           with:
             fetch-depth: 0          # page dates come from git history
         - uses: actions/setup-python@v5
           with:
             python-version: "3.11"
         - uses: actions/setup-node@v4
           with:
             node-version: 22
         - name: Install build-a-brain
           env:
             TOKEN: ${{ secrets.BUILD_A_BRAIN_TOKEN }}
           run: |
             SPEC="git+https://github.com/sabrine-28/build-a-brain.git@main"
             if [ -n "$TOKEN" ]; then
               SPEC="git+https://x-access-token:$TOKEN@github.com/sabrine-28/build-a-brain.git@main"
             fi
             pip install "build-a-brain @ $SPEC"
         - run: brain check
         - run: brain site
         - uses: actions/upload-pages-artifact@v3
           with:
             path: public
         - uses: actions/deploy-pages@v4
   ```

4. **Only while build-a-brain's repository is private:** make a fine-grained token with
   read access to it (Settings → Developer settings → Fine-grained tokens, Contents:
   read-only), and add it to the brain's repository under Settings → Secrets and variables
   → Actions as `BUILD_A_BRAIN_TOKEN`.
5. `brain sync`. Watch the build under Actions; the site is then at
   `https://my-group.github.io/my-brain/`, rebuilt by every `brain sync`.

### Step 7. Share AiiDA results on the Datasets page

On the machine where your AiiDA profile runs, no clone of the brain is needed (the
brain's git URL can be on GitLab or GitHub):

```bash
pip install "build-a-brain[aiida] @ git+https://github.com/sabrine-28/build-a-brain.git"
brain connect aiida --repo https://gitlab.example.com/my-group/my-brain.git \
  --profile my-profile --user "Ada Lovelace" --group my-aiida-group
```

That saves the connection, writes your results, commits and pushes; the site rebuilds
with them. If it finds no runs, it says where it looked.

There are two ways to say which runs to share; each takes several values, and they can
be combined:

- `--group <label>`: the runs in an AiiDA group (`*` matches anything).
- `--dir <path>` (or `--directory`): the runs submitted from a folder or below it,
  whichever group they are in, for people who reuse a group name in several folders.
  AiiDA has no folders of its own: the workflow tool that submitted the runs records the
  folder on each one, and its export finds them again. A tool installed on this machine
  offers its export under the `build_a_brain.exporters` entry point (dftflow does), and
  build-a-brain uses it without being told. The built-in export reads groups only, so
  `--dir` is refused when no such tool is installed.

The same `--group` and `--dir` flags on `brain push-results` add runs later, including
runs that already exist; a folder already shared covers the folders below it.

**Nothing to share yet?** `--group`/`--dir` are optional. To only point this machine at a
brain, so that later runs of your workflow tool (which call `brain push-results` with the
group or folder just submitted) push there, configure it once:

```bash
brain connect aiida --configure --repo https://gitlab.example.com/my-group/my-brain.git \
  --profile my-profile --user "Ada Lovelace" [--exporter my_tool.export:collect]
```

This pushes only the connection (no results, and AiiDA need not be installed yet) and
remembers the brain in your personal settings. Run it again with another `--repo` to add
another brain: `brain push-results` pushes to all of them. Running it again for the same
brain updates the profile or name and keeps the groups and folders it already shares. Check it with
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
Where cron has no other way to sign in, use the brain's SSH address
(`git@gitlab.example.com:my-group/my-brain.git`, or `git@github.com:my-group/my-brain.git`)
for `--repo`.

### Step 8. Everyday use

| You want to | Do |
|---|---|
| Write or edit pages | Edit `vault/brain/` (in Obsidian or any editor), then `brain sync` |
| Bring in what changed in the sources | `brain update`, then `brain sync` |
| Add another wiki, repository or folder | `brain add <url or folder> --label "..."` (`--node <node>` puts all its pages in that node), then `brain sync` |
| Put pages in a node | `brain move <page>... --to <node>` (names or patterns such as `"Results-*"`; `--add-node <node>` adds a node and keeps the ones they are in), or add `nodes: [<node>]` to a page's front matter; or confirm a `suggested_nodes` |
| Make a new node | A page with `node: true` and `nodes: [<node>]`, or let your AI assistant make one from "Possible nodes" in `knowledge/tasks.md` |
| Add a head node | Add it under `head_nodes:` in `brain.yml` (or `brain build --configure --head-node "name: description"`), then `brain update` |
| Rename a page | Rename the file (in Obsidian or the file explorer), then `brain update`: links to it, its updates from its source, connections and, for a node, every page's nodes follow |
| Keep a note to yourself | Give it `private: true`: it stays on your computer, linked to the brain; `brain share <note>` publishes it |
| Harvest a PDF, spreadsheet or slides | Drop it in `vault/raw/`, then `brain update`: until a page uses it, it is listed under "Files to harvest" in `knowledge/tasks.md`, for your AI assistant (or you) to write a note page that summarises it |
| Get everyone else's changes | `brain sync` |
| Join a brain someone else made | `git clone <its git URL>`, `cd` into it, `brain sync` from then on |
| See what is waiting | `brain status` |

`brain update` never overwrites a page that was edited in the brain: it lists it
instead. A node's page (`node: true`) is never overwritten either, even if it came from a
source: its description is the brain's. If two people change the same lines, `brain sync` stops and names the files: fix
them and run `brain sync` again.

---

## A flat brain

A brain with head nodes is flat: every page sits in one folder, and the structure comes
from nodes and connections, not folders. People define the head nodes; everything below
them forms as the brain grows.

```
vault/
  index.md          home page (the graph)
  brain/            every page: what people write, what sources bring in, the node pages
    index.md        the Brain page
    <head node>.md  one page per head node in brain.yml
  raw/              every file that is not a page: attachments pages use (images, plots,
                    scripts) and material to harvest (PDF, Excel, slides)
  contents/         a directory of the brain (its list is written by brain update)
  database/         the Database page and AiiDA results
  private/          your private notes: this computer only, never committed or published
AGENTS.md           instructions for any AI assistant (CLAUDE.md etc. only point to it)
knowledge/tasks.md  what needs judgement, written by brain update (not committed)
```

**`vault/raw/` holds every file that is not a page.** Attachments that pages show or link
to (images, plots, scripts), and material dropped in to be harvested (a paper, a
spreadsheet of results, slides). A document no page uses yet is listed under "Files to
harvest" in `knowledge/tasks.md`: an AI assistant (or you) writes a note page for it,
with `harvested_from: raw/<file>`, a summary and key values, in the node it belongs to.
The note's path follows the file's folders, so you can keep both organised the same way:
`raw/project_1/source_files/report.pdf` gets `brain/project_1/source_files/report.md`.
Folders under `vault/brain/` are only for finding files: a page's place in the brain still
comes from its `nodes`, and moving it between folders changes nothing else.

**Papers that are not open access stay private.** A PDF in `vault/raw/` that looks like a
published paper (a DOI, a publisher, a copyright notice) but has no open-access licence
(Creative Commons, "open access") is moved by `brain update` and `brain sync` to the same
folders under `vault/private/`: it is never committed or published, and backing up
`vault/private/` keeps it. Both commands list the PDFs they moved (`--silent` leaves that
out). Your own documents (no DOI or publisher) are published as usual. If the check gets a
paper wrong, list it under `publish:` in `brain.yml`:

```yaml
publish: [raw/project_1/literature/some-paper.pdf]
```

A note about a private paper can still be a shared page: it cites the paper (title,
authors, DOI) with `harvested_from: private/<file>`, but does not link the file, which is
not on the site (`brain check` reports such a link). When the publisher reserves text and
data mining or AI-training rights, an AI assistant writes the citation only and leaves the
summary to a person.

Other files no page uses are listed under "Files no page uses". Replace a harvested file
with a new version and `brain update` lists it under "Files to harvest again", with the
note to update, until the note changes too.

**Nodes are pages, and a page joins them in its front matter.** A page can be in several
nodes, and nothing ever has to move. Three pages, from the top down:

`vault/brain/projects.md`, a **head node**. `brain` writes it from `head_nodes:` in
`brain.yml`; add text if you like:

```markdown
---
title: Projects
node: true
---

Our projects, one node each, with their results.
```

`vault/brain/Alpha.md`, a **node below it**, written by a person (or by an AI assistant
when it makes a "Possible node" a node):

```markdown
---
title: Project Alpha
node: true                  # this page is a node
nodes: [projects]           # it sits under Projects
description: Project Alpha: its plan, the measurements so far and what they show
---

Everything about Project Alpha. Start with [the plan](brain/Alpha-plan.md).
```

`brain update` adds its page list at the bottom (the nodes below it, then its pages, then
suggestions), between `<!-- brain:pages start -->` and `<!-- brain:pages end -->`; never
edit that part.

`vault/brain/notes.md`, an **ordinary page** in that node:

```markdown
---
title: Alpha notes, December runs
nodes: [Alpha]              # in Alpha, and so under Projects
---

The second batch of measurements agrees with the first within 2 %.
See [the results summary](brain/Alpha-results.md).
```

Variations:

| You want | Front matter |
|---|---|
| A page in several nodes | `nodes: [Alpha, methods]` |
| A node under several nodes (e.g. Imaging, under methods and tools) | `node: true` and `nodes: [methods, tools]` |
| A page in no node yet | leave `nodes:` out: it still shows in the brain, and `brain update` may add `suggested_nodes: [Alpha]` |
| Confirm a suggestion | move it from `suggested_nodes:` to `nodes:` |
| Reject a suggestion | delete it from `suggested_nodes:`: it is not suggested again |
| Keep a page to yourself | `private: true` (see below) |

### How nesting and links work

Three settings at the top of a page do everything:

| Setting | What it does |
|---|---|
| `node: true` | This page is a node: other pages can go under it |
| `nodes: [Alpha]` | This page, or node, goes under Alpha |
| `link: [Beta]` | Draws a line between this page and Beta. Neither moves |

Names are file names without `.md`, not titles: `Alpha-tests.md` is `Alpha-tests`. Capitals
do not matter.

**Nesting.** Each page names the one directly above it. For this:

```
Projects                  a head node, in brain.yml
└── Alpha
    └── Alpha tests
        └── Test 3
```

| File | Its front matter |
|---|---|
| `Alpha.md` | `node: true` and `nodes: [projects]` |
| `Alpha-tests.md` | `node: true` and `nodes: [Alpha]` |
| `Test-3.md` | `nodes: [Alpha-tests]` |

`Test-3.md` holds nothing, so it needs no `node: true`.

**What happens when…**

| You write | Result |
|---|---|
| `nodes: [Alpha, Alpha-tests]`, where one is under the other | Shown under the deepest one only (Alpha tests), with one line in the graph. The page still counts as part of Alpha |
| `nodes: [Alpha, methods]`, in separate branches | Shown in both |
| Two nodes that name each other in `nodes:` | Linked, not nested |
| A node that names another, which does not name it back | It goes under it |
| `nodes:` on a head node | Head nodes stay at the top, so it is drawn as a link |
| `nodes:` with a page that is not a node | Nothing nests: it is listed under "Unknown nodes" in `knowledge/tasks.md`. Add `node: true` to that page, or use `link:` |
| Nodes under each other in a circle | None gets a place, and `brain update` tells you which |
| `node: true` without `nodes:` (not a head node) | A node on its own, under no head node, until you give it `nodes:` |

**Links.** Write `link:` on one of the two pages only, or run `brain link Alpha Beta`.
`brain update` lists each on the other under **Linked to**. To remove a link, delete the name
from the page that has it.

**Which one?** `nodes:` for "belongs to", `link:` for "has to do with".

**Lines in the graph:**

| Line | Comes from |
|---|---|
| Solid | `nodes:`, `link:`, a link in a page's text, or a reviewed connection |
| Dashed | A suggestion from shared words. Nobody has confirmed it |
| None | A link in the text, or a reviewed connection, to a node further up the page's own branch: the nesting shows it already. `link:` always draws a line |

Run `brain update` after changing any of these. A page that still uses `part_of:` (what older
versions used for a node's place) is changed to `nodes:`.

**Pages in no node are normal.** They appear in the brain, with no lines, until they
connect to something. `brain update`:

- suggests a node for a page in none, from shared words (`suggested_nodes`); a suggestion
  someone deletes is not made again;
- lists groups of pages that link to each other or share many words, and that no node
  holds yet, as **Possible nodes** in `knowledge/tasks.md`: an AI assistant or a person
  makes a group a node if it is one topic;
- adds a **Related** list to each page (shared words, computed locally, no AI model);
- writes each node's page list (the nodes below it, then its pages, then suggestions),
  the Brain page and the contents page.

On the site, nothing looks different: the explorer shows each node as a folder (a page
in two nodes is in both), breadcrumbs follow a page's first node, and the home graph
groups pages by head node. Pages in no node float in the middle. Suggested lines (related
pages, suggested nodes) are dashed; links (in the text or `link:`), reviewed connections
(`knowledge/relationships.json`) and confirmed nodes are solid. `graph: {links: false}`
in `brain.yml` draws only reviewed connections and nodes.

Click or hover a page in the graph to light up its way through its nodes to the main one,
everything under it, and its `link:` lines. Its other connections stay in the background
and are listed in the panel that opens.
**Hide suggested lines**, under the graph, hides the dashed ones in your browser.

The sidebar and breadcrumbs follow nodes, whatever folders pages sit in under
`vault/brain/`. To browse the folders instead (for example notes kept in the same folders
as their files in `vault/raw/`), set `sidebar: directories` in `brain.yml`; the graph and the
node page lists still follow nodes.

**Reviewed connections** are typed links between pages, each with a reason, kept in
`knowledge/relationships.json`:

```json
[{"source": "brain/Alpha-results.md", "target": "brain/Alpha.md",
  "type": "result-of", "reason": "Records the measurements of Project Alpha."}]
```

`brain update` writes each page's connections as its **Knowledge connections** section
(never edit it), and they follow pages that are moved or renamed. `brain check` checks that
every link and connection resolves, that each connection has a type and a reason, and that
pages have titles; CI runs it before building the site, so a broken brain is not published.

**Renaming and deleting pages.** Nothing needs fixing by hand:

| What happens | What follows |
|---|---|
| You rename a page by hand (in Obsidian or the file explorer), then run `brain update` | Links to it in every page, its record in `brain.lock` (so updates from its source still reach it), reviewed connections, and a redirect from the old name. `brain update` recognises the page by its text; a page renamed and edited in the same go looks like a new page, and links to its old name need fixing by hand |
| You rename a node's page by hand, a head node's included | All of the above, plus every page's `nodes:` and `link:`, the head node's name in `brain.yml`, and `node:`/`place:` rules |
| You delete a node's page | The next `brain update` takes the node out of its pages' `nodes:` and `link:`, and out of the sources' `place:` and `node:` in `brain.yml` (a head node: remove it from `head_nodes:` too); they keep their other nodes, or get suggestions |
| The source renames a page | The brain's copy follows (no duplicate); it keeps its name and nodes here |
| The source deletes a page | It is kept and listed; `brain update` asks whether to remove it (No by default) |

Obsidian also updates links itself when you rename there.

**Private notes.** Give any page you write `private: true`:

```markdown
---
title: My notes on the next Alpha runs
private: true
nodes: [Alpha]
---
```

The next `brain update` or `brain sync` moves it to `vault/private/`, which git ignores:
it is never committed, pushed or published. In your own brain (`brain site --serve`) it
shows with its links and nodes, drawn with a dashed ring; nobody else sees it, and shared
pages never list it. When it is ready, `brain share <note name>` makes it a normal page,
and the next `brain sync` publishes it. Private notes live on that computer only.

Documents can be private too: drop a PDF, spreadsheet or slides into `vault/private/` and
`brain update` lists it under "Files to harvest", marked private. Its note page is written
in `vault/private/` with `private: true` (and `harvested_from: private/<file>`), so the
document and its summary both stay on your computer.

## If your brain is organised in folders

If your brain keeps its pages in folders (`vault/nodes/<name>/...`, or one folder per
source), `brain flatten` turns it into a flat brain once. `brain update` says so when it
meets one. `brain undo` puts everything back at any step.

1. Update build-a-brain and get the brain up to date:

   ```bash
   pip install -U "build-a-brain @ git+https://github.com/sabrine-28/build-a-brain.git"
   cd my-brain
   brain sync
   ```

2. Describe the brain in `brain.yml`: its head nodes, and (optional) where each source's
   pages go. Keep each source's `id`, `url` and `folder` as they are:

   ```yaml
   head_nodes:                  # your top-level nodes, and what belongs in each
     - name: projects
       description: Our projects, one node each, with their results
     - name: methods
       description: How we work, from getting started on
     - name: tools
       description: Installing and using the software we use
     - name: infrastructure
       description: The computers we run on, and how the tools are set up there

   sources:
     - id: my-project-wiki      # already there: keep id, url, folder, label
       url: https://gitlab.example.com/my-group/my-project.wiki.git
       folder: my-project
       label: My project wiki
       node: methods            # optional: pages no rule below matches go here
       place:                   # optional: wiki folder or page -> node
         "Alpha/": projects/Alpha         # a node Alpha under projects (created for you)
         "Beta/": projects/Beta
         "Installation/": tools
         "Servers/": infrastructure
     - id: my-tool              # a repository's docs, all in one node
       url: https://github.com/me/my-tool.git
       folder: applications/my-tool
       node: tools
       mirror: true             # nobody edits it here: always follow the source
   ```

   `node:` and `place:` are optional. Without them, imported pages start in no node:
   `brain update` suggests a node for each (`suggested_nodes`), and an AI assistant or you
   confirm them. They only save that work where you already know where a whole wiki
   folder belongs.

3. See what will change, then flatten:

   ```bash
   brain flatten --dry-run
   brain flatten
   ```

   Every page moves into `vault/brain/` and every other file (attachments, and anything left in an old `vault/sources/`) into `vault/raw/`, where files to harvest already are; links,
   `brain.lock` (so `brain update` keeps refreshing pages from their source) and
   `knowledge/relationships.json` follow. Folders under `vault/nodes/` become nodes, with
   the pages in them as members; the rules above give the other pages their nodes; pages
   with neither are in no node. Pages keep their file names; when two pages have the same
   name (without case), the second is named after its title
   (`Results-of-the-second-batch.md`), or, if that is taken too, `<node> - <title>.md`
   (`Alpha - Results.md`). `--dry-run` lists them; rename any you like afterwards.

4. Look at it (`brain site --serve`), then ask your AI assistant to "update the brain": it
   puts pages in no node into nodes and makes the "Possible nodes" in `knowledge/tasks.md`
   nodes where they are one topic.

5. Share it: `brain sync`.

---

## Customising your brain

A brain's content and settings live in two places, both committed with the brain, so the
published site (built by CI) looks the same as yours:

- **`brain.yml`**: what the brain is: its title, address, head nodes, tabs and a few
  display choices.
- **`site/`**: how the site looks. `brain site` and `brain update` create it with
  build-a-brain's default files; edit them, or replace them with
  `brain site --customize <file>`.

### In `brain.yml`

| Key | What it changes | Example |
|---|---|---|
| `title` | The site's name, top left and in the browser tab | `title: Our team's brain` |
| `base_url` | Where the site is published, without `https://` | `base_url: my-group.github.io/my-brain` |
| `theme` | An Obsidian community theme for the site (see [Themes](#themes)). `brain site --theme` writes it | `theme: Pink Muted Rose` |
| `head_nodes` | The brain's top-level nodes (see [A flat brain](#a-flat-brain)) | |
| `tabs` | The tabs in the top bar: how many, their names, their order and the page each opens (a path in `vault/`, without `.md`). Without it: Brain, Contents and Database | see below |
| `sidebar` | `nodes` (default): the sidebar and breadcrumbs follow nodes; `directories`: the folders under `vault/brain/` | `sidebar: directories` |
| `graph` | `{links: false}`: the home graph draws reviewed connections and nodes only, not every link | `graph: {links: false}` |
| `search_suggestions` | Words offered under the home page's search box | `search_suggestions: [setup, results]` |
| `site_folder` | Use site files kept somewhere else (e.g. shared by several brains) instead of `site/` | `site_folder: ../shared-site` |
| `publish` | PDFs to share although they look like papers without an open-access licence | `publish: [raw/paper.pdf]` |

```yaml
tabs:
  - Brain: index                 # the home page, with the graph
  - Projects: brain/projects     # a node: this tab is also lit on the pages in it
  - Contents: contents/index
  - Database: database/index
```

A tab's name can also be changed without `tabs:` by changing the `title:` of the page it
opens.

### In `site/`

| File | What it changes |
|---|---|
| `custom.scss` | Your own colours, fonts and anything else in CSS, applied on top of a [theme](#themes) if there is one: `brain site --customize <file>.scss` |
| `quartz.config.ts` | Quartz's settings: the `theme` section's colours and fonts, analytics, plugins |
| `quartz.layout.ts` | What is on each page: the sidebar's search and explorer, the local graph, the table of contents, backlinks, breadcrumbs. Also the top bar and the home page, below |
| `logo.svg` or `logo.png` | The logo top left (optional; without one, the built-in mark): `brain site --customize logo.png` |

#### Colours

Colours are CSS variables, each with a light-mode and a dark-mode value:

| Variable | Used for |
|---|---|
| `--light` | Page background |
| `--lightgray` | Borders, dividers |
| `--gray` | Muted text, graph links |
| `--darkgray` | Body text |
| `--dark` | Headings, strong text |
| `--secondary` | The accent: links, the site title, the current tab, and on the home page the buttons, the graph's colours and the built-in logo |
| `--tertiary` | A second accent: hovered and visited links, the logo's lines |
| `--highlight` | Background behind highlighted blocks |
| `--textHighlight` | `==marked==` text |

To change a brain's colour scheme, `--secondary` (and `--tertiary`) is usually enough.

Where they are set, each overriding the one before, so your files always win:

1. build-a-brain's defaults (green);
2. the `theme` section of `site/quartz.config.ts` (`colors.lightMode` and `colors.darkMode`);
3. `site/custom.scss`, applied last:

```scss
:root { --secondary: #c0392b; --tertiary: #e67e22; }                      /* light mode */
:root[saved-theme="dark"] { --secondary: #ff7b6b; --tertiary: #ffb36b; }  /* dark mode */
```

Set colours in one of the two files: if both set the same colour, `custom.scss` wins.
For a whole theme, see [Themes](#themes). `brain` never changes colours in your files.

#### Themes

`brain site --theme "<name>"` gives the site an Obsidian community theme, with
[`@quartz-themes/core`](https://github.com/saberzero1/quartz-themes) converting the theme
for Quartz each time the site is built:

```bash
brain site --theme "Pink Muted Rose"     # saved as `theme:` in brain.yml
brain site --serve                       # look at it
brain site --theme none                  # back to Quartz's own colours
```

`<name>` is a theme's name in [Obsidian's theme list](https://community.obsidian.md/themes).
Capitals, spaces and dashes do not matter: `"Pink Muted Rose"` and `pink-muted-rose` are the
same theme. It can also be `owner/repo` (a theme outside the list, e.g.
`kepano/obsidian-minimal`), a URL to a `theme.css`, or the path of a `theme.css` (relative to
the brain). Because the theme is in `brain.yml`, CI builds use it too.

Themes are not taken from the quartz-themes repository's `themes/` folder. The plugin looks the
name up in Obsidian's own list of community themes
([`community-css-themes.json`](https://github.com/obsidianmd/obsidian-releases/blob/master/community-css-themes.json))
and downloads the theme's real `theme.css`, from the
[Obsidian theme archive](https://github.com/saberzero1/obsidian-theme-archive) (which keeps
every published version, so a site keeps building if a theme is later removed) or else from the
theme's own repository.

Your own CSS goes on top of a theme: put it in a file and run
`brain site --customize my-overrides.scss` (it replaces `site/custom.scss`), or edit
`site/custom.scss`. It is applied after the theme, so it wins:

```scss
body { --secondary: #c0392b; }   /* the accent: links, the graph's colours */
```

Write `body`, not `:root`, to override the accent: a theme sets it on `body`.

If `site/custom.scss` already has styles of your own (more than the default), `--theme`
says so: they stay on top, so you get a mix of the theme and your own fonts, colours and
layout. To see the theme alone, delete `site/custom.scss`; the next build writes the
default again.

What to know:

- **Needs Node 22+ and a network connection the first time.** `@quartz-themes/core` is
  installed once into `~/.cache/build-a-brain/quartz-themes-core`, and each theme is cached
  in `~/.cache/build-a-brain/quartz-themes` for 24 hours (builds then work offline). The
  cache is safe to delete. Set `BUILD_A_BRAIN_CACHE` to keep it elsewhere.
- **A pinned version, installed without its scripts.** brain installs one exact version of
  `@quartz-themes/core` (`THEME_VERSION` in `brain/site.py`) with `npm install --ignore-scripts`,
  so a new release is only used once build-a-brain moves to it, and nothing it ships runs at
  install time.
- **What a theme can fetch.** Only the theme's name goes out when it is downloaded; your
  notes never do. Some themes load fonts or images from the internet when the site is opened,
  which tells that host a page was viewed. A private brain gets a note about this.
- **The accent follows the theme.** `--secondary` (links, the home graph's colours) is set
  to the theme's accent colour (`--text-accent`), so the graph is recoloured too.
- **Themes are written for Obsidian.** Most convert well, but some details can differ, such
  as spacing in notes and fonts a theme picks by operating system.
- **Light and dark.** A theme with only one mode still shows the light/dark button.
- **Not the same as downloading a theme file.** The `themes/<name>/_index.scss` files in
  the quartz-themes repository are an older, frozen format for Quartz 4. Copied into
  `custom.scss` they keep their fonts but not their colours, so use `--theme` instead.

How it works: Quartz 4's own styles do not use CSS layers, but `@quartz-themes/core` expects
them to be in a layer named `quartz-base` below its own. With a theme, a build puts them there
(`componentResources.ts`), then the theme, then `site/custom.scss`.

`custom.scss` normally starts with `@use "./base.scss";`, which loads the site's main styles
(layout, fonts, text). A file without that line, such as a theme written as plain CSS, is
built with it added at the top, so the site keeps its layout; your file is left as it is.

In `site/quartz.layout.ts`:

```ts
const topNav = Component.TopNav({
  ...
  align: "left",                 // where the tabs sit: "left", "center" or "right"
})
...
Component.BrainHome({
  ...
  legend: true,                  // the buttons for each head node under the graph
  stats: true,                   // the line counting pages and connections
  shortcuts: ["bookmarks", "recent"],   // rows of links under the search box
})
```

`shortcuts` can list `"bookmarks"` (pages starred with the ☆ button at the top of each
page), `"recent"` (the last pages visited) and `"frequent"` (the most visited), in any order,
or `[]` for none. They come from each reader's own browser: personal, never shared, and
gone if the browser's data is cleared.

How `site/` behaves:

- Every build uses it: `brain site` on your computer straight away, and CI for the
  published site once the files are shared with `brain sync`.
- Your files take precedence over build-a-brain's: nothing needs switching on.
- A file you never changed follows build-a-brain: when build-a-brain's default improves,
  `brain update` or `brain site` updates it. A file you changed is yours and is never
  overwritten.
- Delete a file to go back to the default: the next build writes it again.
- `brain` still fills in the title, the address, the tabs and the node data in your files
  (never colours or styles).
  If your file has no line for one of them, the build carries on and says what it could
  not set.

### What each `index.md` is

A folder's `index.md` is that folder's own page: the site serves it at the folder's address,
and its `title` names the folder in the sidebar and the breadcrumbs. A brain has four:

| Page | What it is |
|---|---|
| `vault/index.md` | The home page: the graph, the search box and the shortcuts, opened by the Brain tab. Text you write in it appears under them |
| `vault/brain/index.md` | The Brain page: the top of the brain in the sidebar, listing the head nodes (written by `brain update`) |
| `vault/contents/index.md` | The Contents tab's page: a directory of the brain (written by `brain update`); its `title` names the tab, and text above the directory is yours |
| `vault/database/index.md` | The Database tab's page, with the results dashboard; its `title` names the tab |

Nodes are not `index.md` pages: a node is `vault/brain/<name>.md`. Don't delete the four
pages above; `brain update` writes the Brain and contents pages again if they are missing.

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
| A page you excluded is still in the brain | It was edited in the brain, so `brain update` kept it | Delete it in `vault/` if you don't want it, then `brain sync`; `brain update` won't bring it back |

---

## Reference

### Recipe keys and options

`brain build` takes a recipe, command-line options, or both:

```bash
brain build my-brain \
  --repo https://gitlab.example.com/my-group/my-project.wiki.git \
  --application https://github.com/me/my-tool.git \
  --source ~/papers/review.pdf
```

| Option | Recipe key | What it adds |
|---|---|---|
| `<name>` | `name:` | Repository and folder name |
| `--title` | `title:` | Name shown on the site (default: the name) |
| `--repo` | `sources:` | A wiki or repository: its pages go into `vault/brain/`, every other file into `vault/raw/` |
| `--application` | `applications:` | Docs of software the team uses, under `applications/<name>/`: the repository's `docs/` folder if it has one (its README becomes the application's page), else all of it. `path:` picks another folder; `path: .` takes all of it |
| `--source` | `sources:` | A local folder or file. On the command line a file goes under `files/<name>/` |
| `--site` | `site:` | Where the site is published; also writes the GitLab Pages CI file |
| `--group` | `gitlab_group:` | Another account or group than your setting |
| `--no-push` | | Build on your computer only |
| | `exclude:` (per source) | Pages (`Sandbox`), folders (`Drafts/`) or patterns (`Notes/*`) not to import, now or in later updates |
| `--head-node "name: description"` | `head_nodes:` | The brain's top-level nodes (asked for if none are given). The brain is then flat: see [A flat brain](#a-flat-brain) |
| | `paths:` | Folder names: `contents`, `database` (these are the defaults) |
| | `node:` (per source) | The node all its pages belong to (`nodes: [<node>]`) |
| | `place:` (per source) | Source folder or page -> its node, e.g. `"Alpha/": projects/Alpha` (Alpha, a node under projects, is created if needed); pages without a rule or `node` are in no node, which is fine |
| | `mirror: true` (per source) | Always follow the source: edits here are overwritten, pages deleted there are removed |
| | `search_suggestions:` | Words offered under the search box on the home page |

The command line wins for name, title, site and group; sources from both are added
together. AiiDA results are not part of `brain build`: connect them afterwards, where
AiiDA runs, with `brain connect aiida --repo <the brain's git URL>` (step 7). Local paths in a recipe are relative to the recipe file. A source can
also have `branch:`, `label:`, `id:`, `path:` and `exclude:`.

`exclude`: `Page` leaves out one page, `Folder/` a whole folder (a page named like the
folder stays unless listed too), and `*` patterns match page names and file paths. Case,
spaces and hyphens are matched as GitLab does. Adding a page to `exclude` later removes
the brain's copy at the next `brain update`, unless it was edited in the brain (then it
stays, as the brain's own page). Links to a page left out go to its page on the source's
website (the wiki, GitHub or GitLab) instead of breaking.

### Building step by step instead

```bash
brain init my-brain --title "My brain"       # an empty brain (a git repository)
cd my-brain
brain add https://gitlab.example.com/my-group/my-project.wiki.git --label "Project wiki" --exclude Sandbox
brain add ~/papers                           # a folder of Markdown, PDFs, images
git remote add origin <git URL>
brain sync
```

### Merging two brains

```bash
brain merge team-brain my-brain team-brain --dry-run   # what would happen; changes nothing
brain merge team-brain my-brain team-brain             # my-brain goes into team-brain
brain merge team-brain my-brain both-brain             # both go into a new brain
brain merge team-brain my-brain both-brain.yml         # the same, with its settings in a recipe
```

Either brain can be a git URL instead of a folder:

```bash
brain merge team-brain https://gitlab.com/ada/my-brain.git team-brain
brain merge <url-1> <url-2> both-brain     # a new brain from two repositories
brain merge <url-1> <url-2> <url-1>        # into the first: cloned to ./<its name> (or --dir)
```

A URL is cloned with the Git sign-in you already have, to a temporary folder that is removed
afterwards; its repository is not changed. If the host is a URL, its clone stays on your
computer with the merge in it, not pushed: look it over there, then `brain sync`. A clone
holds what was pushed, so not private notes, nor edits nobody synced.

The third name is the host. It is one of the two brains, or a new one, which is made as
`brain build` makes one: with `--title`, `--head-node`, `--site`, `--group`, `--dir` and
`--no-push`, or a recipe with `name`, `title`, `site`, `gitlab_group`, `head_nodes` and
`paths`, in its own new repository if `brain config` has a GitLab address and group. A
brain that is not the host is only read. Both must be flat (`brain flatten`). If they are
shared, run `brain sync` in both first.

| In both brains | In the host |
|---|---|
| The same page | Kept once, in the nodes of both |
| Different pages with one name | Both kept: the incoming one becomes `<name>-<its brain>`, and links to it follow |
| A page deleted in the host, unchanged in the other | Stays deleted; listed |
| A node with the same name | One node with the pages of both. If both node pages say something, the incoming text becomes a page in the node |
| The same wiki or repository | One source, its pages kept once; a copy edited in the incoming brain is kept beside the host's |
| AiiDA results of the same person | Joined, run by run, and the groups shared from both; results from two AiiDA profiles are kept as two files |
| The database page | The host's text, or the other's if the host's has only the standard text; if both were written in, both are kept |
| The same file in `vault/raw/` | Kept once; different files with one name are both kept |

The site keeps the host's look: its title, theme, sidebar, tabs and `site/` stay as they are,
and none of the other brain's are taken over. A new host starts with the standard look.

Head nodes, sources, connections and reviewed connections are added to the host's. Private
notes stay in `vault/private/`. Files the incoming brain's git ignores are left out.

**New nodes.** Groups of related pages that only come together in the merge, and that no node
holds, are offered as nodes: at a terminal you are asked for a name (Enter for no),
`--new-nodes` makes them all, and otherwise they are only listed. They are found by links and
shared words, so look at them before saying yes. These and the pages with the same name are
listed in `knowledge/merged-<brain>-<date>.md`, for you or an AI assistant to decide.

A merge into an existing brain is not committed: look it over, then `brain sync`, or
`brain undo`. Merging the same brain again brings in what is new there; a page that changed
there since the last merge is kept beside the host's older copy.

### Commands

| Command | What it does |
|---|---|
| `brain merge <one> <two> <host> [--new-nodes] [--dry-run]` | Joins two brains, into one of them or into a new one. See [Merging two brains](#merging-two-brains) |
| `brain build <recipe or name> ...` | Makes a new brain in a new repository in one step. `--head-node "name: description"` (repeatable, or `head_nodes:` in the recipe; asked for if none) organises it by head nodes |
| `brain build --configure [--head-node "name: description"]...` | For an existing brain: adds head nodes (asks for them if none are given; Enter keeps the ones in `brain.yml`) and creates what they need: their pages, the contents page, `vault/raw/` and `AGENTS.md` with pointer files for Claude, Copilot and Gemini. Never removes a head node or overwrites a page |
| `brain flatten [--dry-run]` | Turns a brain organised by folders (`vault/nodes/...`) into a flat one: every page into `vault/brain/`, every other file into `vault/raw/`, folders into nodes, the pages in them their members. Links, `brain.lock`, `place` rules and connections follow. Undo with `brain undo` |
| `brain share <note>` | Makes a private note (`vault/private/`) a normal page in `vault/brain/`; the next `brain sync` publishes it |
| `brain config [<key> <value>]` | Your settings: `gitlab`, `group`, `pages` (Pages domain), and an optional CI `runner_tag` |
| `brain init <folder>` | Creates an empty brain: `brain.yml`, `vault/` with a home page and a Datasets page, Obsidian settings, a first commit |
| `brain add <url, folder or file>` | Imports a source into a **new** vault folder (`--path docs` for one folder of it, `--exclude` for pages not to import) and links it from its parent folder's page or the home page (`--no-link` skips that). Changes no existing page except adding that link |
| `brain update [<id>]` | Brings in changes from sources and connected databases (all by default). See below |
| `brain update --new-only` | Adds only a source's new pages; refreshes nothing |
| `brain move <page>... --to <node>`, `--add-node <node>` or `--none` `[--dry-run]` | Flat brain: puts pages (names, or patterns such as `"Convergence-*"`) in that node (`--to` again for several), replacing the nodes they are in; `--add-node <node>` instead adds a node and keeps the ones they are in, `--none` takes them out of all. For a node's page, the nodes it sits under (also `nodes:`); a node cannot go under itself. Nothing moves on disk |
| `brain link <page> <page>... [--remove]` | Flat brain: connects a page or node to others with a line, without putting it under them; `--remove` takes it away |
| `brain move <path> <dest> [--dry-run]` (folder brain) | Moves or renames a page, file or folder in `vault/`: into `dest` if it is an existing folder (or ends with `/`), else to that new path. Rewrites links to it in every page (and its own relative links), keeps its record in `brain.lock` so `brain update` still refreshes it, updates `knowledge/relationships.json` if there is one, and keeps the old path as a redirect in `brain.lock`. Undo with `brain undo` |
| `brain add <url or folder> --node <node> [--mirror]` | Imports with every page in that node (a flat brain; in a folder brain, into `vault/nodes/<node>/<folder>/`); `--mirror` makes the source always win (see below) |
| `brain prune [<id>] [--dry-run]` | Removes pages deleted in their source that were not edited here, are not linked from other pages and have no typed connections; lists the rest and why. Undo with `brain undo` |
| `brain remove <id>` | Forgets a source. Its pages stay in the brain |
| `brain connect aiida --profile P --user "First Last" [--group G...] [--dir PATH...]` | Connects an AiiDA profile in a cloned brain; `brain update` then writes that person's runs to the Datasets page |
| `brain connect aiida --repo <url> ...` | The same without a clone: connects, writes the results, commits and pushes |
| `brain connect aiida --configure --repo <url> --profile P --user "First Last"` | Only saves the connection and remembers the brain on this machine; groups and folders come later with `brain push-results --group` or `--dir` (a workflow tool can call it after submitting runs) |
| `brain push-results [--repo <url>] [--group G...] [--dir PATH...]` | Refreshes and pushes this machine's AiiDA results to every brain it is connected to (or one), without a clone (e.g. from cron); `--group`/`--dir` share more runs first, by AiiDA group or by the folder they were submitted from |
| `brain sync` | Commits your changes, pulls everyone else's, pushes. If two people changed the same lines, it stops and lists the files; fix them and run it again. `brain.lock` and the sections `brain` writes in pages are joined without asking |
| `brain check` | Checks that every link and reviewed connection resolves, connections have a type and a reason, and pages have titles. Fails if not; the CI file runs it before building the site |
| `brain site [--serve]` | Builds the website into `public/`: a top-bar tab per vault folder, the graph home page, the Datasets dashboard |
| `brain site --theme <name>` | Gives the site an Obsidian community theme (saved in `brain.yml`); `--theme none` removes it. See [Themes](#themes) |
| `brain site --customize <file>` | Uses your own `.scss` or `.css` as `site/custom.scss`, or a `quartz.config.ts`, `quartz.layout.ts` or logo |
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
| Page deleted | — | Kept, marked as deleted, listed under "Deleted in the source" in `knowledge/tasks.md`. Run at a terminal, `brain update` lists the ones that could go (not edited, not linked, no connections) and asks whether to remove them now (No by default); `brain prune` removes them later |

A source with `mirror: true` in `brain.yml` (or `brain add --mirror`) always follows the
source: changes overwrite the brain's copy even if it was edited, and pages deleted in the
source are removed. Use it for things nobody edits in the brain, such as a tool's docs.
Turned on for a source already imported, the next `brain update` brings in what it had kept
as edited. A node's own page stays the brain's, also then.

`brain update` also repairs links that lead nowhere. In imported pages, links to files of
the source's repository that were not imported (`../examples/input.toml`) go to the file on
its website. Links to a page a `mirror: true` source deleted become plain text, and links to
an imported page renamed and edited in the brain follow it. For a page you deleted yourself
it asks first (No by default). Links and node names that differ from a page's file name only
in capitals are corrected: Windows and macOS do not mind, the site does.

Pages are found by where they came from, not by where they are: with `brain move`, or
moved by hand (in Obsidian), a page keeps its `source` and `source_path` front matter, and
`brain update` finds it there. Links in refreshed pages point at where the linked pages
are now.

In a flat brain, a page new in the source goes into `vault/brain/` (a file into
`vault/raw/`), and gets its nodes, in this order:

1. from a rule in the source's `place` setting in `brain.yml`, e.g.
   `place: {"Troubleshooting/": software/troubleshooting}` (a folder, a page name or a `*`
   pattern, matched as for `exclude`; the value is a node, or a path of nodes);
2. from the pages beside it: if the other pages from its folder in the source are all in
   the same nodes, it joins them;
3. the source's `node:`;
4. otherwise none: it is a page in no node, and `brain update` suggests one.

A page that is already in the brain keeps its nodes when it is refreshed from its source.
`place` and `node` apply on every `brain update`: change them in `brain.yml` and the
imported pages follow. A page whose nodes someone changed (by hand, `brain move`, an AI
assistant) keeps them.

In a brain organised in folders, a page new in the source is placed,
in this order:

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
      "Alpha/": nodes/projects/Alpha       # this wiki folder goes here
      "Software": nodes/software           # and this page here
  - id: my-tool
    url: https://github.com/me/my-tool.git
    folder: my-tool
    node: software
    mirror: true                           # nobody edits these here: always follow the source
```

Pages that need judgement (no rule, no `node`) go to `inbox/` and the task list.

### Brains organised in folders

A brain organised in folders keeps its pages in `vault/nodes/<name>/` folders until
`brain flatten`.
They are organised by head nodes too: top-level sections, set in `brain.yml` with a
description of what belongs in each.

```yaml
head_nodes:
  - name: projects
    description: Our projects, one folder each, with their results
  - name: tools
    description: Installing the software we use, with links to how it is used
```

```
vault/
  index.md          home page
  nodes/<name>/     one folder per head node: all part of the one brain (the Brain tab)
  contents/         a directory of the brain (its list is written by brain update)
  database/         the Database page and AiiDA results
  raw/              files to harvest (PDF, Excel, slides): not pages; each gets a note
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
  node), files in `raw/` without a note, new head nodes with no pages yet, and
  attachments no page uses.

Folder names are set in `brain.yml`:

```yaml
paths:
  contents: contents    # a brain without this setting: guide
  database: database    # a brain without this setting: datasets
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

`brain update` brings `AGENTS.md` up to date when `brain` has a newer version of it, unless
someone changed the file. To take the newest one anyway, delete it and run `brain update`.

Sections between `<!-- brain:... start -->` and `<!-- brain:... end -->` (and `knowledge-connections`
sections written by a brain's own script) are generated: they never make an imported page count as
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
brain connect aiida --profile my-profile --user "Ada Lovelace" --group my-group
brain update        # writes vault/datasets/aiida/ada-lovelace.json and .md
brain sync
```

`--repo` (step 7) does the same without a clone, using a small hidden copy in
`~/.cache/build-a-brain/brains/` with only `brain.yml` and `vault/datasets/` (no
history, no other pages). The connection is remembered in your personal settings, so
`brain push-results` needs no arguments; it refreshes this machine's connections (`--id`
picks others), pushes only when something changed, and tries again if someone pushed in
between. A tool can call `brain push-results --group <group>` or `--dir <folder>` after submitting runs. The Datasets list (`index.json`) is written by `brain site`, never
committed, so people pushing results never conflict.

The built-in export lists every process in the shared groups: label, process type,
state, dates, computer, the formula of a structure input, and scalar outputs (numbers and
strings, including the top level of Dict outputs). The Datasets dashboard shows them with
filters, a column chooser, CSV download and a Python snippet. To export other columns
(or to read folders), a package offers its own function under the `build_a_brain.exporters`
entry point, and it is used wherever that package is installed:

```toml
[project.entry-points."build_a_brain.exporters"]
my-tool = "my_package.export:collect"
```

It is called as `collect(settings, share)`, where `share` lists `group:<label>` and
`dir:<absolute path>` entries; it returns the same structure and may describe its columns
in a `columns` list (key, name, unit, group, num, dp, def). Where several installed
packages offer one, pick it with `exporter: my_package.export:collect` on the connection in
`brain.yml`.

`brain sync` only asks about what people wrote. It joins `brain.lock` itself, keeps this
computer's version of the sections `brain` writes in pages (the next `brain update` writes
them again), and a page one person deleted stays deleted if the other changed only those
sections. If the other changed its text, it is listed and you choose.

When `brain sync` meets a conflict in the AiiDA results files, it keeps the remote's
copy without asking: they are written again from AiiDA at the next `brain update` or
`brain push-results`.

### A brain's files

```
brain.yml        settings: title, site address (base_url), sources, connections
brain.lock       what was last imported from each source (written only by brain)
vault/           the pages: an Obsidian vault and the site's content
.gitlab-ci.yml   publishes the site with GitLab Pages (brain runner / --site)
.brain/          local cache: source clones, the runner setup script, private.lock (not committed)
public/          the built site (not committed)
```

`brain.lock` is shared, so it never names files in `vault/private/`: what brain remembers
about them (a note's fingerprint, its suggested nodes, a harvested file) is kept in
`.brain/private.lock` on your computer. An older `brain.lock` that still lists private
files has them moved out the next time brain writes it.

## Licence

The Quartz template in `brain/quartz/` is Quartz 4.5.2 (MIT licence, `brain/quartz/LICENSE.txt`)
with added components (graph home page, top bar, Datasets dashboard).

## Undo the last action

`brain update`, `sync`, `move`, `flatten`, `share`, `prune` and `merge` save a local checkpoint before changing the
brain. One update command is one action, even when it imports several sources or
only some sources succeed.

```bash
brain history
brain undo --dry-run
brain undo
```

Local undo restores the files changed by the most recent of these that changed something,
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
