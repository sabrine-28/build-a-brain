// Turn an Obsidian community theme into CSS for Quartz, with @quartz-themes/core.
//
//   node theme_convert.mjs <core folder> <theme> <output .css> <cache folder>
//
// <core folder> is where `npm install @quartz-themes/core` was run. <theme> is anything
// the plugin's `theme` option takes: a community theme name ("Pink Muted Rose"),
// "owner/repo", a URL, or a path to a theme.css. Writes the converted stylesheet to
// <output .css> and prints one line of JSON ({name, version, modes}) on stdout.
// Failures are written to stderr with a non-zero exit code.
import path from "node:path"
import fs from "node:fs"
import { pathToFileURL } from "node:url"

const [coreDir, spec, out, cacheDir] = process.argv.slice(2)
if (!coreDir || !spec || !out) {
  console.error("usage: theme_convert.mjs <core folder> <theme> <output .css> [cache folder]")
  process.exit(2)
}

try {
  const entry = path.join(coreDir, "node_modules", "@quartz-themes", "core", "dist", "index.js")
  const core = await import(pathToFileURL(entry).href)
  const sourceOpts = cacheDir ? { cacheDir } : {}
  const theme = await core.resolveTheme(spec, sourceOpts)
  const result = core.convertTheme({
    themeCss: theme.css,
    styleSettings: theme.styleSettings ?? {},
    snippets: [],
    themeFonts: true,
  })
  // `main` is the converted theme with Obsidian's reading-view styles; `raw` holds the few
  // rules Quartz's minifier would reject, in their own @layer block.
  fs.writeFileSync(out, `${result.main}\n${result.raw ?? ""}\n`, "utf-8")
  console.log(
    JSON.stringify({ name: theme.name, version: theme.version ?? null, modes: theme.modes ?? null }),
  )
} catch (err) {
  console.error(err && err.message ? err.message : String(err))
  process.exit(1)
}
