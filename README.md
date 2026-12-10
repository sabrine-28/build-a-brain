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

## Install

```bash
pip install "build-a-brain @ git+https://github.com/sabrine-28/build-a-brain.git"
pip install "build-a-brain[aiida] @ git+https://github.com/sabrine-28/build-a-brain.git"   # with AiiDA
```

Needs Python 3.10+ and git. `brain site` (the website) also needs
[Node.js](https://nodejs.org) 22 or newer; the first build installs Quartz's packages
once into `~/.cache/build-a-brain`.

## Build a brain in one step

Tell `brain` once where new brains go (kept in `~/.config/build-a-brain/config.yml`,
never in a brain):

```bash
brain config gitlab https://gitlab.example.com
brain config group my-group
```

Then build a brain from a recipe file, from the command line, or both:

```bash
brain build --example > my-brain.yml       # a commented recipe to edit
brain build my-brain.yml --dry-run         # what would be built
brain build my-brain.yml
```

```bash
brain build my-brain \
  --repo https://gitlab.example.com/my-group/my-project.wiki.git \
  --application https://github.com/me/my-tool.git \
  --source ~/papers/review.pdf \
  --database aiida:my-profile --share my-group
```

`brain build`:

1. creates `./my-brain` with an empty vault;
2. imports every source into its own folder;
3. connects the AiiDA profile and writes its runs to the Datasets page (where AiiDA is
   installed);
4. writes a home page listing the folders, and, with `--site`, a GitLab Pages CI file;
5. pushes to `<gitlab>/<group>/my-brain.git`. GitLab creates the project on that first
   push (where the server allows it), using the sign-in git already has: no token.

If a step fails before the push, the folder is removed and nothing is created on GitLab.
`--no-push` builds it on your computer only.

Then look at it:

```bash
cd my-brain
brain site --serve                          # http://localhost:8080
```

### Recipe keys and options

| Option | Recipe key | What it adds |
|---|---|---|
| `<name>` | `name:` | Repository and folder name |
| `--title` | `title:` | Name shown on the site (default: the name) |
| `--repo` | `sources:` | A wiki or repository, into its own top-level folder |
| `--application` | `applications:` | Docs of software the team uses, under `applications/<name>/`: the repository's `docs/` folder if it has one (its README becomes the application's page), else all of it. `path:` picks another folder; `path: .` takes all of it |
| `--source` | `sources:` | A local folder or file. On the command line a file goes under `files/<name>/` |
| `--database aiida:<profile> --share <group>` | `connections:` | An AiiDA profile for the Datasets page |
| `--site` | `site:` | Where the site is published; also writes a GitLab Pages CI file |
| `--group` | `gitlab_group:` | Another account or group than your setting |
| | `exclude:` (per source) | Pages (`Sandbox`), folders (`Drafts/`) or patterns (`Notes/*`) not to import, now or in later updates |
| | `search_suggestions:` | Words offered under the search box on the home page |

The command line wins for name, title, site and group; sources and connections from both
are added together. Local paths in a recipe are relative to the recipe file. A source can
also have `branch:`, `label:` (its name on the site), `id:` and `exclude:`.

```yaml
sources:
  - url: https://gitlab.example.com/my-group/my-project.wiki.git
    exclude: [Sandbox, Getting-started, Drafts/]
```

`Page` leaves out one page, `Folder/` a whole folder (a page named like the folder stays
unless listed too), and `*` patterns match page names and file paths. Case, spaces and
hyphens are matched as GitLab does. Adding a page to `exclude` later stops updates to it;
the copy already in the brain stays until you delete it.

## Or step by step

```bash
brain init my-brain --title "My brain"       # an empty brain (a git repository)
cd my-brain
brain add https://gitlab.example.com/my-group/my-project.wiki.git --label "Project wiki"
brain add ~/papers                           # a folder of Markdown, PDFs, images
brain status
brain site --serve
```

Open `vault/` in Obsidian to write pages. Link with `[[folder/page]]`: the vault is set
up to write links as full paths, so they work in Obsidian and on the site.

To share it, give it a remote (an empty project, or a new address on a server that
creates projects on push) and sync:

```bash
git remote add origin <git URL>
brain sync
```

