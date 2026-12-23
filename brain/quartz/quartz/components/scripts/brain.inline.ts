import type { ContentDetails } from "../../plugins/emitters/contentIndex"
import {
  SimulationNodeDatum,
  forceSimulation,
  forceLink,
  forceManyBody,
  forceX,
  forceY,
  forceCollide,
} from "d3"
import { FullSlug, getFullSlug, resolveRelative } from "../../util/path"

// Home-page graph and search. Data comes only from Quartz's content index:
// nodes are published pages, lines are the links in those pages, clusters are folders.
// The layout is a live force simulation (d3-force), as in Quartz's and Obsidian's graph
// views: nodes keep moving, can be dragged, and settle again when released.

// core: a wiki's root; hub: a folder or head node; sub: a node below a head node (flat brain)
type Kind = "core" | "hub" | "sub" | "page"

type Cluster = { id: string; name: string; color: string; ax: number; ay: number }

type Node = SimulationNodeDatum & {
  id: string
  title: string
  kind: Kind
  cluster: string
  text: string
  out: Node[]
  inc: Node[]
  nb: Node[]
  r: number
  x: number
  y: number
  private?: boolean // a private note: shown on this computer only
}

// What a line stands for (flat brain): a link written in a page, a reviewed connection,
// a page's place in a node, or a suggestion (related pages, suggested nodes): drawn dashed.
// `up`: the end that is the other's node; `asked`: a `link:`.
type Link = {
  source: Node
  target: Node
  same: boolean
  suggested?: boolean
  up?: Node
  asked?: boolean
}

type BrainCfg = {
  labels: Record<string, string>
  rank: Record<string, number>
  graph?: { links: boolean }
  shortcuts?: string[]
  shortcutCount?: number
}

const HIDE_SUGGESTED = "brain-hide-suggested"

// Rows of links under the search box from this browser's bookmarks and visits (written by
// the Bookmark component's script): pages people come back to, without searching.
function renderShortcuts(root: HTMLElement, index: Record<string, ContentDetails>, cfg: BrainCfg) {
  const box = root.querySelector(".brain-shortcuts") as HTMLElement | null
  if (!box) return
  const read = <T,>(key: string, fallback: T): T => {
    try {
      return JSON.parse(localStorage.getItem(key) ?? "") ?? fallback
    } catch {
      return fallback
    }
  }
  const visits = read<Record<string, { n: number; t: number }>>("brain-visits", {})
  const max = cfg.shortcutCount ?? 6
  const lists: Record<string, [string, string[]]> = {
    bookmarks: ["Bookmarked", read<string[]>("brain-bookmarks", [])],
    recent: ["Recently visited", Object.keys(visits).sort((a, b) => visits[b].t - visits[a].t)],
    frequent: ["Most visited", Object.keys(visits).sort((a, b) => visits[b].n - visits[a].n)],
  }
  const here = getFullSlug(window)
  const rows = (cfg.shortcuts ?? [])
    .filter((k) => k in lists)
    .map((k) => {
      const [label, slugs] = lists[k]
      const items = slugs.filter((s) => s in index).slice(0, max)
      if (!items.length) return ""
      return `<div class="brain-shortcut-row"><span class="brain-shortcut-label">${esc(label)}</span>${items
        .map((s) => `<a class="brain-sg internal" href="${resolveRelative(here, s as FullSlug)}">${esc(index[s].title || s)}</a>`)
        .join("")}</div>`
    })
  box.innerHTML = rows.join("")
}

const LOOSE = "_loose" // pages in no node yet
const LOOSE_COLOR = "#9aa5a0"

// Cluster colours: hues spread around the theme's accent (`secondary`), so neighbouring
// clusters stay distinguishable and a brain's own theme recolours the graph.
const OFFSETS = [0, 32, -32, 64, -64, 16, -16, 48, -48, 80, -80, 96]
const LIGHTNESS = [0, 8, -6, 4, -10, 12]

function accentHsl(): [number, number, number] {
  const fallback: [number, number, number] = [143, 69, 33]
  // From <body>, not <html>: with `brain site --theme`, @quartz-themes/core sets
  // `--secondary: var(--text-accent)` on body, which <html> cannot see. Body still
  // inherits whatever site/custom.scss or quartz.config.ts set on :root.
  const value = getComputedStyle(document.body).getPropertyValue("--secondary").trim()
  const ctx = document.createElement("canvas").getContext("2d")
  if (!value || !ctx) return fallback
  ctx.fillStyle = "#000"
  ctx.fillStyle = value // the browser normalises any CSS colour to #rrggbb or rgba()
  const m = String(ctx.fillStyle).match(/^#(..)(..)(..)$|^rgba?\((\d+),\s*(\d+),\s*(\d+)/)
  if (!m) return fallback
  const [r, g, b] = (m[1] ? [m[1], m[2], m[3]].map((x) => parseInt(x, 16)) : [m[4], m[5], m[6]].map(Number)).map(
    (x) => x / 255,
  )
  const max = Math.max(r, g, b)
  const min = Math.min(r, g, b)
  const l = (max + min) / 2
  const d = max - min
  if (d === 0) return [0, 0, l * 100]
  const s = d / (1 - Math.abs(2 * l - 1))
  const h = max === r ? ((g - b) / d) % 6 : max === g ? (b - r) / d + 2 : (r - g) / d + 4
  return [(h * 60 + 360) % 360, s * 100, l * 100]
}

function themePalette(): { palette: string[]; core: string } {
  const [h, s, l] = accentHsl()
  const sat = Math.max(35, Math.min(75, s))
  const clamp = (x: number) => Math.max(25, Math.min(55, x))
  return {
    palette: OFFSETS.map((o, i) => `hsl(${(h + o + 360) % 360} ${sat}% ${clamp(l + LIGHTNESS[i % 6])}%)`),
    core: `hsl(${h} ${sat}% ${Math.max(14, Math.min(l, 50) - 20)}%)`,
  }
}
const HIDDEN = new Set(["index", "log"])
const RING = 430 // world-space radius of the ring of folder anchors

const esc = (s: string) =>
  s.replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!,
  )
