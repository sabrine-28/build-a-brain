import { QuartzComponent, QuartzComponentConstructor, QuartzComponentProps } from "./types"
// @ts-ignore
import script from "./scripts/brain.inline"
import style from "./styles/brain.scss"
import { classNames } from "../util/lang"

// The home page's "shared brain": a graph of every published page, coloured by the
// wiki folder it sits in, with a search box over the same content index.
// Lines are only the links the wiki authors wrote (rule 3 in CLAUDE.md). Folders
// position and colour the nodes; they are not drawn as links.

export interface BrainHomeOptions {
  /** Folder slug -> display name, from kb-explorer.json (the wiki sidebars). */
  labels: Record<string, string>
  /** Slug -> explorer rank, from kb-explorer.json; orders the clusters. */
  rank: Record<string, number>
  /** Searches offered under the search box. Use terms the wiki actually contains. */
  suggestions: string[]
  /** A flat brain: whether lines for links written in pages are drawn (`graph.links`). */
  graph?: { links: boolean }
  /** The buttons for each head node (cluster) under the graph. */
  legend?: boolean
  /** The line counting pages and connections. */
  stats?: boolean
  /** Rows of links under the search box, from each reader's browser: "bookmarks" (starred
   * pages), "recent" (last visited), "frequent" (most visited), in this order. */
  shortcuts?: Array<"bookmarks" | "recent" | "frequent">
  /** How many pages each shortcut row shows. */
  shortcutCount?: number
}

const defaultOptions: BrainHomeOptions = {
  labels: {},
  rank: {},
  suggestions: [],
  graph: { links: true },
  legend: true,
  stats: true,
  shortcuts: ["bookmarks", "recent"],
  shortcutCount: 6,
}

export default ((userOpts?: Partial<BrainHomeOptions>) => {
  const opts = { ...defaultOptions, ...userOpts }
  const cfg = JSON.stringify({
    labels: opts.labels,
    rank: opts.rank,
    graph: opts.graph ?? { links: true },
    shortcuts: opts.shortcuts ?? [],
    shortcutCount: opts.shortcutCount ?? 6,
  })

  const BrainHome: QuartzComponent = ({ displayClass }: QuartzComponentProps) => {
    return (
      <section class={classNames(displayClass, "brain-home")} data-cfg={cfg}>
        <div class="brain-card">
          <div class="brain-wrap">
            <canvas
              class="brain-canvas"
              role="img"
              aria-label="Graph of the knowledge base's pages, grouped by wiki folder. Use the folder buttons and search box below for keyboard access."
            ></canvas>
            <div class="brain-hint">Drag pages or the background · scroll to zoom</div>
            <div class="brain-controls">
              <button class="brain-btn" data-act="zin" aria-label="Zoom in" title="Zoom in">
                <svg viewBox="0 0 16 16">
                  <path
                    d="M8 3v10M3 8h10"
                    stroke="currentColor"
                    stroke-width="1.6"
                    stroke-linecap="round"
                  />
                </svg>
              </button>
              <button class="brain-btn" data-act="zout" aria-label="Zoom out" title="Zoom out">
                <svg viewBox="0 0 16 16">
                  <path
                    d="M3 8h10"
                    stroke="currentColor"
                    stroke-width="1.6"
                    stroke-linecap="round"
                  />
                </svg>
              </button>
              <button class="brain-btn" data-act="reset" aria-label="Reset view" title="Reset view">
                <svg
                  viewBox="0 0 16 16"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.5"
                  stroke-linecap="round"
                >
                  <path d="M3 8a5 5 0 1 0 1.6-3.7" />
                  <path d="M3 2.5v3h3" />
                </svg>
              </button>
              <button
                class="brain-btn brain-fs-enter"
                data-act="fs"
                aria-label="Fullscreen"
                title="Fullscreen"
              >
                <svg
                  viewBox="0 0 16 16"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.5"
                  stroke-linecap="round"
                >
                  <path d="M2.5 6V2.5H6M10 2.5h3.5V6M13.5 10v3.5H10M6 13.5H2.5V10" />
                </svg>
              </button>
              <button
                class="brain-btn brain-fs-exit"
                data-act="fsexit"
                aria-label="Exit fullscreen"
                title="Exit fullscreen"
              >
                <svg
                  viewBox="0 0 16 16"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.5"
                  stroke-linecap="round"
                >
                  <path d="M6 2.5V6H2.5M13.5 6H10V2.5M10 13.5V10h3.5M2.5 10H6v3.5" />
                </svg>
              </button>
            </div>
          </div>
          <aside class="brain-detail" hidden aria-live="polite"></aside>
        </div>

        <div class="brain-legend" aria-label="Wiki folders" hidden={opts.legend === false}></div>
        <p class="brain-caveat" hidden={opts.stats === false}>
          <span class="brain-stats"></span>
          <button type="button" class="brain-dashed" hidden></button>
        </p>

        <form class="brain-ask" autocomplete="off" role="search">
          <svg class="brain-lead" viewBox="0 0 24 24" aria-hidden="true">
            <circle cx="11" cy="11" r="6.5" fill="none" stroke="currentColor" stroke-width="2" />
            <path
              d="M16 16l4.5 4.5"
              stroke="currentColor"
              stroke-width="2"
              stroke-linecap="round"
            />
          </svg>
          <input
            class="brain-q"
            type="text"
            placeholder="Search every page…"
            aria-label="Search every page"
          />
          <button class="brain-go" type="submit" aria-label="Search">
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2.2"
              stroke-linecap="round"
              stroke-linejoin="round"
            >
              <path d="M12 19V5M5.5 11.5L12 5l6.5 6.5" />
            </svg>
          </button>
        </form>
        {opts.suggestions.length > 0 && (
          <div class="brain-suggest">
            {opts.suggestions.map((s) => (
              <button class="brain-sg" type="button" data-q={s}>
                {s}
              </button>
            ))}
          </div>
        )}

        <div class="brain-shortcuts"></div>
        <div class="brain-results" aria-live="polite"></div>
      </section>
    )
  }

  BrainHome.css = style
  BrainHome.afterDOMLoaded = script

  return BrainHome
}) satisfies QuartzComponentConstructor
