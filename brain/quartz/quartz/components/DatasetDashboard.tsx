import { QuartzComponent, QuartzComponentConstructor, QuartzComponentProps } from "./types"
// @ts-ignore
import script from "./scripts/dataset.inline"
import style from "./styles/dataset.scss"
import { classNames } from "../util/lang"
import { joinSegments, pathToRoot } from "../util/path"

// The Datasets page: the AiiDA runs people share with `brain update` (one file per
// person in datasets/aiida/, listed in a manifest), with a source box, job status,
// pipeline and person chips, filters, a column chooser, CSV and a Python snippet. Until
// a real export exists, it shows the bundled sample file, labelled as sample data.

interface DatasetDashboardOptions {
  /** Published path of the manifest, e.g. "datasets/aiida/index.json":
   *  { "files": ["ada-lovelace.json", ...] }, paths relative to the manifest. */
  manifest: string
  /** Fallback file in quartz/static, shown with a "sample data" banner. */
  sample: string
}

export default ((opts: DatasetDashboardOptions) => {
  const DatasetDashboard: QuartzComponent = ({ displayClass, fileData }: QuartzComponentProps) => {
    const root = pathToRoot(fileData.slug!)
    return (
      <section
        class={classNames(displayClass, "ds")}
        data-src={joinSegments(root, opts.manifest)}
        data-sample={joinSegments(root, "static", opts.sample)}
      >
        <div class="ds-banner" hidden></div>

        <div class="ds-srcrow">
          <section class="ds-source">
            <div class="ds-src-head">
              <strong>Source</strong>
              <span class="ds-seg" role="radiogroup" aria-label="Source">
                <button type="button" data-m="all" class="on">
                  All
                </button>
                <button type="button" data-m="folder">
                  Folder
                </button>
                <button type="button" data-m="group">
                  Group
                </button>
                <button type="button" data-m="query">
                  Query
                </button>
              </span>
              <span class="ds-src-summary"></span>
              <button type="button" class="ds-linkbtn ds-src-toggle">
                Exports
              </button>
            </div>
            <div class="ds-src-body" hidden></div>
            <ul class="ds-src-list" hidden></ul>
          </section>
          <aside class="ds-statusbox"></aside>
        </div>

        <div class="ds-bar ds-pipelines"></div>
        <div class="ds-bar ds-people"></div>

        <div class="ds-bar">
          <label class="ds-lbl" title="Stars are kept in this browser">
            <input type="checkbox" class="ds-starred" /> ★ Starred only
          </label>
          <label class="ds-lbl">
            <input type="checkbox" class="ds-latest" /> Latest run only
          </label>
          <label class="ds-lbl">
            <input type="checkbox" class="ds-unfinished" checked /> Unfinished runs
          </label>
          <span class="ds-spacer"></span>
          <button type="button" class="ds-btn ds-csv">
            Download CSV
          </button>
          <button type="button" class="ds-btn ds-py">
            Python
          </button>
        </div>

        <div class="ds-pypanel" hidden>
          <div class="ds-py-head">
            <strong>Load this view in Python or Jupyter</strong>
            <span class="ds-muted">
              Matches the pipeline, person, filters, columns and sort on screen. Reads the
              export files in the brain's <code>vault/datasets/aiida</code> folder.
            </span>
            <span class="ds-spacer"></span>
            <button type="button" class="ds-btn ds-py-copy">
              Copy
            </button>
            <button type="button" class="ds-linkbtn ds-py-close">
              Close
            </button>
          </div>
          <pre class="ds-pycode"></pre>
        </div>

        <div class="ds-filters">
          <button type="button" class="ds-btn ds-primary ds-cols-toggle">
            Columns
          </button>
          <input type="search" class="ds-search" placeholder="Filter rows, e.g. Pt" />
          <span class="ds-sep"></span>
          <span class="ds-muted">Filters</span>
          <span class="ds-fchips"></span>
          <button type="button" class="ds-btn ds-addfilter">
            + Add filter
          </button>
          <button type="button" class="ds-linkbtn ds-clearfilters" hidden>
            Clear filters
          </button>
        </div>
        <div class="ds-feditor" hidden></div>

        <div class="ds-layout">
          <div class="ds-tablewrap">
            <table class="ds-table">
              <thead></thead>
              <tbody></tbody>
            </table>
          </div>
          <aside class="ds-panel" hidden></aside>
        </div>
        <div class="ds-foot"></div>
      </section>
    )
  }

  DatasetDashboard.css = style
  DatasetDashboard.afterDOMLoaded = script
  return DatasetDashboard
}) satisfies QuartzComponentConstructor<DatasetDashboardOptions>