Others clone it and run `brain sync` whenever they want to share and receive changes.

## Publish the site

`brain site --serve` shows the site on your own computer. To publish it permanently with
GitLab Pages, rebuilt after every push, each brain needs two things: a CI file and a
runner (the program that runs CI jobs for that GitLab project). Every brain can have its
own runner, so it depends on nothing else.

**1. The CI file.** `brain build --site <address>` writes `.gitlab-ci.yml`. For a brain
made another way, run `brain site --ci <address>` in it, then `brain sync`. The address
is the brain's GitLab Pages address (GitLab shows it under Deploy → Pages after the first
pipeline; until then any placeholder works).

**2. A runner, once per brain.** In the brain, run:

```bash
brain runner                  # or: brain runner --executor shell
```

It writes the CI file if the brain has none, prints where to get the runner token in
GitLab, and writes `.brain/setup-runner.sh`.

The site's address is chosen by GitLab: `https://<group>.<pages domain>/<project>/`. Set
your GitLab's Pages domain once with `brain config pages pages.example.com`, and
`brain runner` works out each brain's address and saves it in `brain.yml`
(`base_url`), so the site's links are right. To change the name in the address, rename
the GitLab project's path (Settings → General → Advanced → Change path), update the
brain's remote (`git remote set-url origin <new git URL>`) and run `brain runner` again;
for another domain, set a custom domain under Deploy → Pages. `brain runner --site
<address>` gives the address directly. Copy that script to the machine that will
build the site (it should stay on and run Linux) and run `bash setup-runner.sh` there. The
script checks GitLab Runner (and Docker, or brain and Node for a shell runner), makes the
runner trust the server's certificate (company certificate authorities included), asks
for the token, registers the runner and checks it. The token is typed on that machine
only.

What the script does, by hand:

1. In the brain's GitLab project: Settings → CI/CD → Runners. Newer GitLab: **New project runner** (token `glrt-...`). Older GitLab: copy the registration token under **Specific runners** and use `--registration-token` instead of `--token` below. If a working runner is listed under **Other available runners**, click **Enable for this project** instead, and put its tag under `tags:` in `.gitlab-ci.yml`.
   Tick **Run untagged jobs** (or give it a tag and set `brain config runner_tag <tag>`
   before building), create it, and copy the token GitLab shows.
