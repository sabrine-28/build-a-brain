// The Datasets page: everyone's AiiDA export files (listed in the manifest, written by
// `brain update`) merged into one table. Source box, job status, process and person
// chips, filters, a column chooser (grouped, with how many rows have a value), sortable
// and reorderable columns, CSV and a Python snippet. Columns: the common ones below, the
// ones an export describes in its `columns` list, and any other value found in the rows.

type Row = Record<string, any>

type Dataset = {
  title: string
  user: string
  generated: string
  sample: boolean
  source: { profile: string; machine: string; groups: string[] }
  columns?: Var[]
  processes: Row[]
}

type Loaded = { data: Dataset; url: string }

type Var = {
  key: string
  name: string
  group: string
  unit?: string
  num?: boolean
  dp?: number
  sci?: boolean
  id?: boolean
  def?: boolean
  // where older exports (schema 2) keep the same value
  from?: string[]
}

// Columns every export has (brain's built-in AiiDA export writes these).
const BASE: Var[] = [
  { key: "label", name: "Label", group: "Run", def: true },
  { key: "formula", name: "Formula", group: "Run", def: true, from: ["composition"] },
  { key: "pipeline", name: "Process", group: "Run", def: true },
  { key: "status", name: "Status", group: "Run", def: true },
  { key: "date", name: "Date", group: "Run", def: true },
  { key: "run_by", name: "Run by", group: "Run", def: true },
  { key: "computer", name: "Computer", group: "Run" },
  { key: "group", name: "Group", group: "Run" },
  { key: "folder", name: "Folder", group: "Run" },
  { key: "exit_status", name: "Exit status", group: "Run", num: true },
  { key: "pk", name: "AiiDA PK", group: "Run", num: true, id: true },
  { key: "uuid", name: "AiiDA ID", group: "Run", id: true },
]
// Row keys that are not columns of their own.
const HIDDEN = new Set(["ctime", "mtime", "process_type", "composition", "workflow"])
let VARS: Var[] = BASE
let VAR = new Map(VARS.map((v) => [v.key, v]))
let GROUPS = [...new Set(VARS.map((v) => v.group))]

function setVars(loaded: Loaded[], rows: Row[]) {
  const seen = new Set(BASE.map((v) => v.key))
  const extra: Var[] = []
  for (const { data } of loaded) {
    for (const c of data.columns ?? []) {
      if (!c || !c.key || seen.has(c.key)) continue
      seen.add(c.key)
      extra.push({ ...c, group: c.group || "Results", name: c.name || c.key })
    }
  }
  for (const r of rows) {
    for (const [k, x] of Object.entries(r)) {
      if (seen.has(k) || HIDDEN.has(k) || k.startsWith("_")) continue
      if (x !== null && typeof x === "object") continue
      seen.add(k)
      extra.push({ key: k, name: k.replace(/_/g, " "), group: "Results", num: typeof x === "number" })
    }
  }
  VARS = [...BASE, ...extra]
  VAR = new Map(VARS.map((v) => [v.key, v]))
  GROUPS = [...new Set(VARS.map((v) => v.group))]
}

const STALE_HOURS = 24
const STORE = "kb-datasets-view"
const STARS = "kb-datasets-stars"   // kept in this browser only

// the folder a run's own folder sits in (when an export gives one)
const parentDir = (f: string) => (f || "").replace(/[\\/]+$/, "").replace(/[\\/][^\\/]+$/, "")
const groupsOf = (r: Row) =>
  String(r.group || "")
    .split(",")
    .map((g) => g.trim())
    .filter(Boolean)
const starKey = (r: Row) => r.uuid || `${r.run_by}:${r.pk}`

const esc = (s: string) =>
  String(s).replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!,
  )
const shortWf = (w: string) => (w || "").replace(/WorkChain$/, "")

function value(r: Row, v: Var): any {
  if (v.key === "date") return r.ctime ? String(r.ctime).slice(0, 10) : null
  const x = r[v.key]
  if (x !== undefined && x !== null && x !== "") return x
  for (const k of v.from ?? []) {
    const y = r[k]
    if (y !== undefined && y !== null && y !== "") return y
  }
  return null
}

function shown(r: Row, v: Var): string {
  const x = value(r, v)
  if (x === null) return ""
  if (typeof x === "boolean") return x ? "yes" : "no"
  if (v.key === "ecut" && r.ecut_unit) return `${x} ${r.ecut_unit}`
  if (v.key === "workflow") return shortWf(x)
  if (typeof x === "number") {
    if (v.sci) return x.toExponential(1)
    if (v.dp !== undefined) return x.toFixed(v.dp)
  }
  return String(x)
}

function ago(iso: string): string {
  const min = Math.round((Date.now() - new Date(iso).getTime()) / 60000)
  if (min < 60) return `${Math.max(min, 0)} min ago`
  if (min < 48 * 60) return `${Math.round(min / 60)} h ago`
  return `${Math.round(min / 1440)} days ago`
}

