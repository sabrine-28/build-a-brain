"""brain: build and share a team's knowledge brain from wikis, repositories and databases.

  brain build <recipe|name> ...  make a new brain in a new GitLab repository, in one step
  brain build --configure        add head nodes to an existing brain (their pages, contents/, AGENTS.md)
  brain merge <one> <two> <host>  join two brains, into one of them or into a new one
  brain init <folder>            create a new, empty brain (here only)
  brain add <url|folder>         import a wiki or repository into a new vault folder
  brain update [<id>...]         bring in changes from sources and connected databases
  brain move <page>... --to <node>  put pages in a node (folder brain: move a page or folder)
  brain flatten                  turn a brain organised by folders into a flat one (nodes, not folders)
  brain check                    check links and reviewed connections resolve (CI runs it)
  brain share <note>             make a private note (vault/private/) a normal page
  brain prune [<id>]             remove pages deleted in their source (unedited, unlinked)
  brain connect aiida ...        connect an AiiDA profile (results on the Datasets page)
  brain push-results [--group G] [--dir PATH]  refresh and push your AiiDA results, without a clone
  brain sync                     share your changes and get everyone else's
  brain history                  list local update/sync checkpoints
  brain undo [--dry-run]          restore the state before the latest action
  brain site [--serve]           build the website
  brain config [<key> <value>]   your settings: GitLab address and group for new brains
  brain runner                   give this brain a GitLab runner, step by step (publishing)
  brain status                   sources, connections and what is waiting
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from brain import (build, connections, gitsync, history, merge, moves, project, remote, runner, settings,
                   site, sources, structure, timing, upstream)
from brain.init import init
from brain.project import BrainError


def cmd_init(args) -> int:
    print(init(Path(args.folder), args.title, args.remote))
    return 0


def cmd_add(args) -> int:
    brain = project.load(args.root)
    print(sources.add(brain, args.source, sid=args.id, folder=args.folder, label=args.label,
                      branch=args.branch, wiki_urls=args.wiki_url, path=args.path,
                      exclude=args.exclude, link=not args.no_link, dry_run=args.dry_run,
                      node=args.node, mirror=args.mirror))
    if not args.dry_run:
        print("Run `brain sync` to share it.")
    return 0


def cmd_update(args) -> int:
    if args.dry_run:
        return _update(args)
    return history.run(project.load(args.root), "update", lambda record: _update(args))


def _update(args) -> int:
    brain = project.load(args.root)
    ids = args.ids or [s["id"] for s in brain.sources()] + [c["id"] for c in brain.connections()]
    if not ids and not structure.head_nodes(brain):
        print("Nothing to update: no sources (`brain add`) or connections (`brain connect`).")
        return 0
    failed = 0
    newly_gone: list[str] = []
    with timing.step("getting the sources"):
        got = sources.download_all(brain, ids)
    for sid in ids:
        try:
            if brain.source(sid):
                if isinstance(got.get(sid), BrainError):
                    raise got[sid]
                with timing.step("reading the sources"):
                    before = {rel for _s, rel, _r in upstream.gone_pages(brain, sid)}
                    report = sources.update(brain, sid, new_only=args.new_only, dry_run=args.dry_run,
                                            downloaded=got.get(sid))
                print("\n".join(report.lines()) + (" (dry run)" if args.dry_run else ""))
                newly_gone += [rel for rel in report.gone_upstream
                               if rel not in before and rel not in report.removed]
            elif brain.connection(sid):
                skipped = None if args.ids else connections.elsewhere(brain.connection(sid))
                if skipped:
                    print(skipped)
                elif args.dry_run:
                    print(f"{sid}: would refresh from AiiDA (dry run)")
                else:
                    with timing.step("AiiDA"):
                        print(connections.refresh(brain, brain.connection(sid)))
            else:
                raise BrainError(f"no source or connection `{sid}` (see `brain status`)")
        except BrainError as exc:
            failed += 1
            print(f"ERROR   {exc}")
    if newly_gone and not args.dry_run:
        _ask_prune(args, newly_gone)
    if not args.new_only:
        with timing.step("pages, links and nodes"):
            lines = structure.refresh(project.load(args.root), dry_run=args.dry_run, silent=args.silent)
        for line in lines:
            print(line)
    from brain import flat
    if not args.new_only and not args.dry_run and flat.is_flat(project.load(args.root)):
        _ask_unlink(args)
    b = project.load(args.root)
    if structure.head_nodes(b) and not flat.is_flat(b):
        print("\nThis brain is organised by folders (vault/nodes/...). Brains are now flat: every page "
              "in vault/brain/, in nodes by its front matter. Convert it once with `brain flatten --dry-run`, "
              "then `brain flatten` (`brain undo` reverts it).")
    return 1 if failed else 0


def _ask_unlink(args) -> None:
    """Pages people deleted that other pages still link to: the links become plain text if
    someone at the terminal says so (No by default), else they are listed."""
    from brain import deadlinks
    with timing.step("pages, links and nodes"):
        gone = deadlinks.deleted(project.load(args.root))
    if not gone:
        return
    print("\nDeleted pages that are still linked (`brain check` stops the site on them). If you renamed one, "
          "replace its old name in the links instead:")
    chosen = set()
    for page, by in gone.items():
        print(f"  {page}, linked from {', '.join(by[:5])}" + (f" and {len(by) - 5} more" if len(by) > 5 else ""))
        if not sys.stdin.isatty():
            continue
        try:
            answer = input(f"  Turn the links to {page} into plain text? [y/N] ").strip().lower()
        except EOFError:
            answer = ""
        if answer in ("y", "yes"):
            chosen.add(page)
    if chosen:
        print(deadlinks.unlink(project.load(args.root), chosen))
    elif not sys.stdin.isatty():
        print("Run `brain update` at a terminal to turn these links into plain text.")


def _ask_prune(args, newly_gone: list[str]) -> None:
    """Pages a source deleted in this update are kept unless the person says otherwise:
    asked here when someone is at the terminal (No by default), else listed for later."""
    brain = project.load(args.root)
    plan = upstream.prune(brain, dry_run=True, only=set(newly_gone))
    removable = [line.strip() for line in plan[1:] if line.startswith("  ") and not line.strip().startswith("kept")]
    print(f"\n{len(newly_gone)} pages were deleted in their source. They are still in the brain, "
          "listed under \"Deleted in the source\" in knowledge/tasks.md.")
    if not removable:
        print("None can be pruned (each was edited, is linked, or has connections): decide case by case.")
        return
    print("These were not edited here, are not linked and have no connections:")
    for rel in removable:
        print(f"  {rel}")
    if not sys.stdin.isatty():
        print("Run `brain prune` to remove them, or leave them: they stay the brain's own pages.")
        return
    try:
        answer = input(f"Remove these {len(removable)} pages now? [y/N] ").strip().lower()
    except EOFError:
        answer = ""
    if answer in ("y", "yes"):
        print("\n".join(upstream.prune(project.load(args.root), only=set(removable))))
    else:
        print("Kept. `brain prune` removes them later; `brain undo` brings back a pruned page.")


def cmd_move(args) -> int:
    from brain import flat
    brain = project.load(args.root)
    if flat.is_flat(brain):
        def run(b, dry_run=False):
            if args.to and args.add_node:
                raise BrainError("use --to (replace the page's nodes) or --add-node (add to them), not both")
            return flat.move(b, args.paths, args.add_node or args.to or [], also=bool(args.add_node),
                             none=args.none, dry_run=dry_run)
    else:
        if len(args.paths) != 2 or args.to or args.add_node or args.none:
            raise BrainError("in a brain organised by folders: `brain move <path> <folder or new path>`")

        def run(b, dry_run=False):
            return moves.move(b, args.paths[0], args.paths[1], dry_run=dry_run)
    if args.dry_run:
        print("\n".join(run(brain, dry_run=True)))
        return 0

    def perform(record):
        print("\n".join(run(project.load(args.root))))
        if flat.is_flat(brain):  # node page lists follow
            print("\n".join(structure.refresh(project.load(args.root))))
        return 0
    return history.run(brain, "move", perform)


def cmd_link(args) -> int:
    from brain import flat
    brain = project.load(args.root)
    if not flat.is_flat(brain):
        raise BrainError("`brain link` needs a flat brain (`brain flatten`)")

    def perform(record):
        print("\n".join(flat.link(project.load(args.root), args.page, args.to, remove=args.remove)))
        print("\n".join(structure.refresh(project.load(args.root))))
        return 0
    return history.run(brain, "link", perform)


def cmd_check(args) -> int:
    from brain import check
    errors, counts = check.check(project.load(args.root))
    for e in errors:
        print(f"PROBLEM {e}")
    print(f"{counts['pages']} pages, {counts['connections']} reviewed connections, {counts['aliases']} aliases: "
          + (f"{len(errors)} problems" if errors else "all links and connections resolve"))
    return 1 if errors else 0


def cmd_flatten(args) -> int:
    from brain import flat
    brain = project.load(args.root)
    if args.dry_run:
        print("\n".join(flat.flatten(brain, dry_run=True)))
        return 0

    def perform(record):
        print("\n".join(flat.flatten(project.load(args.root))))
        print("\n".join(structure.refresh(project.load(args.root))))
        print("Check it with `brain site --serve`; `brain undo` puts everything back. "
              "Then `brain sync` to share it.")
        return 0
    return history.run(brain, "flatten", perform)


def cmd_share(args) -> int:
    from brain import flat
    brain = project.load(args.root)
    if not flat.is_flat(brain):
        raise BrainError("private notes need a flat brain (`brain flatten`)")
    if args.dry_run:
        print("\n".join(flat.share(brain, args.note, dry_run=True)))
        return 0

    def perform(record):
        print("\n".join(flat.share(project.load(args.root), args.note)))
        return 0
    return history.run(brain, "share", perform)


def cmd_prune(args) -> int:
    brain = project.load(args.root)
    if args.dry_run:
        print("\n".join(upstream.prune(brain, args.id, dry_run=True)))
        return 0

    def perform(record):
        print("\n".join(upstream.prune(project.load(args.root), args.id)))
        # node page lists, related pages and node memberships follow the removed pages
        print("\n".join(structure.refresh(project.load(args.root))))
        return 0
    return history.run(brain, "prune", perform)


def cmd_remove(args) -> int:
    print(sources.remove(project.load(args.root), args.id))
    return 0


def cmd_connect(args) -> int:
    if args.repo:
        for line in remote.connect(args.repo, profile=args.profile, user=args.user,
                                   machine=args.machine, cid=args.id,
                                   configure=args.configure, groups=args.group, dirs=args.dir):
            print(line)
        return 0
    brain = project.load(args.root)
    print(connections.connect_aiida(brain, profile=args.profile, user=args.user,
                                    machine=args.machine, cid=args.id,
                                    groups=args.group, dirs=args.dir))
    return 0


def cmd_push_results(args) -> int:
    if args.repo:
        lines = remote.push_results(args.repo, ids=args.id, groups=args.group, dirs=args.dir)
    else:
        lines = remote.push_remembered(groups=args.group, dirs=args.dir)
    for line in lines:
        print(line)
    return 1 if any(": ERROR " in line for line in lines) else 0


def cmd_sync(args) -> int:
    brain = history.load(project.find_brain(args.root))
    def perform(record):
        nonlocal brain
        gitsync.unlock(brain.root)
        brain = project.load(brain.root)

        def committed(commit):
            record["sync_commit"] = commit
            history._save(brain, record)
        return gitsync.sync(brain, args.message, on_commit=committed, silent=args.silent)
    for line in history.run(brain, "sync", perform):
        print(line)
    return 0


def cmd_history(args) -> int:
    print("\n".join(history.list_history(history.load(args.root))))
    return 0


def cmd_undo(args) -> int:
    print("\n".join(history.undo(history.load(args.root), dry_run=args.dry_run, shared=args.shared)))
    return 0


def cmd_build(args) -> int:
    if args.example:
        print(build.EXAMPLE, end="")
        return 0
    if args.configure:
        brain = project.load(args.root or (Path(args.target) if args.target else None))
        structure.set_paths(brain, contents=args.contents_folder, database=args.database_folder)
        brain.save_config()
        nodes = list(args.head_node or [])
        if not nodes and not (args.contents_folder or args.database_folder) and sys.stdin.isatty():
            nodes = ask_head_nodes(structure.head_nodes(brain))
        for line in structure.configure(brain, nodes):
            print(line)
        return 0
    recipe, base = build.load_recipe(args.target)
    recipe = build.merge(recipe, name=args.name, title=args.title, site=args.site, group=args.group,
                         repos=args.repo or [], applications=args.application or [],
                         files=args.source or [])
    recipe["head_nodes"] = list(recipe.get("head_nodes") or []) + list(args.head_node or [])
    if not recipe["head_nodes"] and not args.dry_run and sys.stdin.isatty():
        recipe["head_nodes"] = ask_head_nodes([])
    for line in build.build(recipe, base, folder=args.dir, push=not args.no_push, dry_run=args.dry_run):
        print(line)
    return 0


def cmd_merge(args) -> int:
    ask = ask_new_node if sys.stdin.isatty() and not args.new_nodes else None
    print("\n".join(merge.merge(args.one, args.two, args.host, title=args.title, site=args.site, group=args.group,
                                folder=args.dir, head_nodes=args.head_node or [], push=not args.no_push,
                                dry_run=args.dry_run, new_nodes=args.new_nodes, ask=ask)))
    return 0


def ask_new_node(group: dict, titles: dict[str, str]) -> str | None:
    """Ask whether pages from both brains that belong together should become a node."""
    pages = sorted(titles[p] for p in group["pages"])
    print(f"\n{len(pages)} pages from both brains that no node holds share the words {', '.join(group['words'])}:")
    print("\n".join(f"  {t}" for t in pages[:10]) + (f"\n  ... {len(pages) - 10} more" if len(pages) > 10 else ""))
    try:
        return input(f"Make them a node? Its name (e.g. {group['name']}), or Enter for no> ").strip() or None
    except EOFError:
        return None


def ask_head_nodes(existing: list[dict]) -> list[str]:
    """Ask for head nodes, one per line, "name: what belongs there"; blank to finish."""
    if existing:
        print("Head nodes now:")
        for n in existing:
            print(f"  {n['name']}: {n['description']}")
    print("Head nodes are the brain's top-level sections (e.g. materials, software). Give one\n"
          "per line as `name: what belongs there` (an AI assistant uses the description to\n"
          "place pages). An existing name updates its description. Blank line to finish.")
    out = []
    while True:
        try:
            line = input("head node> ").strip()
        except EOFError:
            break
        if not line:
            break
        out.append(line)
    return out


def cmd_site(args) -> int:
    brain = project.load(args.root)
    if args.ci:
        import re
        brain.config["base_url"] = re.sub(r"^https?://", "", args.ci).rstrip("/")
        brain.save_config()
        print(build._write_ci(brain, settings.load().get("runner_tag")))
        remote = project.git(brain.root, "remote", "get-url", "origin").stdout.strip() or None
        print(build.runner_steps(remote, args.ci))
        print("Run `brain sync` to share the CI file.")
        return 0
    if args.customize or args.theme:
        lines = []
        if args.theme:
            lines.append(site.set_theme(brain, args.theme))
        if args.customize:
            lines += site.customize(brain, args.customize)
        print("\n".join(lines))
        return 0
    print(site.build(brain, serve=args.serve, port=args.port))
    return 0


def cmd_runner(args) -> int:
    for line in runner.setup(project.load(args.root), executor=args.executor, script=args.script,
                             site=args.site):
        print(line)
    return 0


def cmd_config(args) -> int:
    if args.key is None:
        for line in settings.show():
            print(line)
    elif args.value is None:
        print(settings.load().get(args.key, "(unset)"))
    else:
        print(settings.set_value(args.key, args.value))
    return 0


def cmd_status(args) -> int:
    brain = project.load(args.root)
    print(f"Brain: {brain.title} ({brain.root})")
    pages = sum(1 for _ in brain.vault.rglob("*.md")) if brain.vault.is_dir() else 0
    print(f"Pages: {pages}")
    print("Sources:" if brain.sources() else "Sources: none (`brain add <url|folder>`)")
    for s in brain.sources():
        state = brain.lock.get("sources", {}).get(s["id"], {})
        print(f"  {s['id']:<24} vault/{s['folder']}/  from {s['url']}  "
              f"@ {sources.short(state.get('commit', ''))} ({state.get('imported', 'never')})")
    print("Connections:" if brain.connections() else "Connections: none (`brain connect aiida ...`)")
    for c in brain.connections():
        print(f"  {c['id']:<24} {c['kind']} profile {c.get('profile')}, shares {', '.join(c.get('share', []))}")
    changed = project.git(brain.root, "status", "--porcelain").stdout.splitlines()
    print(f"Unshared changes: {len(changed)} files" + (" (`brain sync`)" if changed else ""))
    return 0


def _share_arguments(p: argparse.ArgumentParser, when: str) -> None:
    """--group and --dir: what to share, by AiiDA group or by the folder runs came from."""
    p.add_argument("--group", nargs="+", action="extend", default=[], metavar="GROUP",
                   help=f"AiiDA group(s) to share, by label, `*` matches anything ({when})")
    p.add_argument("--dir", "--directory", dest="dir", nargs="+", action="extend", default=[],
                   metavar="PATH", help="folder(s) runs were submitted from: shares every run "
                   "from the materials in it, whichever group they are in (needs the workflow "
                   "tool installed here, e.g. dftflow)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="brain", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, help="brain folder (default: found from the current folder)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("build", help="make a new brain, in a new GitLab repository, in one step",
                       description=build.__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("target", nargs="?", help="a recipe file (.yml), or the new brain's name")
    p.add_argument("--name", help="repository and folder name (overrides the recipe)")
    p.add_argument("--title", help="name shown on the site (default: the name)")
    p.add_argument("--repo", action="append", help="wiki or repository to import (repeatable)")
    p.add_argument("--application", action="append",
                   help="software whose docs/ folder is imported under Applications (repeatable)")
    p.add_argument("--source", action="append", help="local folder or file to import (repeatable)")
    p.add_argument("--site", help="address the site is published at (writes a GitLab Pages CI file)")
    p.add_argument("--group", help="GitLab account or group (default: `brain config group`)")
    p.add_argument("--dir", type=Path, help="local folder (default: ./<name>)")
    p.add_argument("--no-push", action="store_true", help="build it here only; no GitLab repository")
    p.add_argument("--dry-run", action="store_true", help="show what would be built")
    p.add_argument("--example", action="store_true", help="print an example recipe")
    p.add_argument("--head-node", action="append", metavar='"NAME: DESCRIPTION"',
                   help="a top-level section of the brain and what belongs there (repeatable); "
                        "asked for if none are given")
    p.add_argument("--contents-folder", metavar="NAME", help="with --configure: the vault folder of the "
                   "contents page (default contents; brains made before this setting: guide). Renames it "
                   "if it exists; links follow")
    p.add_argument("--database-folder", metavar="NAME", help="with --configure: the vault folder of the "
                   "Database page and AiiDA results (default database; older brains: datasets)")
    p.add_argument("--configure", action="store_true",
                   help="for an existing brain (here, or the folder given): add head nodes and "
                        "create what they need: their pages, the contents page, raw/ and AGENTS.md")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("merge", help="join two brains, into one of them or into a new one",
                       description=merge.__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("one", help="the first brain: its folder or git URL")
    p.add_argument("two", help="the second brain: its folder or git URL")
    p.add_argument("host", help="where they are merged: one of the two again, a new brain's name or folder, "
                   "or a recipe file (.yml)")
    p.add_argument("--new-nodes", action="store_true", help="make a node of every group of related pages from "
                   "both brains that no node holds, without asking")
    p.add_argument("--title", help="new brain: name shown on the site (default: its folder's name)")
    p.add_argument("--head-node", action="append", metavar='"NAME: DESCRIPTION"',
                   help="new brain: a head node besides those of the two brains (repeatable)")
    p.add_argument("--site", help="new brain: address its site is published at (writes a GitLab Pages CI file)")
    p.add_argument("--group", help="new brain: GitLab account or group (default: `brain config group`)")
    p.add_argument("--dir", type=Path, help="new brain, or a host given as a git URL: local folder (default: ./<name>)")
    p.add_argument("--no-push", action="store_true", help="new brain: make it here only; no GitLab repository")
    p.add_argument("--dry-run", action="store_true", help="show what would be merged")
    p.set_defaults(func=cmd_merge)

    p = sub.add_parser("init", help="create a new, empty brain (here only)")
    p.add_argument("folder", nargs="?", default=".")
    p.add_argument("--title", help="name of the brain (default: the folder name)")
    p.add_argument("--remote", help="git URL to share it through (sets origin)")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("add", help="import a wiki or repository into a new vault folder")
    p.add_argument("source", help="git URL, or a local folder (git repository or plain folder)")
    p.add_argument("--id", help="short name for the source (default: from the URL)")
    p.add_argument("--folder", help="vault folder to import into (default: from the URL)")
    p.add_argument("--label", help="name shown on the site (default: the folder)")
    p.add_argument("--branch", help="branch to import (default: the source's default)")
    p.add_argument("--path", help="import only this folder of the source (e.g. docs)")
    p.add_argument("--no-link", action="store_true", help="don't link the new folder from its "
                   "parent folder's page (or the home page)")
    p.add_argument("--exclude", action="append", metavar="PAGE",
                   help='a page ("Sandbox"), folder ("Drafts/") or pattern not to import (repeatable)')
    p.add_argument("--wiki-url", action="append", help="web address prefix of the wiki's pages, "
                   "if it cannot be worked out from the git URL (repeatable)")
    p.add_argument("--dry-run", action="store_true", help="show what would be imported")
    p.add_argument("--node", help="the node its pages belong to (flat brain: `nodes: [<node>]`; "
                   "folder brain: vault/nodes/<node>/<folder>/); kept in brain.yml, so new pages follow")
    p.add_argument("--mirror", action="store_true", help="always follow the source: its pages are "
                   "overwritten even if edited here, and pages deleted there are removed here")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("update", help="bring in changes from sources and connected databases")
    p.add_argument("ids", nargs="*", help="source or connection ids (default: all)")
    p.add_argument("--new-only", action="store_true", help="only add new pages; refresh nothing")
    p.add_argument("--silent", action="store_true", help="don't list the PDFs kept private because they "
                   "are not open access")
    p.add_argument("--dry-run", action="store_true", help="show what would change")
    p.set_defaults(func=cmd_update)

    p = sub.add_parser("move", help="flat brain: put pages in a node (`brain move <page>... --to <node>`); "
                       "folder brain: move a page, file or folder, links and updates following")
    p.add_argument("paths", nargs="+", help="flat: the pages, by name or pattern (Calculating-MAE "
                   "\"Convergence-*\"); folder brain: the path to move, then the folder or new path")
    p.add_argument("--to", action="append", metavar="NODE", help="flat: the node to put them in "
                   "(repeat for several); for a node's page, the node(s) it sits under")
    p.add_argument("--add-node", action="append", metavar="NODE", help="flat: add this node, keeping the "
                   "ones they are in (repeat for several)")
    p.add_argument("--none", action="store_true", help="flat: take them out of every node")
    p.add_argument("--dry-run", action="store_true", help="show what would change")
    p.set_defaults(func=cmd_move)

    p = sub.add_parser("link", help="flat brain: connect a page or node to others with a line, without putting "
                       "it under them (`brain link materials reader`)")
    p.add_argument("page", help="the page or node, by its file name")
    p.add_argument("to", nargs="+", metavar="PAGE", help="what to link it to")
    p.add_argument("--remove", action="store_true", help="take the link away")
    p.set_defaults(func=cmd_link)

    p = sub.add_parser("check", help="check that every link and reviewed connection resolves and "
                       "pages have titles (CI runs it before building the site)")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("flatten", help="turn a brain organised by folders (vault/nodes/...) into a flat "
                       "one: every page in vault/brain/, folders become nodes, links follow")
    p.add_argument("--dry-run", action="store_true", help="show what would change")
    p.set_defaults(func=cmd_flatten)

    p = sub.add_parser("share", help="make a private note (vault/private/) a normal page in vault/brain/; "
                       "`brain sync` then publishes it")
    p.add_argument("note", help="the note's name or path, e.g. my-idea or private/my-idea.md")
    p.add_argument("--dry-run", action="store_true", help="show what would change")
    p.set_defaults(func=cmd_share)

    p = sub.add_parser("prune", help="remove pages deleted in their source that were not edited, "
                       "are not linked and have no typed connections")
    p.add_argument("id", nargs="?", help="only this source (default: all)")
    p.add_argument("--dry-run", action="store_true", help="show what would be removed")
    p.set_defaults(func=cmd_prune)

    p = sub.add_parser("remove", help="forget a source (its pages stay in the brain)")
    p.add_argument("id")
    p.set_defaults(func=cmd_remove)

    p = sub.add_parser("connect", help="connect a database")
    csub = p.add_subparsers(dest="kind", required=True)
    a = csub.add_parser("aiida", help="an AiiDA profile; results go to the Datasets page")
    a.add_argument("--profile", required=True, help="AiiDA profile name")
    a.add_argument("--user", required=True, help='your name, as shown on the Datasets page ("First Last")')
    _share_arguments(a, "optional: more can be shared later with `brain push-results`")
    a.add_argument("--configure", action="store_true", help="only save the connection (with --repo: "
                   "push it and remember the brain on this machine); export no results now")
    a.add_argument("--machine", help="workstation name (default: the host name)")
    a.add_argument("--id", help="short name for the connection (default: aiida-<your name>)")
    a.add_argument("--repo", metavar="URL", help="the brain's git URL: connect without a clone of "
                   "the brain (results are written, committed and pushed in one go)")
    a.set_defaults(func=cmd_connect)

    p = sub.add_parser("push-results", help="refresh your AiiDA results in a brain and push them, "
                       "without a clone (after `brain connect aiida --repo`; e.g. from cron)")
    p.add_argument("--repo", metavar="URL", help="the brain's git URL (default: every brain this "
                   "machine connected to with `brain connect aiida --repo`)")
    p.add_argument("--id", action="append", help="connection id(s) (default: this machine's)")
    _share_arguments(p, "e.g. runs just submitted, or runs that already exist")
    p.set_defaults(func=cmd_push_results)

    p = sub.add_parser("sync", help="share your changes and get everyone else's (git pull + push)")
    p.add_argument("-m", "--message", help="commit message")
    p.add_argument("--silent", action="store_true", help="don't list the PDFs kept private because they "
                   "are not open access")
    p.set_defaults(func=cmd_sync)

    sub.add_parser("history", help="list local update/sync checkpoints").set_defaults(func=cmd_history)
    p = sub.add_parser("undo", help="restore the state before the latest update, sync, move, link, flatten, share, prune or merge")
    p.add_argument("--dry-run", action="store_true", help="preview without restoring files or Git state")
    p.add_argument("--shared", action="store_true", help="create a corrective commit for the last sync's own commit; does not push")
    p.set_defaults(func=cmd_undo)

    p = sub.add_parser("site", help="build the website into public/ (needs Node 22)")
    p.add_argument("--serve", action="store_true", help="serve it at http://localhost:PORT")
    p.add_argument("--port", type=int, default=8080)
    p.add_argument("--customize", nargs="+", metavar="FILE", help="use these files for the site: a .scss or "
                   ".css file (e.g. a Quartz theme) replaces site/custom.scss, a quartz.config.ts or "
                   "quartz.layout.ts the brain's copy, a .svg or .png becomes the logo")
    p.add_argument("--theme", metavar="NAME", help="use an Obsidian community theme (e.g. \"Pink Muted Rose\"; "
                   "also owner/repo, a URL or a theme.css path), converted for Quartz at build time by "
                   "@quartz-themes/core; saved in brain.yml. `--theme none` removes it. Your site/custom.scss "
                   "(see --customize) is applied on top")
    p.add_argument("--ci", metavar="ADDRESS", help="instead of building: write the GitLab Pages CI file "
                   "for publishing at ADDRESS, and show how to give the brain a runner")
    p.set_defaults(func=cmd_site)

    p = sub.add_parser("runner", help="give this brain its own GitLab runner, step by step, "
                       "so its site is published with GitLab Pages")
    p.add_argument("--executor", choices=runner.EXECUTORS, default="docker",
                   help="docker (default): jobs run in a node:22 container; shell: jobs use the "
                        "brain and Node installed on the runner's machine")
    p.add_argument("--script", type=Path, help="where to write the setup script "
                   "(default: .brain/setup-runner.sh)")
    p.add_argument("--site", metavar="ADDRESS", help="the site's address, if GitLab publishes it "
                   "somewhere else than https://<group>.<pages domain>/<project>/")
    p.set_defaults(func=cmd_runner)

    p = sub.add_parser("config", help="your settings: GitLab address and group for new brains")
    p.add_argument("key", nargs="?", choices=list(settings.KEYS))
    p.add_argument("value", nargs="?", help="new value (- to unset)")
    p.set_defaults(func=cmd_config)

    sub.add_parser("status", help="sources, connections and unshared changes").set_defaults(func=cmd_status)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except BrainError as exc:
        print(f"ERROR   {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
