import fs from "fs"
import path from "path"
import { PageLayout, SharedLayout } from "./quartz/cfg"
import * as Component from "./quartz/components"

// Explorer order and folder labels, written by `brain site` (kb-explorer.json).
// The explorer serialises its functions to the browser, so the data is baked into
// the function bodies rather than captured in a closure.
const explorerData = (() => {
  try {
    // Quartz is always run from site/, and bundles this file, so resolve from the cwd.
    return JSON.parse(fs.readFileSync(path.join(process.cwd(), "kb-explorer.json"), "utf-8"))
  } catch {
    return { rank: {}, labels: {} }
  }
})()

const explorer = Component.Explorer({
  sortFn: new Function(
    "a",
    "b",
    `const rank = ${JSON.stringify(explorerData.rank)};
     const key = (n) => n.slug.replace(/\\/index$/, "");
     const ra = key(a) in rank ? rank[key(a)] : 1e12;
     const rb = key(b) in rank ? rank[key(b)] : 1e12;
     if (ra !== rb) return ra - rb;
     if (a.isFolder !== b.isFolder) return a.isFolder ? -1 : 1;
     return a.displayName.localeCompare(b.displayName, undefined, { numeric: true, sensitivity: "base" });`,
  ) as any,
  mapFn: new Function(
    "node",
    `const labels = ${JSON.stringify(explorerData.labels)};
     if (node.isFolder && node.slug.replace(/\\/index$/, "") in labels) {
       node.displayName = labels[node.slug.replace(/\\/index$/, "")];
     }`,
  ) as any,
})

const isHome = (page: { fileData: { slug?: string } }) => page.fileData.slug === "index"
const notHome = (page: { fileData: { slug?: string } }) => !isHome(page)

// Fixed bar across the top of every page: one tab per top-level vault folder.
// `brain site` replaces this list for each brain.
const topNav = Component.TopNav({
  tabs: [
    { label: "Brain", slug: "index", match: ["index"] },
    { label: "Datasets", slug: "datasets/index", match: ["datasets/"] },
  ],
  right: [Component.Darkmode()],
})

// Search and the explorer, on every page except Home (Home is the full-width graph
// with its own search).
const leftSidebar = [
  Component.ConditionalRender({ component: Component.Search(), condition: notHome }),
  Component.ConditionalRender({ component: explorer, condition: notHome }),
]

// Datasets page only: the dashboard for the AiiDA runs people share (`brain update`).
const datasetDashboard = Component.ConditionalRender({
  component: Component.DatasetDashboard({
    manifest: "datasets/aiida/index.json",
    sample: "datasets/sample-aiida-calculations.json",
  }),
  condition: (page) => page.fileData.slug === "datasets/index",
})

// components shared across all pages
export const sharedPageComponents: SharedLayout = {
  head: Component.Head(),
  header: [topNav],
  afterBody: [],
  footer: Component.Footer({ links: {} }),
}

// components for pages that display a single page (e.g. a single note)
export const defaultContentPageLayout: PageLayout = {
  beforeBody: [
    Component.ConditionalRender({ component: Component.Breadcrumbs(), condition: notHome }),
    Component.ConditionalRender({ component: Component.ArticleTitle(), condition: notHome }),
    Component.ConditionalRender({ component: Component.ContentMeta(), condition: notHome }),
    Component.ConditionalRender({ component: Component.TagList(), condition: notHome }),
    // Home page only: the full graph of pages and links, with search.
    Component.ConditionalRender({
      component: Component.BrainHome({
        labels: explorerData.labels,
        rank: explorerData.rank,
        suggestions: [],
      }),
      condition: isHome,
    }),
    datasetDashboard,
  ],
  left: leftSidebar,
  right: [
    // Home has no side panels: the graph replaces them.
    Component.ConditionalRender({ component: Component.Graph(), condition: notHome }),
    Component.ConditionalRender({
      component: Component.DesktopOnly(Component.TableOfContents()),
      condition: notHome,
    }),
    Component.ConditionalRender({ component: Component.Backlinks(), condition: notHome }),
  ],
}

// components for pages that display lists of pages  (e.g. tags or folders)
export const defaultListPageLayout: PageLayout = {
  beforeBody: [
    Component.Breadcrumbs(),
    Component.ArticleTitle(),
    Component.ContentMeta(),
    datasetDashboard,
  ],
  left: leftSidebar,
  right: [],
}