async function getJson<T>(url: string): Promise<T | null> {
  try {
    const res = await fetch(url, { cache: "no-cache" })
    return res.ok ? ((await res.json()) as T) : null
  } catch {
    return null
  }
}

async function load(root: HTMLElement): Promise<Loaded[]> {
  const manifestUrl = root.dataset.src!
  const manifest = await getJson<{ files: string[] }>(manifestUrl)
  const base = manifestUrl.replace(/[^/]*$/, "")
  const files = await Promise.all(
    (manifest?.files ?? []).map(async (f) => {
      const data = await getJson<Dataset>(base + f)
      return data ? { data, url: base + f } : null
    }),
  )
  const found = files.filter((f): f is Loaded => f !== null)
  if (found.length) return found
  const sample = await getJson<Dataset>(root.dataset.sample!)
  return sample ? [{ data: sample, url: root.dataset.sample! }] : []
}

type Filter = { key: string; op: string; val: any }

async function setupDashboard(root: HTMLElement) {
  const loaded = await load(root)
  if (!root.isConnected) return
  const $ = <T extends HTMLElement>(s: string) => root.querySelector(s) as T
  const ac = new AbortController()
  const on = (el: Element, ev: string, fn: (e: any) => void) =>
    el.addEventListener(ev, fn, { signal: ac.signal })
  window.addCleanup(() => ac.abort())

  if (!loaded.length) {
    $(".ds-src-summary").textContent = "No results have been exported yet."
    return
  }

  // ---------- rows ----------
  const rows: Row[] = loaded.flatMap(({ data }) =>
    (data.processes ?? []).map((r) => ({
      ...r,
      run_by: data.user ?? "",
      pipeline: r.pipeline ?? r.process_type ?? "",
      engine: r.engine ?? "",
    })),
  )
  // runs of one material by one person: "1 of 3", newest first
  const runsOf = new Map<string, Row[]>()
  for (const r of rows) {
    const k = `${r.run_by}|${r.folder || r.label || r.composition || r.formula || r.pk}`
    if (!runsOf.has(k)) runsOf.set(k, [])
    runsOf.get(k)!.push(r)
  }
  for (const list of runsOf.values()) {
    list.sort((a, b) => String(b.ctime).localeCompare(String(a.ctime)))
    list.forEach((r, i) => {
      r._run = i + 1
      r._runs = list.length
    })
  }
  setVars(loaded, rows)
  const unfinished = (r: Row) => r.status !== "finished"

  if (loaded.some(({ data }) => data.sample)) {
    const b = $(".ds-banner")
    b.hidden = false
    b.innerHTML =
      "<b>Sample data.</b> These rows are made up to show the layout; they are not calculation results. " +
      "Connect an AiiDA profile with <code>brain connect aiida</code>, then <code>brain update</code> and <code>brain sync</code> to publish real results."
  }

  // ---------- source and job status ----------
  const people = [...new Set(rows.map((r) => r.run_by))].sort()
  const materials = new Set(rows.map((r) => r.composition || r.formula).filter(Boolean)).size
  const withData = VARS.filter((v) => rows.some((r) => value(r, v) !== null))
  $(".ds-src-summary").textContent =
    `${people.length} ${people.length === 1 ? "person" : "people"}, ${materials} materials, ` +
    `${rows.length} runs, ${withData.length} variables`
  const list = $(".ds-src-list")
  list.innerHTML = [...loaded]
    .sort((a, b) => b.data.generated.localeCompare(a.data.generated))
    .map(({ data, url }) => {
      const when = new Date(data.generated)
      const stale = Date.now() - when.getTime() > STALE_HOURS * 3600e3
      const shared = (data.source.groups ?? []).map(esc).join(", ")
      return (
        `<li><b>${esc(data.user ?? "")}</b> · <span class="${stale ? "ds-stale" : ""}" title="${esc(when.toLocaleString())}">updated ${ago(data.generated)}</span>` +
        ` · ${data.processes.length} runs from profile “${esc(data.source.profile)}” on ${esc(data.source.machine ?? "")}` +
        (shared ? `, sharing ${shared}` : "") +
        ` · <a href="${esc(url)}" download>JSON</a>` +
        (data.sample ? "" : ` · <a href="${esc(url.replace(/\.json$/, ""))}">table</a>`) +
        "</li>"
      )
    })
    .join("")
  const anyStale = loaded.some(
    ({ data }) => Date.now() - new Date(data.generated).getTime() > STALE_HOURS * 3600e3,
  )
  if (anyStale) $(".ds-src-toggle").textContent = "Details (an export is over a day old)"
  on($(".ds-src-toggle"), "click", () => (list.hidden = !list.hidden))

  const activeWords = new Map<string, number>()
  for (const r of rows.filter((r) => r.status === "running"))
    activeWords.set(r.process_state || "running", (activeWords.get(r.process_state || "running") ?? 0) + 1)
  const failed = rows.filter((r) => r.status === "failed" || r.status === "killed").length
  $(".ds-statusbox").innerHTML =
    `<div class="ds-sb-title">Job status</div>` +
    ([...activeWords.entries()].map(([w, n]) => `<div><b>${n}</b> ${esc(w)}</div>`).join("") ||
      `<div class="ds-faint">nothing running</div>`) +
    (failed ? `<div><b>${failed}</b> failed</div>` : "")

  // ---------- view state ----------
  const saved = (() => {
    try {
      return JSON.parse(localStorage.getItem(STORE) || "{}")
    } catch {
      return {}
    }
  })()
  let cols: string[] = (saved.cols as string[] | undefined)?.filter((k) => VAR.has(k)) ??
    VARS.filter((v) => v.def).map((v) => v.key)
  let pipeline = "all"
  let person = "all"
  let sortKey = "date",
    sortDir = -1
  let search = ""
  const filters: Filter[] = []
  const latest = $<HTMLInputElement>(".ds-latest")
  const unf = $<HTMLInputElement>(".ds-unfinished")
  const starredOnly = $<HTMLInputElement>(".ds-starred")
  const save = () => localStorage.setItem(STORE, JSON.stringify({ cols }))

  // ---------- stars (this browser) ----------
  const stars = new Set<string>(
    (() => {
      try {
        return JSON.parse(localStorage.getItem(STARS) || "[]") as string[]
      } catch {
        return []
      }
    })(),
  )
  const saveStars = () => localStorage.setItem(STARS, JSON.stringify([...stars]))
  on(starredOnly, "input", render)

  // ---------- source: all, a folder, a group, or a query ----------
  let mode = "all"
  const src = {
    folders: new Set<string>(),
    groups: new Set<string>(),
    engines: new Set<string>(),
    people: new Set<string>(),
    from: "",
    to: "",
  }
  const allFolders = [...new Set(rows.map((r) => parentDir(r.folder)).filter(Boolean))].sort()
  const allGroups = [...new Set(rows.flatMap(groupsOf))].sort()
  const allEngines = [...new Set(rows.map((r) => r.engine).filter(Boolean))].sort()
  function srcPass(r: Row): boolean {
    if (mode === "all") return true
    const inFolder = src.folders.has(parentDir(r.folder))
    const inGroup = groupsOf(r).some((g) => src.groups.has(g))
    if (mode === "folder") return !src.folders.size || inFolder
    if (mode === "group") return !src.groups.size || inGroup
    // query: in any ticked folder or any ticked group (both empty: all), then the rest
    const where = !src.folders.size && !src.groups.size ? true : inFolder || inGroup
    const day = String(r.ctime || "").slice(0, 10)
    return (
      where &&
      (!src.engines.size || src.engines.has(r.engine)) &&
      (!src.people.size || src.people.has(r.run_by)) &&
      (!src.from || day >= src.from) &&
      (!src.to || day <= src.to)
    )
  }
  function srcText(): string {
    const names = (s: Set<string>, what: string) => (s.size ? [...s].join(", ") : `any ${what}`)
    if (mode === "folder") return `Folder: ${names(src.folders, "folder")}`
    if (mode === "group") return `Group: ${names(src.groups, "group")}`
    if (mode === "query") {
      const parts = [names(src.folders, "folder"), names(src.groups, "group")]
      if (src.engines.size) parts.push([...src.engines].join("/"))
      if (src.people.size) parts.push(`run by ${[...src.people].join(", ")}`)
      if (src.from || src.to) parts.push(`${src.from || "…"} to ${src.to || "…"}`)
      return `Query: ${parts.join(" · ")}`
    }
    return ""
  }
  // a multi-select with search
  function msel(name: string, set: Set<string>, values: string[], what: string): string {
    const label = set.size ? [...set].join(", ") : `Any ${what}`
    return (
      `<span class="ds-msel" data-name="${name}"><button type="button" class="ds-msel-btn${set.size ? " set" : ""}">${esc(label)}</button>` +
      `<div class="ds-msel-pop" hidden><input type="search" placeholder="Find a ${what}">` +
      `<div class="ds-msel-list">${
        values
          .map(
            (v) =>
              `<label data-v="${esc(v.toLowerCase())}"><input type="checkbox" value="${esc(v)}"${set.has(v) ? " checked" : ""}> ${esc(v)}</label>`,
          )
          .join("") || `<span class="ds-faint">none shared</span>`
      }</div>` +
      `<div class="ds-msel-foot"><button type="button" class="ds-linkbtn" data-clear>Clear</button><button type="button" class="ds-btn" data-done>Done</button></div></div></span>`
    )
  }
  const sets: Record<string, Set<string>> = {
    folders: src.folders,
    groups: src.groups,
    engines: src.engines,
    people: src.people,
  }
  function boxes(name: string, values: string[]): string {
    return values
      .map(
        (v) =>
          `<label><input type="checkbox" data-set="${name}" value="${esc(v)}"${sets[name].has(v) ? " checked" : ""}> ${esc(v)}</label>`,
      )
      .join("")
  }
  const body = $(".ds-src-body")
  function paintSource() {
    root.querySelectorAll<HTMLElement>(".ds-seg button").forEach((b) => b.classList.toggle("on", b.dataset.m === mode))
    body.hidden = mode === "all"
    if (mode === "folder")
      body.innerHTML = `<span class="ds-lbl">Folder</span>${msel("folders", src.folders, allFolders, "folder")}`
    else if (mode === "group")
      body.innerHTML = `<span class="ds-lbl">Group</span>${msel("groups", src.groups, allGroups, "group")}`
    else if (mode === "query")
      body.innerHTML =
        `<div class="ds-qgrid">` +
        `<span class="ds-qlbl">Folders</span><span>${msel("folders", src.folders, allFolders, "folder")}</span>` +
        `<span class="ds-qlbl">Groups</span><span>${msel("groups", src.groups, allGroups, "group")}</span>` +
        `<span class="ds-qhint">A run is included if it is in any ticked folder or any ticked group. Leave both empty for all.</span>` +
        `<span class="ds-qlbl">Engine</span><span class="ds-qopts">${boxes("engines", allEngines)}</span>` +
        `<span class="ds-qlbl">Run by</span><span class="ds-qopts">${boxes("people", people)}</span>` +
        `<span class="ds-qlbl">Date</span><span class="ds-qopts"><input type="date" data-date="from" value="${src.from}"> to <input type="date" data-date="to" value="${src.to}"></span>` +
        `</div>`
    if (mode !== "all")
      body.insertAdjacentHTML("beforeend", `<button type="button" class="ds-btn ds-src-reset">Reset</button>`)
  }
  on($(".ds-seg"), "click", (e) => {
    const b = (e.target as HTMLElement).closest<HTMLElement>("button[data-m]")
    if (!b) return
    mode = b.dataset.m!
    paintSource()
    render()
  })
  on(body, "click", (e) => {
    const t = e.target as HTMLElement
    const box = t.closest<HTMLElement>(".ds-msel")
    if (t.classList.contains("ds-src-reset")) {
      Object.values(sets).forEach((s) => s.clear())
      src.from = src.to = ""
      paintSource()
      render()
    } else if (box && t.classList.contains("ds-msel-btn")) {
      body.querySelectorAll<HTMLElement>(".ds-msel-pop").forEach((p) => {
        if (p.parentElement !== box) p.hidden = true
      })
      const pop = box.querySelector<HTMLElement>(".ds-msel-pop")!
      pop.hidden = !pop.hidden
    } else if (box && t.hasAttribute("data-clear")) {
      sets[box.dataset.name!].clear()
      paintSource()
      render()
    } else if (box && t.hasAttribute("data-done")) {
      paintSource()
    }
  })
  on(body, "input", (e) => {
    const t = e.target as HTMLInputElement
    const box = t.closest<HTMLElement>(".ds-msel")
    if (box && t.type === "search") {
      const q = t.value.trim().toLowerCase()
      box.querySelectorAll<HTMLElement>(".ds-msel-list label").forEach((l) => (l.hidden = !!q && !l.dataset.v!.includes(q)))
      return
    }
    if (t.type === "checkbox") {
      const set = sets[box ? box.dataset.name! : t.dataset.set!]
      if (t.checked) set.add(t.value)
      else set.delete(t.value)
      if (box) {
        const btn = box.querySelector<HTMLElement>(".ds-msel-btn")!
        btn.textContent = set.size ? [...set].join(", ") : `Any ${box.dataset.name === "folders" ? "folder" : "group"}`
        btn.classList.toggle("set", set.size > 0)
      }
      render()
    } else if (t.dataset.date) {
      src[t.dataset.date as "from" | "to"] = t.value
      render()
    }
  })

  // ---------- chips ----------
  function chips(sel: string, label: string, values: string[], get: () => string, set: (v: string) => void) {
    const bar = $(sel)
    if (values.length < 2) {
      bar.hidden = true
      return
    }
    bar.innerHTML =
      `<span class="ds-muted">${label}</span>` +
      ["all", ...values]
        .map((v) => `<button type="button" class="ds-chip" data-v="${esc(v)}">${v === "all" ? "All" : esc(v)}</button>`)
        .join("")
    const paint = () =>
      bar.querySelectorAll<HTMLElement>(".ds-chip").forEach((b) => b.classList.toggle("on", b.dataset.v === get()))
    on(bar, "click", (e) => {
      const b = (e.target as HTMLElement).closest<HTMLElement>(".ds-chip")
      if (!b) return
      set(b.dataset.v!)
      paint()
      render()
    })
    paint()
  }
  const kinds = [...new Set(rows.map((r) => r.pipeline))].sort()
  chips(".ds-pipelines", "Process", kinds, () => pipeline, (v) => (pipeline = v))
  chips(".ds-people", "Run by", people, () => person, (v) => (person = v))
  on(latest, "input", render)
  on(unf, "input", render)
  on($(".ds-search"), "input", (e) => {
    search = (e.target as HTMLInputElement).value.trim().toLowerCase()
    render()
  })

  // ---------- filters ----------
  const OPS_NUM = ["<", "≤", "=", "≥", ">", "≠"]
  function passes(r: Row, f: Filter): boolean {
    const v = VAR.get(f.key)!
    const x = value(r, v)
    if (f.op === "is any of") return (f.val as string[]).includes(shown(r, v))
    if (f.op === "has a value") return x !== null
    if (f.op === "is empty") return x === null
    if (x === null) return false
    if (v.num) {
      const n = Number(x),
        t = Number(f.val)
      return { "<": n < t, "≤": n <= t, "=": n === t, "≥": n >= t, ">": n > t, "≠": n !== t }[f.op] ?? true
    }
    const s = shown(r, v).toLowerCase(),
      t = String(f.val).toLowerCase()
    return f.op === "contains" ? s.includes(t) : f.op === "is" ? s === t : s !== t
  }
  function filterText(f: Filter) {
    const v = VAR.get(f.key)!
    if (f.op === "is any of") return `${v.name}: ${(f.val as string[]).join(", ")}`
    if (f.op === "has a value" || f.op === "is empty") return `${v.name} ${f.op}`
    return `${v.name} ${f.op} ${f.val}${v.unit && v.num ? " " + v.unit : ""}`
  }
  function paintFilters() {
    $(".ds-fchips").innerHTML = filters
      .map((f, i) => `<span class="ds-fchip" data-i="${i}">${esc(filterText(f))}<button type="button" aria-label="Remove">×</button></span>`)
      .join("")
    $(".ds-clearfilters").hidden = !filters.length
  }
  on($(".ds-fchips"), "click", (e) => {
    const chip = (e.target as HTMLElement).closest<HTMLElement>(".ds-fchip")
    if (!chip) return
    filters.splice(Number(chip.dataset.i), 1)
    paintFilters()
    render()
  })
  on($(".ds-clearfilters"), "click", () => {
    filters.length = 0
    paintFilters()
    render()
  })
  const editor = $(".ds-feditor")
  function openEditor() {
    const opts = withData.map((v) => `<option value="${v.key}">${esc(v.name)}${v.unit ? ` (${esc(v.unit)})` : ""}</option>`)
    editor.innerHTML =
      `<select class="ds-fvar">${opts.join("")}</select><select class="ds-fop"></select><span class="ds-fval"></span>` +
      `<button type="button" class="ds-btn ds-primary ds-fapply">Apply</button><button type="button" class="ds-linkbtn ds-fcancel">Cancel</button>`
    editor.hidden = false
    const varSel = editor.querySelector<HTMLSelectElement>(".ds-fvar")!
    const opSel = editor.querySelector<HTMLSelectElement>(".ds-fop")!
    const valBox = editor.querySelector<HTMLElement>(".ds-fval")!
    const distinct = (v: Var) => [...new Set(rows.map((r) => shown(r, v)).filter(Boolean))].sort()
    const paintOps = () => {
      const v = VAR.get(varSel.value)!
      const few = !v.num && distinct(v).length <= 12
      const ops = v.num ? OPS_NUM : few ? ["is any of"] : ["contains", "is", "is not"]
      opSel.innerHTML = [...ops, "has a value", "is empty"].map((o) => `<option>${o}</option>`).join("")
      paintVal()
    }
    const paintVal = () => {
      const v = VAR.get(varSel.value)!
      const op = opSel.value
      if (op === "has a value" || op === "is empty") valBox.innerHTML = ""
      else if (op === "is any of")
        valBox.innerHTML = `<span class="ds-vals">${distinct(v)
          .map((d) => `<label><input type="checkbox" value="${esc(d)}"> ${esc(d)}</label>`)
          .join("")}</span>`
      else valBox.innerHTML = `<input type="${v.num ? "number" : "text"}" step="any" class="ds-fin">`
    }
    on(varSel, "input", paintOps)
    on(opSel, "input", paintVal)
    on(editor.querySelector(".ds-fcancel")!, "click", () => (editor.hidden = true))
    on(editor.querySelector(".ds-fapply")!, "click", () => {
      const op = opSel.value
      let val: any = null
      if (op === "is any of")
        val = [...valBox.querySelectorAll<HTMLInputElement>("input:checked")].map((i) => i.value)
      else if (op !== "has a value" && op !== "is empty") val = valBox.querySelector<HTMLInputElement>("input")?.value ?? ""
      if ((Array.isArray(val) && !val.length) || val === "") return
      filters.push({ key: varSel.value, op, val })
      editor.hidden = true
      paintFilters()
      render()
    })
    paintOps()
  }
  on($(".ds-addfilter"), "click", openEditor)

  // ---------- column chooser ----------
  const panel = $(".ds-panel")
  on($(".ds-cols-toggle"), "click", () => {
    panel.hidden = !panel.hidden
    if (!panel.hidden) paintPanel()
  })
  function paintPanel() {
    const n = rows.length
    panel.innerHTML =
      `<h2>Columns</h2><p class="ds-sub">All ${VARS.length} variables from these exports can be shown, sorted and filtered. ` +
      `<span class="ds-tag">default</span> shown at first · n/m = runs with a value.</p>` +
      `<input type="search" class="ds-varsearch" placeholder="Find a variable, e.g. gap">` +
      GROUPS.map(
        (g) =>
          `<div class="ds-group" data-g="${esc(g)}"><h3>${esc(g)} <a data-all="${esc(g)}">all</a></h3>` +
          VARS.filter((v) => v.group === g)
            .map((v) => {
              const have = rows.filter((r) => value(r, v) !== null).length
              return (
                `<label class="ds-var${have ? "" : " none"}" data-name="${esc((v.name + " " + v.group).toLowerCase())}">` +
                `<input type="checkbox" value="${v.key}"${cols.includes(v.key) ? " checked" : ""}> ${esc(v.name)}` +
                (v.unit ? ` <span class="ds-faint">(${esc(v.unit)})</span>` : "") +
                `<span class="ds-type">${v.num ? "123" : "abc"}</span>` +
                (v.def ? `<span class="ds-tag">default</span>` : "") +
                `<span class="ds-count">${have}/${n}</span></label>`
              )
            })
            .join("") +
          `</div>`,
      ).join("") +
      `<div class="ds-row-actions"><button type="button" class="ds-btn ds-cols-default">Defaults</button>` +
      `<button type="button" class="ds-btn ds-cols-data">All with data</button></div>`
  }
  on(panel, "input", (e) => {
    const t = e.target as HTMLInputElement
    if (t.classList.contains("ds-varsearch")) {
      const q = t.value.trim().toLowerCase()
      panel.querySelectorAll<HTMLElement>(".ds-var").forEach((l) => (l.hidden = !!q && !l.dataset.name!.includes(q)))
      return
    }
    if (t.type !== "checkbox") return
    cols = t.checked ? [...cols, t.value] : cols.filter((k) => k !== t.value)
    save()
    render()
  })
  on(panel, "click", (e) => {
    const t = e.target as HTMLElement
    const g = t.dataset.all
    if (g) {
      const keys = VARS.filter((v) => v.group === g).map((v) => v.key)
      const allOn = keys.every((k) => cols.includes(k))
      cols = allOn ? cols.filter((k) => !keys.includes(k)) : [...cols, ...keys.filter((k) => !cols.includes(k))]
    } else if (t.classList.contains("ds-cols-default")) cols = VARS.filter((v) => v.def).map((v) => v.key)
    else if (t.classList.contains("ds-cols-data")) cols = withData.map((v) => v.key)
    else return
    save()
    paintPanel()
    render()
  })

  // ---------- table ----------
  const thead = $(".ds-table thead")
  on(thead, "click", (e) => {
    const th = (e.target as HTMLElement).closest<HTMLElement>("th[data-k]")
    if (!th) return
    const k = th.dataset.k!
    sortDir = k === sortKey ? -sortDir : VAR.get(k)?.num ? -1 : 1
    sortKey = k
    render()
  })
  let dragKey = ""
  on(thead, "dragstart", (e) => (dragKey = (e.target as HTMLElement).dataset.k ?? ""))
  on(thead, "dragover", (e) => {
    const th = (e.target as HTMLElement).closest<HTMLElement>("th[data-k]")
    if (!th || !dragKey) return
    e.preventDefault()
    thead.querySelectorAll(".dragover").forEach((x) => x.classList.remove("dragover"))
    th.classList.add("dragover")
  })
  on(thead, "drop", (e) => {
    const th = (e.target as HTMLElement).closest<HTMLElement>("th[data-k]")
    if (!th || !dragKey || th.dataset.k === dragKey) return
    e.preventDefault()
    const without = cols.filter((k) => k !== dragKey)
    without.splice(without.indexOf(th.dataset.k!), 0, dragKey)
    cols = without
    dragKey = ""
    save()
    render()
  })

  function visible(): Row[] {
    return rows.filter(
      (r) =>
        srcPass(r) &&
        (!starredOnly.checked || stars.has(starKey(r))) &&
        (pipeline === "all" || r.pipeline === pipeline) &&
        (person === "all" || r.run_by === person) &&
        (!latest.checked || r._run === 1) &&
        (unf.checked || !unfinished(r)) &&
        (!search ||
          VARS.some((v) => shown(r, v).toLowerCase().includes(search))) &&
        filters.every((f) => passes(r, f)),
    )
  }

  function statusCell(r: Row): string {
    if (r.status === "finished") return `<span class="ds-tag ds-ok">finished</span>`
    if (r.status === "running")
      return `<span class="ds-tag ds-unf">${esc(r.process_state && r.process_state !== "running" ? r.process_state : "running")}</span>`
    const msg = r.exit_status != null ? `${r.exit_status}${r.exit_message ? ": " + r.exit_message : ""}` : ""
    return `<span class="ds-tag ds-bad" title="${esc(msg)}">${esc(r.status)}${r.exit_status != null ? " " + r.exit_status : ""}</span>`
  }

  function render() {
    const view = visible()
    const sv = VAR.get(sortKey)
    if (sv) {
      view.sort((a, b) => {
        const x = value(a, sv),
          y = value(b, sv)
        if (x === null && y === null) return 0
        if (x === null) return 1
        if (y === null) return -1
        return (sv.num ? Number(x) - Number(y) : String(x).localeCompare(String(y))) * sortDir
      })
    }
    const shownCols = cols.map((k) => VAR.get(k)!).filter(Boolean)
    thead.innerHTML =
      `<tr><th class="ds-lead" title="Stars are kept in this browser">★</th><th class="ds-lead">Runs</th>` +
      shownCols
        .map(
          (v) =>
            `<th data-k="${v.key}" draggable="true" class="${v.num ? "num" : ""}">${esc(v.name)}` +
            (v.unit ? ` <span class="ds-unit">(${esc(v.unit)})</span>` : "") +
            (v.key === sortKey ? (sortDir > 0 ? " ↑" : " ↓") : "") +
            `</th>`,
        )
        .join("") +
      `</tr>`
    $(".ds-table tbody").innerHTML =
      view
        .map((r) => {
          const cls = [r._runs > 1 ? "multi" : "", unfinished(r) && r.status === "running" ? "unfinished" : ""]
            .filter(Boolean)
            .join(" ")
          return (
            `<tr class="${cls}"><td class="ds-lead"><button type="button" class="ds-star${stars.has(starKey(r)) ? " on" : ""}" data-star="${esc(starKey(r))}" aria-label="Star">${stars.has(starKey(r)) ? "★" : "☆"}</button></td>` +
            `<td class="ds-lead">${r._runs > 1 ? `${r._run} of ${r._runs}` : ""}</td>` +
            shownCols
              .map((v) => {
                if (v.key === "status") return `<td>${statusCell(r)}</td>`
                const s = shown(r, v)
                const clip = v.key === "folder"
                const c = [v.num ? "num" : "", v.id ? "id" : "", clip ? "clip" : "", s ? "" : "empty"]
                  .filter(Boolean)
                  .join(" ")
                // the folder path can be long; clip it and show the full path on hover
                const title = clip && s ? ` title="${esc(s)}"` : ""
                return `<td class="${c}"${title}>${s ? esc(s) : "–"}</td>`
              })
              .join("") +
            `</tr>`
          )
        })
        .join("") ||
      `<tr><td class="ds-empty-row" colspan="${shownCols.length + 2}">No runs match.</td></tr>`
    $(".ds-foot").textContent =
      `${people.length} ${people.length === 1 ? "person" : "people"} · ${rows.length} runs · showing ${view.length}` +
      (mode !== "all" ? ` (${srcText()})` : "") +
      ` · ${stars.size} starred in this browser · ${shownCols.length} of ${VARS.length} columns · ` +
      `Click a header to sort, drag it to reorder.`
    lastView = view
    lastCols = shownCols
    if (!$(".ds-pypanel").hidden) paintPython()
  }
  let lastView: Row[] = []
  let lastCols: Var[] = []
  on($(".ds-table tbody"), "click", (e) => {
    const b = (e.target as HTMLElement).closest<HTMLElement>("[data-star]")
    if (!b) return
    const k = b.dataset.star!
    if (stars.has(k)) stars.delete(k)
    else stars.add(k)
    saveStars()
    render()
  })

  // ---------- CSV and Python ----------
  on($(".ds-csv"), "click", () => {
    const cell = (s: string) => (/[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s)
    const head = lastCols.map((v) => cell(v.name + (v.unit ? ` (${v.unit})` : "")))
    const body = lastView.map((r) =>
      lastCols.map((v) => {
        const x = value(r, v)
        return cell(x === null ? "" : typeof x === "number" ? String(x) : shown(r, v))
      }),
    )
    const blob = new Blob([[head, ...body].map((l) => l.join(",")).join("\n") + "\n"], { type: "text/csv" })
    const a = document.createElement("a")
    a.href = URL.createObjectURL(blob)
    a.download = `datasets-${new Date().toISOString().slice(0, 10)}.csv`
    a.click()
    URL.revokeObjectURL(a.href)
  })
  function paintPython() {
    const keyOf = (v: Var) => (v.key === "date" ? "ctime" : v.key)
    const conds: string[] = []
    if (pipeline !== "all") conds.push(`(df.get("pipeline", df.get("process_type")) == ${JSON.stringify(pipeline)})`)
    if (person !== "all") conds.push(`(df.run_by == ${JSON.stringify(person)})`)
    if (!unf.checked) conds.push(`(df.status == "finished")`)
    for (const f of filters) {
      const v = VAR.get(f.key)!
      const c = `df[${JSON.stringify(keyOf(v))}]`
      if (f.op === "is any of") conds.push(`${c}.astype(str).isin(${JSON.stringify(f.val)})`)
      else if (f.op === "has a value") conds.push(`${c}.notna()`)
      else if (f.op === "is empty") conds.push(`${c}.isna()`)
      else if (v.num) conds.push(`(${c} ${({ "≤": "<=", "≥": ">=", "=": "==", "≠": "!=" } as any)[f.op] ?? f.op} ${Number(f.val)})`)
      else if (f.op === "contains") conds.push(`${c}.astype(str).str.contains(${JSON.stringify(f.val)}, case=False)`)
      else conds.push(`(${c}.astype(str) ${f.op === "is" ? "==" : "!="} ${JSON.stringify(f.val)})`)
    }
    // the source picker and the stars
    const pre: string[] = []
    const inF = `parent.isin(${JSON.stringify([...src.folders])})`
    const inG = `df["group"].fillna("").str.split(", ").apply(lambda gs: bool(set(gs) & ${JSON.stringify([...src.groups]).replace(/^\[/, "{").replace(/\]$/, "}")}))`
    if (mode !== "all" && src.folders.size)
      pre.push(`parent = df["folder"].fillna("").str.rstrip("/\\\\").str.replace(r"[\\\\/][^\\\\/]*$", "", regex=True)`)
    if (mode === "folder" && src.folders.size) conds.push(`${inF}`)
    if (mode === "group" && src.groups.size) conds.push(`${inG}`)
    if (mode === "query") {
      if (src.folders.size && src.groups.size) conds.push(`(${inF} | ${inG})`)
      else if (src.folders.size) conds.push(inF)
      else if (src.groups.size) conds.push(inG)
      if (src.engines.size) conds.push(`df["engine"].isin(${JSON.stringify([...src.engines])})`)
      if (src.people.size) conds.push(`df["run_by"].isin(${JSON.stringify([...src.people])})`)
      if (src.from) conds.push(`(df["ctime"].str[:10] >= ${JSON.stringify(src.from)})`)
      if (src.to) conds.push(`(df["ctime"].str[:10] <= ${JSON.stringify(src.to)})`)
    }
    if (starredOnly.checked)
      conds.push(`df["uuid"].isin(${JSON.stringify([...stars])})  # starred in the browser`)
    const sv = VAR.get(sortKey)
    const colList = lastCols.map((v) => JSON.stringify(keyOf(v))).join(", ")
    $(".ds-pycode").textContent =
      `import glob, json\nimport pandas as pd\n\n` +
      `# Run from the brain's folder; or download the JSON files from the Datasets page.\n` +
      `rows = []\n` +
      `for path in glob.glob("vault/datasets/aiida/*.json"):\n` +
      `    with open(path, encoding="utf-8") as f:\n` +
      `        data = json.load(f)\n` +
      `    rows += [{**r, "run_by": data["user"]} for r in data["processes"]]\n` +
      `df = pd.DataFrame(rows)\n` +
      (latest.checked ? `df = df.sort_values("ctime", ascending=False).drop_duplicates(["run_by", "folder"])\n` : "") +
      pre.map((l) => l + "\n").join("") +
      (conds.length ? `df = df[${conds.map((c) => c.replace(/\s+#.*$/, "")).join(" & ")}]\n` : "") +
      `df = df.reindex(columns=[${colList}])\n` +
      (sv ? `df = df.sort_values(${JSON.stringify(keyOf(sv))}, ascending=${sortDir > 0 ? "True" : "False"})\n` : "") +
      `df`
  }
  on($(".ds-py"), "click", () => {
    const p = $(".ds-pypanel")
    p.hidden = !p.hidden
    if (!p.hidden) paintPython()
  })
  on($(".ds-py-close"), "click", () => ($(".ds-pypanel").hidden = true))
  on($(".ds-py-copy"), "click", () => navigator.clipboard?.writeText($(".ds-pycode").textContent ?? ""))

  paintFilters()
  render()
}

document.addEventListener("nav", async () => {
  const root = document.querySelector<HTMLElement>(".ds")
  if (root) await setupDashboard(root)
})