const clamp = (v: number, a: number, b: number) => Math.max(a, Math.min(b, v))
const norm = (s: string) => s.replace(/^\/+|\/+$/g, "").replace(/\/index$/, "")

// A flat brain (every page in brain/): clusters are head nodes, from each page's nodes;
// lines are links, reviewed connections, membership and suggestions. Pages in no node
// float in the middle with no lines until they connect.
function buildFlatGraph(index: Record<string, ContentDetails>, cfg: BrainCfg) {
  const nodes: Node[] = []
  const byId = new Map<string, Node>()
  const clusters = new Map<string, Cluster>()
  const label = (head: string) => cfg.labels["brain/" + head] ?? head.replace(/-/g, " ")
  const infoOf = new Map<string, NonNullable<ContentDetails["brain"]>>()
  for (const [slug, d] of Object.entries(index)) {
    const id = norm(slug)
    const b = d.brain
    if (!b || id === "brain" || !(id.startsWith("brain/") || id.startsWith("private/"))) continue
    infoOf.set(id, b)
    const cluster = b.cluster || LOOSE
    const n: Node = {
      id,
      title: String(d.title || id.split("/").pop()),
      kind: b.head ? "hub" : b.node ? "sub" : "page",
      cluster,
      text: d.content ?? "",
      out: [],
      inc: [],
      nb: [],
      r: 0,
      x: 0,
      y: 0,
      private: b.private,
    }
    nodes.push(n)
    byId.set(id, n)
    if (!clusters.has(cluster)) {
      const name = cluster === LOOSE ? "In no node yet" : label(cluster)
      clusters.set(cluster, { id: cluster, name, color: "", ax: 0, ay: 0 })
    }
  }
  const links: Link[] = []
  const seen = new Map<string, Link>()
  const nodeSlug = new Map<string, string>()
  for (const [slug, d] of Object.entries(index)) if (d.brain?.node) nodeSlug.set(d.brain.node, norm(slug))
  // A page is joined to the nodes nearest to it only. A link in the text or a reviewed connection
  // to a node further up (or from it) is in the details, not a second line. Only `link:`, which
  // asks for a line, always draws one.
  const far = (a: Node, b: Node) =>
    !!infoOf.get(a.id)?.above?.some((s) => norm(s) === b.id) ||
    !!infoOf.get(b.id)?.above?.some((s) => norm(s) === a.id)
  function connect(
    a: Node | undefined,
    b: Node | undefined,
    suggested: boolean,
    directed = true,
    always = false,
  ) {
    if (!a || !b || a === b) return
    // listed in the details, whether or not it gets a line of its own
    if (directed && !a.out.includes(b)) {
      a.out.push(b)
      b.inc.push(a)
    }
    if (!always && far(a, b)) return
    const key = a.id < b.id ? a.id + "|" + b.id : b.id + "|" + a.id
    const had = seen.get(key)
    if (had) {
      if (!suggested) had.suggested = false // a confirmed line wins over a suggestion
      return
    }
    const l: Link = { source: a, target: b, same: a.cluster === b.cluster, suggested }
    seen.set(key, l)
    links.push(l)
    a.nb.push(b)
    b.nb.push(a)
  }
  const between = (a: Node, b?: Node) =>
    b && seen.get(a.id < b.id ? a.id + "|" + b.id : b.id + "|" + a.id)
  function under(n: Node, node?: Node) {
    connect(n, node, false, false)
    const l = between(n, node)
    if (l) l.up = node
  }
  const showLinks = cfg.graph?.links !== false
  for (const n of nodes) {
    const b = infoOf.get(n.id)
    if (!b) continue
    for (const r of b.relations) {
      const other = byId.get(norm(r.target))
      connect(n, other, false, true, r.type === "linked")
      const l = between(n, other)
      if (l && r.type === "linked") l.asked = true
    }
    if (showLinks) for (const t of b.links) connect(n, byId.get(norm(t)), false)
    for (const m of b.nodes) under(n, byId.get(nodeSlug.get(m) ?? ""))
    for (const p of b.partOf) under(n, byId.get(nodeSlug.get(p) ?? ""))
    for (const m of b.suggested) connect(n, byId.get(nodeSlug.get(m) ?? ""), true, false)
    for (const t of b.related) connect(n, byId.get(norm(t)), true, false)
  }
  const rank = (id: string) => cfg.rank["brain/" + id] ?? 1e12
  const ring = [...clusters.values()]
    .filter((c) => c.id !== LOOSE)
    .sort((a, b) => rank(a.id) - rank(b.id) || a.name.localeCompare(b.name))
  ring.forEach((c, i) => {
    const ang = -Math.PI / 2 + (i * Math.PI * 2) / Math.max(ring.length, 1)
    c.ax = Math.cos(ang) * RING
    c.ay = Math.sin(ang) * RING
    c.color = themePalette().palette[i % OFFSETS.length]
  })
  const loose = clusters.get(LOOSE)
  if (loose) loose.color = LOOSE_COLOR
  for (const n of nodes) {
    n.r = n.kind === "hub" ? 11 : n.kind === "sub" ? 8 : 4.5 + Math.min(n.nb.length, 10) * 0.6
    const c = clusters.get(n.cluster)!
    const ang = Math.random() * Math.PI * 2,
      rad = n.cluster === LOOSE ? 60 + Math.random() * 160 : 30 + Math.random() * 60
    n.x = c.ax * 0.6 + Math.cos(ang) * rad
    n.y = c.ay * 0.6 + Math.sin(ang) * rad
  }
  // pages in no node are drawn (grey, in the middle) but get no legend button
  const order = [...ring]
  return { nodes, byId, links, clusters, order }
}