2. On a machine that stays on (a workstation or server), install
   [GitLab Runner](https://docs.gitlab.com/runner/install/) and register the runner
   with one of these:

   ```bash
   # shell: runs `brain site` with the build-a-brain and Node 22 installed on that machine
   gitlab-runner register --non-interactive --url https://gitlab.example.com \
     --token <token> --executor shell

   # docker: each job starts from node:22 and installs build-a-brain itself
   gitlab-runner register --non-interactive --url https://gitlab.example.com \
     --token <token> --executor docker --docker-image node:22
   ```

   | | Shell | Docker |
   |---|---|---|
   | The machine needs | build-a-brain and Node 22, usable by the runner's user (check with `sudo -u gitlab-runner brain --help`), on Linux or macOS | Docker |
   | Each job installs | nothing | build-a-brain (from `BUILD_A_BRAIN` in `.gitlab-ci.yml`) and Quartz's packages |
   | Network access needed | none beyond GitLab | the build-a-brain repository and the npm registry |

   One machine can serve many brains: run `gitlab-runner register` once per brain.
   A group runner (Group → Build → Runners, for group owners) serves every brain in a
   group instead.
3. Push anything (`brain sync`). The pipeline builds the site; Deploy → Pages shows its
   address. If the pipeline says **stuck**, the project has no runner yet, or the runner
   has a tag the CI file doesn't ask for.

If build-a-brain is installed from a private repository, a docker runner needs a read
token for it: add it to the project as a masked CI variable (Settings → CI/CD →
Variables) and use it in the `BUILD_A_BRAIN` URL. A shell runner needs no token.

## Commands

| Command | What it does |
|---|---|
| `brain build <recipe or name> ...` | Makes a new brain in a new repository in one step |
| `brain config [<key> <value>]` | Your settings: `gitlab`, `group`, `pages` (Pages domain), and an optional CI `runner_tag` |
| `brain init <folder>` | Creates an empty brain: `brain.yml`, `vault/` with a home page and a Datasets page, Obsidian settings, a first commit |
| `brain add <url, folder or file>` | Imports a source into a **new** vault folder (`--path docs` for one folder of it). Never touches existing pages |
| `brain update [<id>]` | Brings in changes from sources and connected databases (all by default). See below |
| `brain update --new-only` | Adds only a source's new pages; refreshes nothing |
| `brain remove <id>` | Forgets a source. Its pages stay in the brain |
| `brain connect aiida --profile P --user "First Last" --share <group>...` | Connects an AiiDA profile; `brain update` then writes that person's runs to the Datasets page |
| `brain connect aiida --repo <url> ...` | The same without a clone of the brain: connects, writes the results, commits and pushes |
| `brain push-results --repo <url>` | Refreshes and pushes this machine's AiiDA results without a clone (e.g. from cron) |
| `brain sync` | Commits your changes, pulls everyone else's, pushes. If two people changed the same lines, it stops and lists the files; fix them and run it again |
| `brain site [--serve]` | Builds the website into `public/`: a top-bar tab per vault folder, the graph home page, the Datasets dashboard |
| `brain site --ci <address>` | Writes the GitLab Pages CI file for publishing at that address |
| `brain runner [--executor shell]` | Gives the brain its own GitLab runner, step by step: prints the steps and writes a setup script for the runner's machine |
| `brain status` | Sources, connections and unshared changes |

### What `brain update` does with a source's changes

| In the source | In the brain | Result |
|---|---|---|
| New page | — | Added |
| Page changed | Not edited | Refreshed |
| Page changed | Edited | Brain's copy kept; listed |
| Page changed | Deleted or moved | Not restored; listed |
| Page deleted | — | Kept in the brain; listed |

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

## AiiDA results on the Datasets page

Each person connects their own AiiDA profile, where it runs, and says which AiiDA groups
to share:

```bash
brain connect aiida --profile my-profile --user "Ada Lovelace" --share my-group
brain update        # writes vault/datasets/aiida/ada-lovelace.json and .md
brain sync
```

**Without a clone of the brain.** Where AiiDA runs, install build-a-brain with AiiDA and
point at the brain's git URL:

```bash
pip install "build-a-brain[aiida] @ git+https://github.com/sabrine-28/build-a-brain.git"
brain connect aiida --repo https://gitlab.example.com/my-group/my-brain.git \
  --profile my-profile --user "Ada Lovelace" --share my-group
```

That saves the connection, writes your results, commits and pushes, in one go. It uses a
small hidden copy of the brain in `~/.cache/build-a-brain/brains/` with only `brain.yml`
and `vault/datasets/` (no history, no other pages), and the git sign-in this machine
already has. To keep the Datasets page up to date, run this whenever you like, or from
cron:

```bash
brain push-results --repo https://gitlab.example.com/my-group/my-brain.git
```

```
*/5 * * * *  brain push-results --repo https://gitlab.example.com/my-group/my-brain.git >> ~/brain-results.log 2>&1
```

It refreshes this machine's connections (`--id` picks others), and pushes only when
something changed. Each person writes only their own results files, so several people
can push at the same time; if someone pushed in between, it fetches and tries again. The
Datasets list (`index.json`) is written by `brain site` when the site is built, so it is
never committed.

The built-in export lists every process in the shared groups: label, process type,
state, dates, computer, the formula of a structure input, and scalar outputs (numbers and
strings, including the top level of Dict outputs). The Datasets dashboard shows them with
filters, a column chooser, CSV download and a Python snippet. To export other columns,
point the connection at your own function, `--exporter my_package.export:collect`,
called as `collect(settings, share)`; it returns the same structure and may describe its
columns in a `columns` list (key, name, unit, group, num, dp, def).

## A brain's files

```
brain.yml     settings: title, site address, sources, connections (people edit it)
brain.lock    what was last imported from each source (written only by brain)
vault/        the pages: an Obsidian vault and the site's content
.brain/       local cache: source clones (not committed)
public/       the built site (not committed)
```

## Licence

The Quartz template in `brain/quartz/` is Quartz 4.5.2 (MIT licence, `brain/quartz/LICENSE.txt`)
with added components (graph home page, top bar, Datasets dashboard).
