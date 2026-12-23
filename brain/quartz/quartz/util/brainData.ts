import fs from "fs"
import path from "path"

// What `brain site` writes for a flat brain (kb-explorer.json, `flat`): per page address,
// its nodes and connections. Read by the content index (which hands
// it to the browser: explorer and home graph) and by the breadcrumbs.

export type BrainPage = {
  node: string // the node this page is ("" for a page that is not a node)
  head: boolean // a head node
  nodes: string[] // nodes it belongs to (confirmed), the deepest in each branch
  above?: string[] // pages of the nodes further up: no line to them, the nearer node has it
  suggested: string[] // nodes `brain update` suggested, not confirmed
  partOf: string[] // for a node: the nodes it sits under
  cluster: string // its head node, for colour and position ("" when in none)
  links: string[] // pages it links to (written in it)
  related: string[] // suggested connections (shared words)
  relations: Array<{ target: string; type: string; reason: string }> // reviewed connections
  private: boolean // a private note (this computer only)
  sidebar?: "nodes" | "directories" // `sidebar` in brain.yml (the same for every page)
}

export type BrainData = {
  sidebar?: "nodes" | "directories"
  pages: Record<string, BrainPage>
  nodes: Record<string, string> // node name -> its page's address
  heads: string[]
}

export const BRAIN_DATA = "kb-explorer.json"

let cached: BrainData | null | undefined
// `brain site --serve` wrote the file again
export function forgetBrainData() {
  cached = undefined
}
export function brainData(): BrainData | null {
  if (cached !== undefined) return cached
  try {
    const raw = JSON.parse(fs.readFileSync(path.join(process.cwd(), BRAIN_DATA), "utf-8"))
    cached = raw.flat ?? null
  } catch {
    cached = null
  }
  return cached ?? null
}

// The chain of node addresses above a page, head node first, by each page's first node.
export function nodeChain(data: BrainData, slug: string): string[] {
  const chain: string[] = []
  const seen = new Set<string>()
  let page = data.pages[slug]
  let name = page?.node ? page.partOf[0] : (page?.nodes[0] ?? page?.suggested[0])
  while (name && !seen.has(name)) {
    seen.add(name)
    const at = data.nodes[name]
    if (!at) break
    chain.unshift(at)
    page = data.pages[at]
    name = page?.partOf[0]
  }
  return chain
}