function buildGraph(index: Record<string, ContentDetails>, cfg: BrainCfg) {
  if (Object.values(index).some((d) => d.brain)) return buildFlatGraph(index, cfg)
  const nodes: Node[] = []
  const byId = new Map<string, Node>()
  const clusters = new Map<string, Cluster>()
  const isWiki = (s: string) => s in cfg.labels && !s.includes("/")

  function clusterOf(id: string): string {
    const segs = id.split("/")
    if (segs.length >= 2) {
      const folder = segs[0] + "/" + segs[1]
      if (folder in cfg.labels || segs.length >= 3) return folder
    }
    return segs[0]
  }

  for (const [slug, d] of Object.entries(index)) {
    const id = norm(slug)
    if (HIDDEN.has(id) || id.startsWith("tags")) continue
    const cluster = clusterOf(id)
    const kind: Kind = isWiki(id) ? "core" : id === cluster ? "hub" : "page"
    const n: Node = {
      id,
      title: d.title || id.split("/").pop()!,
      kind,
      cluster,
      text: d.content ?? "",
      out: [],
      inc: [],
      nb: [],
      r: 0,
      x: 0,
      y: 0,
    }
    nodes.push(n)
    byId.set(id, n)
    if (!clusters.has(cluster)) {
      const name = cfg.labels[cluster] ?? cluster.split("/").pop()!.replace(/-/g, " ")
      clusters.set(cluster, { id: cluster, name, color: "", ax: 0, ay: 0 })
    }
  }

  // Sections without a sidebar label (e.g. applications/) take their own page's title.
  for (const c of clusters.values()) {
    const page = byId.get(c.id)
    if (!(c.id in cfg.labels) && page) c.name = page.title
  }

  const links: Link[] = []
  const seen = new Set<string>()
  for (const [slug, d] of Object.entries(index)) {
    const a = byId.get(norm(slug))
    if (!a) continue
    for (const l of d.links ?? []) {
      const b = byId.get(norm(l))
      if (!b || b === a) continue
      if (!a.out.includes(b)) a.out.push(b)
      if (!b.inc.includes(a)) b.inc.push(a)
      const key = a.id < b.id ? a.id + "|" + b.id : b.id + "|" + a.id
      if (seen.has(key)) continue
      seen.add(key)
      links.push({ source: a, target: b, same: a.cluster === b.cluster })
      a.nb.push(b)
      b.nb.push(a)
    }
  }

  // Wiki roots sit in the middle; folders go round a ring in sidebar order.
  const rank = (id: string) => cfg.rank[id] ?? 1e12
  const ring = [...clusters.values()]
    .filter((c) => !isWiki(c.id))
    .sort((a, b) => rank(a.id) - rank(b.id) || a.name.localeCompare(b.name))
  ring.forEach((c, i) => {
    const ang = -Math.PI / 2 + (i * Math.PI * 2) / Math.max(ring.length, 1)
    c.ax = Math.cos(ang) * RING
    c.ay = Math.sin(ang) * RING
    c.color = themePalette().palette[i % OFFSETS.length]
  })
  for (const c of clusters.values()) if (isWiki(c.id)) c.color = themePalette().core

  // Start each node near its folder, so the graph visibly unfolds on load.
  for (const n of nodes) {
    n.r = n.kind === "core" ? 13 : n.kind === "hub" ? 10 : 4.5 + Math.min(n.nb.length, 10) * 0.6
    const c = clusters.get(n.cluster)!
    const ang = Math.random() * Math.PI * 2,
      rad = 30 + Math.random() * 60
    n.x = c.ax * 0.6 + Math.cos(ang) * rad
    n.y = c.ay * 0.6 + Math.sin(ang) * rad
  }

  const order = [...clusters.values()].sort(
    (a, b) => (isWiki(a.id) ? -1 : 0) - (isWiki(b.id) ? -1 : 0) || rank(a.id) - rank(b.id),
  )
  return { nodes, byId, links, clusters, order }
}

// ---------- search ----------

const STOP = new Set(
  "a an and are as at be by for from how in is it of on or the to what which with we our".split(
    " ",
  ),
)
const tokens = (q: string) =>
  q
    .toLowerCase()
    .split(/[^\p{L}\p{N}+\-.]+/u)
    .map((t) => t.replace(/^[.\-]+|[.\-]+$/g, ""))
    .filter((t) => t && !STOP.has(t))

function countOf(hay: string, needle: string, cap: number) {
  let n = 0,
    i = hay.indexOf(needle)
  while (i !== -1 && n < cap) {
    n++
    i = hay.indexOf(needle, i + needle.length)
  }
  return n
}

function searchNodes(nodes: Node[], q: string) {
  const ts = tokens(q)
  if (!ts.length) return []
  const out: { n: Node; score: number }[] = []
  for (const n of nodes) {
    const title = n.title.toLowerCase(),
      path = n.id.toLowerCase(),
      text = n.text.toLowerCase()
    let score = 0,
      all = true
    for (const t of ts) {
      const inTitle = title.includes(t),
        inPath = path.includes(t),
        c = countOf(text, t, 8)
      if (!inTitle && !inPath && !c) {
        all = false
        break
      }
      score += (inTitle ? 10 : 0) + (title.startsWith(t) ? 4 : 0) + (inPath ? 3 : 0) + c
    }
    if (all) out.push({ n, score: score + (n.kind !== "page" ? 0.5 : 0) })
  }
  return out.sort((a, b) => b.score - a.score || a.n.title.localeCompare(b.n.title)).map((r) => r.n)
}

function snippet(text: string, q: string, len = 170) {
  const ts = tokens(q)
  const low = text.toLowerCase()
  let at = -1
  for (const t of ts) {
    const i = low.indexOf(t)
    if (i !== -1 && (at === -1 || i < at)) at = i
  }
  const start = at < 0 ? 0 : Math.max(0, at - 50)
  let s = text.slice(start, start + len).replace(/\s+/g, " ")
  if (start > 0) s = "…" + s
  if (start + len < text.length) s += "…"
  let html = esc(s)
  for (const t of ts.sort((a, b) => b.length - a.length)) {
    const re = new RegExp("(" + esc(t).replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + ")", "gi")
    html = html.replace(re, "<mark>$1</mark>")
  }
  return html
}

// ---------- per-page setup ----------

async function setupBrain(root: HTMLElement) {
  const currentSlug = getFullSlug(window)
  const cfg = JSON.parse(root.dataset.cfg ?? "{}") as BrainCfg
  const index = (await fetchData) as Record<string, ContentDetails>
  if (!root.isConnected) return
  const { nodes, byId, links, clusters, order } = buildGraph(index, cfg)

  const $ = <T extends HTMLElement>(s: string) => root.querySelector(s) as T
  const canvas = $<HTMLCanvasElement>(".brain-canvas")
  const ctx = canvas.getContext("2d")!
  const wrap = $(".brain-wrap")
  const card = $(".brain-card")
  const detail = $(".brain-detail")
  const results = $(".brain-results")
  const input = $<HTMLInputElement>(".brain-q")
  const ac = new AbortController()
  const on = { signal: ac.signal }

  const href = (n: Node) => resolveRelative(currentSlug, n.id as FullSlug)
  renderShortcuts(root, index, cfg)

  const orphans = nodes.filter((n) => n.kind === "page" && n.nb.length === 0).length
  $(".brain-stats").textContent =
    `${nodes.length} pages · ${links.length} links · ${orphans} pages with no links yet`
  if (clusters.has(LOOSE) || nodes.some((n) => n.kind === "sub")) {
    const loose = nodes.filter((n) => n.cluster === LOOSE).length
    const sugg = links.filter((l) => l.suggested).length
    $(".brain-stats").textContent =
      `${nodes.length} pages · ${links.length - sugg} connections · ${sugg} suggested (dashed)` +
      (loose ? ` · ${loose} in no node yet` : "")
  }

  // ---------- view state ----------
  let W = 0,
    H = 0,
    dpr = 1,
    k0 = 1
  const view = { k: 1, x: 0, y: 0 }
  let selected: Node | null = null,
    hovered: Node | null = null,
    dragging: Node | null = null,
    hits = new Set<Node>(),
    clusterFocus: string | null = null,
    needsDraw = true,
    hideSuggested = false,
    anim: ((now: number) => void) | null = null
  try {
    hideSuggested = localStorage.getItem(HIDE_SUGGESTED) === "1"
  } catch {
    // no storage in this browser: shown
  }

  function resize() {
    const w = wrap.clientWidth,
      h = wrap.clientHeight
    if (!w || !h) return
    const first = !W
    const cx = (W / 2 - view.x) / view.k,
      cy = (H / 2 - view.y) / view.k,
      rel = view.k / k0
    W = w
    H = h
    dpr = Math.min(window.devicePixelRatio || 1, 2.5)
    canvas.width = Math.round(W * dpr)
    canvas.height = Math.round(H * dpr)
    k0 = Math.min(W, H) / (2 * (RING + 170))
    if (first) Object.assign(view, { k: k0, x: W / 2, y: H / 2 })
    else {
      view.k = k0 * rel
      view.x = W / 2 - cx * view.k
      view.y = H / 2 - cy * view.k
    }
    needsDraw = true
  }
  const ro = new ResizeObserver(resize)
  ro.observe(wrap)

  function animateTo(t: { k: number; x: number; y: number }, ms = 450) {
    const s = { ...view },
      t0 = performance.now()
    anim = (now) => {
      const p = clamp((now - t0) / ms, 0, 1),
        e = 1 - Math.pow(1 - p, 3)
      view.k = s.k + (t.k - s.k) * e
      view.x = s.x + (t.x - s.x) * e
      view.y = s.y + (t.y - s.y) * e
      needsDraw = true
      if (p >= 1) anim = null
    }
  }
  // Fit every node in view (leaving room for labels); this becomes the "home" zoom.
  function fitTarget() {
    let x0 = Infinity,
      y0 = Infinity,
      x1 = -Infinity,
      y1 = -Infinity
    for (const n of nodes) {
      x0 = Math.min(x0, n.x)
      y0 = Math.min(y0, n.y)
      x1 = Math.max(x1, n.x)
      y1 = Math.max(y1, n.y)
    }
    const k = clamp(Math.min((W - 160) / (x1 - x0 || 1), (H - 110) / (y1 - y0 || 1)), 0.2, 3)
    k0 = k
    return { k, x: W / 2 - ((x0 + x1) / 2) * k, y: H / 2 - ((y0 + y1) / 2 + 8) * k }
  }
  const resetView = () => animateTo(fitTarget(), 700)
  let fitted = false,
    touched = false
  const focusWorld = (x: number, y: number, k: number) =>
    animateTo({ k, x: W / 2 - x * k, y: H / 2 - y * k })
  function zoomAt(f: number, sx: number, sy: number) {
    const k2 = clamp(view.k * f, k0 * 0.4, k0 * 8),
      r = k2 / view.k
    view.x = sx - (sx - view.x) * r
    view.y = sy - (sy - view.y) * r
    view.k = k2
    needsDraw = true
  }
  const nodeScreenR = (n: Node) =>
    n.r * clamp(Math.min(W, H) / 700, 0.6, 1.3) * Math.pow(view.k / k0, 0.5)
  const toWorld = (sx: number, sy: number) => ({
    x: (sx - view.x) / view.k,
    y: (sy - view.y) / view.k,
  })

  // The lines lit for one page: its way up through its nodes to the main one, everything
  // under it at every level, and its `link:` lines. Its other connections and the suggestions stay in the
  // background, and are listed in its details. Without nodes: every line but suggestions.
  const nested = links.some((l) => l.up)
  function trackOf(n: Node): Set<Link> {
    const track = new Set<Link>()
    const todo = [n]
    const been = new Set<Node>(todo)
    while (todo.length) {
      const at = todo.pop()!
      for (const l of links) {
        if (l.source !== at && l.target !== at) continue
        const climbs = !!l.up && l.up !== at
        if (climbs || (at === n && (l.up || l.asked || (!nested && !l.suggested)))) track.add(l)
        if (climbs && !been.has(l.up!)) {
          been.add(l.up!)
          todo.push(l.up!)
        }
      }
    }
    const below = [n]
    const seenBelow = new Set<Node>(below)
    while (below.length) {
      const at = below.pop()!
      for (const l of links) {
        if (l.up !== at) continue
        track.add(l)
        const child = l.source === at ? l.target : l.source
        if (!seenBelow.has(child)) {
          seenBelow.add(child)
          below.push(child)
        }
      }
    }
    return track
  }

  // What is lit: a selection, then search hits, then a folder, then the hovered page.
  function focus(): { nodes: Set<Node>; links: Set<Link> } | null {
    const centre = selected ?? (hits.size || clusterFocus ? null : (dragging ?? hovered))
    if (centre) {
      const track = trackOf(centre)
      return {
        nodes: new Set([centre, ...[...track].flatMap((l) => [l.source, l.target])]),
        links: track,
      }
    }
    if (!hits.size && !clusterFocus) return null
    const on = hits.size ? hits : new Set(nodes.filter((n) => n.cluster === clusterFocus))
    return {
      nodes: on,
      links: new Set(links.filter((l) => !l.suggested && on.has(l.source) && on.has(l.target))),
    }
  }

  // ---------- live simulation ----------
  const sim = forceSimulation<Node>(nodes)
    .force(
      "link",
      forceLink<Node, Link>(links)
        .distance((l) => (l.same ? 55 : 130))
        .strength((l) => (l.same ? 0.5 : 0.12)),
    )
    .force(
      "charge",
      forceManyBody<Node>()
        .strength((n) => (n.kind === "page" ? -110 : -320))
        .distanceMax(420),
    )
    .force("x", forceX<Node>((n) => clusters.get(n.cluster)!.ax).strength(0.06))
    .force("y", forceY<Node>((n) => clusters.get(n.cluster)!.ay).strength(0.06))
    .force(
      "collide",
      forceCollide<Node>((n) => n.r + 6),
    )
    .alphaDecay(0.018)
    .velocityDecay(0.38)
    .on("tick", () => {
      needsDraw = true
      // once the first layout has mostly settled, zoom to fit it (unless the user has moved)
      if (!fitted && W && sim.alpha() < 0.3) {
        fitted = true
        if (!touched) resetView()
      }
    })

  // ---------- theme ----------
  let theme = readTheme()
  function readTheme() {
    const cs = getComputedStyle(document.documentElement)
    const v = (name: string, fb: string) => cs.getPropertyValue(name).trim() || fb
    const dark = document.documentElement.getAttribute("saved-theme") === "dark"
    return {
      dark,
      bg: v("--light", dark ? "#161618" : "#faf8f8"),
      text: v("--dark", dark ? "#ebebec" : "#2b2b2b"),
      muted: v("--darkgray", dark ? "#d4d4d4" : "#4e4e4e"),
      font: getComputedStyle(document.body).fontFamily,
      edge: dark ? "rgba(148,211,168,.24)" : "rgba(20,110,60,.26)",
      edgeDim: dark ? "rgba(148,211,168,.06)" : "rgba(20,110,60,.07)",
      edgeOn: dark ? "rgba(148,211,168,.8)" : "rgba(26,143,73,.7)",
      halo: dark ? "rgba(22,22,24,.9)" : "rgba(250,248,248,.92)",
      pill: dark ? "#232826" : "#ffffff",
      sel: dark ? "#c7ead2" : "#0f5a30",
    }
  }
  document.addEventListener(
    "themechange",
    () => {
      theme = readTheme()
      needsDraw = true
    },
    on,
  )
  const colorOf = (n: Node) => clusters.get(n.cluster)!.color

  // ---------- drawing ----------
  function roundRect(x: number, y: number, w: number, h: number, r: number) {
    ctx.beginPath()
    ctx.moveTo(x + r, y)
    ctx.arcTo(x + w, y, x + w, y + h, r)
    ctx.arcTo(x + w, y + h, x, y + h, r)
    ctx.arcTo(x, y + h, x, y, r)
    ctx.arcTo(x, y, x + w, y, r)
    ctx.closePath()
  }

  function draw() {
    const T = theme
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    ctx.clearRect(0, 0, W, H)
    const z = view.k / k0
    const focused = focus()
    const lit = focused?.nodes
    const isLit = (n: Node) => !lit || lit.has(n)

    ctx.save()
    ctx.translate(view.x, view.y)
    ctx.scale(view.k, view.k)
    ctx.lineWidth = 1 / view.k
    ctx.strokeStyle = lit ? T.edgeDim : T.edge
    ctx.beginPath()
    for (const l of links) {
      if (l.suggested) continue
      ctx.moveTo(l.source.x, l.source.y)
      ctx.lineTo(l.target.x, l.target.y)
    }
    ctx.stroke()
    // suggestions (related pages, suggested nodes): fainter and dashed until reviewed
    ctx.setLineDash([4 / view.k, 4 / view.k])
    ctx.globalAlpha = 0.7
    ctx.beginPath()
    for (const l of links) {
      if (!l.suggested || hideSuggested) continue
      ctx.moveTo(l.source.x, l.source.y)
      ctx.lineTo(l.target.x, l.target.y)
    }
    ctx.stroke()
    ctx.setLineDash([])
    ctx.globalAlpha = 1
    if (focused) {
      ctx.lineWidth = 1.6 / view.k
      ctx.strokeStyle = T.edgeOn
      ctx.beginPath()
      for (const l of focused.links) {
        ctx.moveTo(l.source.x, l.source.y)
        ctx.lineTo(l.target.x, l.target.y)
      }
      ctx.stroke()
    }
    for (const n of nodes) {
      const r = nodeScreenR(n) / view.k
      ctx.globalAlpha = isLit(n) ? 1 : 0.15
      ctx.beginPath()
      ctx.arc(n.x, n.y, r, 0, Math.PI * 2)
      ctx.fillStyle = colorOf(n)
      ctx.fill()
      if (n.kind !== "page") {
        ctx.lineWidth = 2.2 / view.k
        ctx.strokeStyle = T.bg
        ctx.stroke()
      } else if (n.nb.length === 0) {
        // pages nobody links to yet: hollow centre
        ctx.beginPath()
        ctx.arc(n.x, n.y, r * 0.45, 0, Math.PI * 2)
        ctx.fillStyle = T.bg
        ctx.fill()
      }
      if (n.private) {
        // a private note (this computer only): dashed ring
        ctx.beginPath()
        ctx.arc(n.x, n.y, r + 2.5 / view.k, 0, Math.PI * 2)
        ctx.setLineDash([2 / view.k, 2 / view.k])
        ctx.lineWidth = 1.2 / view.k
        ctx.strokeStyle = T.text
        ctx.stroke()
        ctx.setLineDash([])
      }
      if (n === selected || n === hovered || hits.has(n)) {
        ctx.globalAlpha = 1
        ctx.beginPath()
        ctx.arc(n.x, n.y, r + 4 / view.k, 0, Math.PI * 2)
        ctx.lineWidth = 2 / view.k
        ctx.strokeStyle = n === selected ? T.sel : T.edgeOn
        ctx.stroke()
      }
    }
    ctx.globalAlpha = 1
    ctx.restore()

    // labels in screen space, skipping any that would overlap
    const placed: { x: number; y: number; w: number; h: number }[] = []
    const fits = (x: number, y: number, w: number, h: number) => {
      for (const b of placed)
        if (x < b.x + b.w && x + w > b.x && y < b.y + b.h && y + h > b.y) return false
      placed.push({ x, y, w, h })
      return true
    }
    const ordered: Node[] = []
    if (selected) ordered.push(selected)
    if (hovered) ordered.push(hovered)
    nodes.forEach((n) => n.kind !== "page" && ordered.push(n))
    if (lit) ordered.push(...lit)
    ordered.push(
      ...nodes.filter((n) => n.kind === "page").sort((a, b) => b.nb.length - a.nb.length),
    )
    const done = new Set<Node>()
    for (const n of ordered) {
      if (done.has(n)) continue
      done.add(n)
      const forced = n === selected || n === hovered
      const show =
        n.kind !== "page" ||
        forced ||
        (!!lit && lit.has(n) && (lit.size <= 14 || z >= 1.1)) ||
        z >= 1.6 ||
        (z >= 1.2 && n.nb.length >= 3)
      if (!show) continue
      if (!forced && !isLit(n) && n.kind === "page") continue
      const x = n.x * view.k + view.x,
        y = n.y * view.k + view.y,
        r = nodeScreenR(n)
      if (x < -60 || y < -20 || x > W + 60 || y > H + 20) continue
      if (n.kind !== "page") {
        ctx.font = (n.kind === "sub" ? "600 11.5px " : "600 12.5px ") + T.font
        const label = n.kind === "sub" ? n.title : clusters.get(n.cluster)!.name
        const w = ctx.measureText(label).width + 20,
          h = 24,
          bx = clamp(x - w / 2, 2, W - w - 2),
          by = y - r - h - 5
        if (!fits(bx, by, w, h) && !forced) continue
        ctx.globalAlpha = lit && !isLit(n) ? 0.45 : 1
        ctx.shadowColor = "rgba(0,0,0,.1)"
        ctx.shadowBlur = 8
        ctx.shadowOffsetY = 2
        roundRect(bx, by, w, h, 12)
        ctx.fillStyle = T.pill
        ctx.fill()
        ctx.shadowColor = "transparent"
        ctx.lineWidth = 1
        ctx.strokeStyle = "rgba(127,127,127,.15)"
        ctx.stroke()
        ctx.fillStyle = T.dark ? "#c7ead2" : colorOf(n)
        ctx.textAlign = "center"
        ctx.textBaseline = "middle"
        ctx.fillText(label, bx + w / 2, by + h / 2 + 0.5)
        ctx.globalAlpha = 1
      } else {
        ctx.font = `${forced ? 600 : 500} ${forced ? 12 : 11}px ` + T.font
        const label = n.title
        const w = ctx.measureText(label).width,
          h = 14,
          by = y + r + 3
        if (!fits(x - w / 2 - 2, by, w + 4, h) && !forced) continue
        ctx.textAlign = "center"
        ctx.textBaseline = "top"
        ctx.lineWidth = 3.5
        ctx.lineJoin = "round"
        ctx.strokeStyle = T.halo
        ctx.strokeText(label, x, by)
        ctx.fillStyle = forced ? T.text : T.muted
        ctx.fillText(label, x, by)
      }
    }
  }

  let raf = 0
  function loop(now: number) {
    if (anim) anim(now)
    if (needsDraw && W) {
      draw()
      needsDraw = false
    }
    raf = requestAnimationFrame(loop)
  }
  raf = requestAnimationFrame(loop)

  // ---------- pointer interaction ----------
  function nodeAt(sx: number, sy: number) {
    let best: Node | null = null,
      bd = Infinity
    for (const n of nodes) {
      const x = n.x * view.k + view.x,
        y = n.y * view.k + view.y,
        r = nodeScreenR(n) + 5
      const d = (x - sx) ** 2 + (y - sy) ** 2
      if (d < r * r && d < bd) {
        bd = d
        best = n
      }
    }
    return best
  }
  const ptrs = new Map<number, { x: number; y: number }>()
  let drag: {
    node: Node | null
    sx: number
    sy: number
    vx: number
    vy: number
    moved: boolean
  } | null = null
  let pinch: { d: number; k: number } | null = null
  const local = (e: PointerEvent | WheelEvent | MouseEvent) => {
    const b = canvas.getBoundingClientRect()
    return { x: e.clientX - b.left, y: e.clientY - b.top }
  }
  function release(n: Node | null) {
    if (!n) return
    n.fx = n.fy = null
    dragging = null
    sim.alphaTarget(0)
  }
  canvas.addEventListener(
    "pointerdown",
    (e) => {
      touched = true
      canvas.setPointerCapture(e.pointerId)
      const p = local(e)
      ptrs.set(e.pointerId, p)
      anim = null
      if (ptrs.size === 2) {
        const [a, b] = [...ptrs.values()]
        pinch = { d: Math.hypot(a.x - b.x, a.y - b.y), k: view.k }
        release(drag?.node ?? null)
        drag = null
        return
      }
      drag = { node: nodeAt(p.x, p.y), sx: p.x, sy: p.y, vx: view.x, vy: view.y, moved: false }
      canvas.classList.add("dragging")
    },
    on,
  )
  canvas.addEventListener(
    "pointermove",
    (e) => {
      const p = local(e)
      if (ptrs.has(e.pointerId)) ptrs.set(e.pointerId, p)
      if (pinch && ptrs.size === 2) {
        const [a, b] = [...ptrs.values()],
          d = Math.hypot(a.x - b.x, a.y - b.y)
        const target = clamp((pinch.k * d) / pinch.d, k0 * 0.4, k0 * 8)
        zoomAt(target / view.k, (a.x + b.x) / 2, (a.y + b.y) / 2)
        return
      }
      if (drag) {
        const dx = p.x - drag.sx,
          dy = p.y - drag.sy
        if (!drag.moved && dx * dx + dy * dy > 16) {
          drag.moved = true
          if (drag.node) {
            dragging = drag.node
            sim.alphaTarget(0.3).restart()
          }
        }
        if (!drag.moved) return
        if (drag.node) {
          const w = toWorld(p.x, p.y)
          drag.node.fx = w.x
          drag.node.fy = w.y
        } else {
          view.x = drag.vx + dx
          view.y = drag.vy + dy
        }
        needsDraw = true
        return
      }
      const n = nodeAt(p.x, p.y)
      if (n !== hovered) {
        hovered = n
        canvas.classList.toggle("over-node", !!n)
        needsDraw = true
      }
    },
    on,
  )
  function endPtr(e: PointerEvent) {
    ptrs.delete(e.pointerId)
    if (pinch) {
      if (ptrs.size < 2) pinch = null
      drag = null
      canvas.classList.remove("dragging")
      return
    }
    if (!drag) return
    if (drag.moved) release(drag.node)
    else if (e.type === "pointerup") selectNode(drag.node)
    drag = null
    canvas.classList.remove("dragging")
    needsDraw = true
  }
  canvas.addEventListener("pointerup", endPtr, on)
  canvas.addEventListener("pointercancel", endPtr, on)
  canvas.addEventListener(
    "pointerleave",
    () => {
      if (!drag && hovered) {
        hovered = null
        canvas.classList.remove("over-node")
        needsDraw = true
      }
    },
    on,
  )
  canvas.addEventListener(
    "wheel",
    (e) => {
      e.preventDefault()
      touched = true
      anim = null
      const p = local(e)
      zoomAt(Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0018)), p.x, p.y)
    },
    { passive: false, signal: ac.signal },
  )
  canvas.addEventListener(
    "dblclick",
    (e) => {
      const p = local(e),
        n = nodeAt(p.x, p.y)
      if (n) window.spaNavigate(new URL(href(n), window.location.toString()))
    },
    on,
  )

  function exitFs() {
    if (document.fullscreenElement) document.exitFullscreen()
    card.classList.remove("pseudo-fs")
    document.body.style.overflow = ""
  }
  root.querySelector(".brain-controls")!.addEventListener(
    "click",
    async (e) => {
      const b = (e.target as HTMLElement).closest<HTMLElement>("[data-act]")
      if (!b) return
      anim = null
      const act = b.dataset.act
      if (act === "zin") zoomAt(1.4, W / 2, H / 2)
      else if (act === "zout") zoomAt(1 / 1.4, W / 2, H / 2)
      else if (act === "reset") {
        selectNode(null)
        hits = new Set()
        clusterFocus = null
        resetView()
        markLegend()
        sim.alpha(0.6).restart()
      } else if (act === "fs") {
        try {
          if (card.requestFullscreen && document.fullscreenEnabled) {
            await card.requestFullscreen()
            return
          }
        } catch {}
        card.classList.add("pseudo-fs")
        document.body.style.overflow = "hidden"
      } else if (act === "fsexit") exitFs()
    },
    on,
  )

  // ---------- detail panel ----------
  const byTitle = (a: Node, b: Node) =>
    (a.kind === "page" ? 1 : 0) - (b.kind === "page" ? 1 : 0) || a.title.localeCompare(b.title)
  function linkList(list: Node[], max = 6) {
    const shown = [...list].sort(byTitle).slice(0, max)
    return (
      `<ul class="brain-links">${shown
        .map(
          (m) =>
            `<li><button data-node="${esc(m.id)}"><i style="background:${colorOf(m)}"></i>${esc(m.title)}</button></li>`,
        )
        .join("")}</ul>` +
      (list.length > shown.length
        ? `<div class="brain-more">+${list.length - shown.length} more</div>`
        : "")
    )
  }
  function selectNode(n: Node | null, opts: { focus?: boolean } = {}) {
    selected = n
    needsDraw = true
    if (!n) {
      detail.hidden = true
      return
    }
    if (opts.focus) focusWorld(n.x, n.y, Math.max(view.k, k0 * 1.8))
    const c = clusters.get(n.cluster)!
    const desc = n.text.replace(/\s+/g, " ").trim()
    const lead = desc.length > 200 ? desc.slice(0, 200) + "…" : desc
    const members = n.kind !== "page" ? nodes.filter((m) => m.cluster === n.cluster && m !== n) : []
    detail.innerHTML = `
      <div class="brain-d-top"><span class="brain-chip" style="--c:${c.color}">${esc(c.name)}</span><button class="brain-x" aria-label="Close details">×</button></div>
      <h3>${esc(n.title)}</h3>
      ${lead ? `<p class="brain-desc">${esc(lead)}</p>` : ""}
      ${n.out.length ? `<div class="brain-d-sub">Links to · ${n.out.length}</div>${linkList(n.out)}` : ""}
      ${n.inc.length ? `<div class="brain-d-sub">Linked from · ${n.inc.length}</div>${linkList(n.inc)}` : ""}
      ${!n.out.length && !n.inc.length && n.kind === "page" ? `<p class="brain-d-foot">No wiki page links to or from this page yet.</p>` : ""}
      ${members.length ? `<div class="brain-d-sub">In this folder · ${members.length}</div>${linkList(members, 8)}` : ""}
      <div class="brain-actions"><a class="brain-btn-p internal" href="${href(n)}">Open page</a></div>`
    detail.hidden = false
  }
  detail.addEventListener(
    "click",
    (e) => {
      const t = e.target as HTMLElement
      if (t.closest(".brain-x")) return selectNode(null)
      const b = t.closest<HTMLElement>("[data-node]")
      if (b) selectNode(byId.get(b.dataset.node!) ?? null, { focus: true })
    },
    on,
  )
  document.addEventListener(
    "keydown",
    (e) => {
      if (e.key !== "Escape") return
      if (card.classList.contains("pseudo-fs")) return exitFs()
      if (selected) selectNode(null)
    },
    on,
  )

  // ---------- legend ----------
  const legend = $(".brain-legend")
  legend.innerHTML = order
    .map(
      (c) =>
        `<button type="button" data-cl="${esc(c.id)}" aria-pressed="false"><i style="background:${c.color}"></i>${esc(c.name)}</button>`,
    )
    .join("")
  function markLegend() {
    legend.querySelectorAll<HTMLElement>("[data-cl]").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.cl === clusterFocus))
    })
  }
  legend.addEventListener(
    "click",
    (e) => {
      const b = (e.target as HTMLElement).closest<HTMLElement>("[data-cl]")
      if (!b) return
      const id = b.dataset.cl!
      hits = new Set()
      if (clusterFocus === id) {
        clusterFocus = null
        selectNode(null)
        resetView()
      } else {
        clusterFocus = id
        const members = nodes.filter((n) => n.cluster === id)
        const hub = members.find((n) => n.kind !== "page") ?? null
        selectNode(hub)
        const cx = members.reduce((s, n) => s + n.x, 0) / members.length,
          cy = members.reduce((s, n) => s + n.y, 0) / members.length
        focusWorld(cx, cy, k0 * 1.6)
      }
      markLegend()
    },
    on,
  )

  // ---------- suggested lines ----------
  // Shown or hidden, remembered in this browser. Pages keep their places either way.
  const dashed = root.querySelector<HTMLElement>(".brain-dashed")
  function markDashed() {
    if (!dashed) return
    dashed.hidden = !links.some((l) => l.suggested)
    dashed.textContent = hideSuggested ? "Show suggested lines" : "Hide suggested lines"
  }
  dashed?.addEventListener(
    "click",
    () => {
      hideSuggested = !hideSuggested
      try {
        localStorage.setItem(HIDE_SUGGESTED, hideSuggested ? "1" : "0")
      } catch {
        // not remembered (private browsing)
      }
      markDashed()
      needsDraw = true
    },
    on,
  )
  markDashed()

  // ---------- search ----------
  function renderResults(q: string, limit = 8) {
    const matches = searchNodes(nodes, q)
    hits = new Set(matches)
    clusterFocus = null
    selectNode(null)
    markLegend()
    needsDraw = true
    if (!q.trim()) {
      results.innerHTML = ""
      return
    }
    if (!matches.length) {
      results.innerHTML = `<div class="brain-res"><p class="brain-empty">No page mentions “${esc(q)}”. If the wiki should cover it, that's a gap worth raising with the page owners.</p></div>`
      return
    }
    const shown = matches.slice(0, limit)
    results.innerHTML = `<div class="brain-res">
      <div class="brain-res-head">${matches.length} page${matches.length === 1 ? "" : "s"} mention “${esc(q)}”</div>
      <div class="brain-list">${shown
        .map((n) => {
          const c = clusters.get(n.cluster)!
          return `<div class="brain-item">
            <span class="brain-dot" style="background:${c.color}"></span>
            <div class="brain-item-main">
              <a class="brain-item-t internal" href="${href(n)}">${esc(n.title)}</a>
              <span class="brain-item-d">${snippet(n.text, q)}</span>
            </div>
            <div class="brain-item-meta"><span>${esc(c.name)}</span><button type="button" data-show="${esc(n.id)}">Show in graph</button></div>
          </div>`
        })
        .join("")}</div>
      ${matches.length > limit ? `<button type="button" class="brain-more-btn" data-all>Show all ${matches.length}</button>` : ""}
    </div>`
  }
  let lastQ = ""
  const run = (q: string) => {
    lastQ = q
    renderResults(q)
  }
  let typeT = 0
  input.addEventListener(
    "input",
    () => {
      clearTimeout(typeT)
      typeT = window.setTimeout(() => run(input.value), 180)
    },
    on,
  )
  $("form.brain-ask").addEventListener(
    "submit",
    (e) => {
      e.preventDefault()
      clearTimeout(typeT)
      run(input.value)
    },
    on,
  )
  root.querySelector(".brain-suggest")?.addEventListener(
    "click",
    (e) => {
      const b = (e.target as HTMLElement).closest<HTMLElement>("[data-q]")
      if (!b) return
      input.value = b.dataset.q!
      run(input.value)
    },
    on,
  )
  results.addEventListener(
    "click",
    (e) => {
      const t = e.target as HTMLElement
      const s = t.closest<HTMLElement>("[data-show]")
      if (s) {
        const n = byId.get(s.dataset.show!)
        if (n) {
          selectNode(n, { focus: true })
          card.scrollIntoView({ behavior: "smooth", block: "center" })
        }
        return
      }
      if (t.closest("[data-all]")) renderResults(lastQ, Infinity)
    },
    on,
  )

  window.addCleanup(() => {
    ac.abort()
    ro.disconnect()
    sim.stop()
    cancelAnimationFrame(raf)
    clearTimeout(typeT)
    if (card.classList.contains("pseudo-fs")) document.body.style.overflow = ""
  })
}

document.addEventListener("nav", async () => {
  const root = document.querySelector<HTMLElement>(".brain-home")
  if (root) await setupBrain(root)
})
