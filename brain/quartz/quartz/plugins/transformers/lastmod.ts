import fs from "fs"
import { execFile } from "child_process"
import { QuartzTransformerPlugin } from "../types"
import { promisify, styleText } from "util"

export interface Options {
  priority: ("frontmatter" | "git" | "filesystem")[]
}

const defaultOptions: Options = {
  priority: ["frontmatter", "git", "filesystem"],
}

// YYYY-MM-DD
const iso8601DateOnlyRegex = /^\d{4}-\d{2}-\d{2}$/

function coerceDate(fp: string, d: any): Date {
  // check ISO8601 date-only format
  // we treat this one as local midnight as the normal
  // js date ctor treats YYYY-MM-DD as UTC midnight
  if (typeof d === "string" && iso8601DateOnlyRegex.test(d)) {
    d = `${d}T00:00:00`
  }

  const dt = new Date(d)
  const invalidDate = isNaN(dt.getTime()) || dt.getTime() === 0
  if (invalidDate && d !== undefined) {
    console.log(
      styleText(
        "yellow",
        `\nWarning: found invalid date "${d}" in \`${fp}\`. Supported formats: https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/Date#date_time_string_format`,
      ),
    )
  }

  return invalidDate ? new Date() : dt
}

const run = promisify(execFile)

// When each file was last committed, by its path in the vault. The history is read once for
// all pages, and again after a commit: asking git page by page walks it every time, which
// takes minutes in a brain with a long history.
type Dates = { head: string; dates: Promise<Map<string, number>> }
const known = new Map<string, Dates>()

async function gitDates(dir: string): Promise<Map<string, number>> {
  let head = ""
  try {
    head = (await run("git", ["rev-parse", "HEAD"], { cwd: dir })).stdout.trim()
  } catch {
    // no git, not a repository, or nothing committed yet: the files' own dates are used
    return new Map()
  }
  const had = known.get(dir)
  if (had?.head === head) return had.dates
  const dates = readHistory(dir)
  known.set(dir, { head, dates })
  return dates
}

async function readHistory(dir: string): Promise<Map<string, number>> {
  const dates = new Map<string, number>()
  try {
    const args = ["log", "--format=%x01%ct", "--name-only", "-z", "--no-renames", "--relative"]
    const { stdout } = await run("git", [...args, "--", "."], { cwd: dir, maxBuffer: 2 ** 30 })
    let when = 0
    for (const part of stdout.split("\0")) {
      const text = part.replace(/^\n+/, "")
      if (text.startsWith("\x01")) when = Number(text.slice(1)) * 1000
      else if (text && !dates.has(text)) dates.set(text, when) // newest first
    }
  } catch (err) {
    console.log(styleText("yellow", `\nWarning: could not read the dates in git: ${err}`))
  }
  return dates
}

type MaybeDate = undefined | string | number
export const CreatedModifiedDate: QuartzTransformerPlugin<Partial<Options>> = (userOpts) => {
  const opts = { ...defaultOptions, ...userOpts }
  return {
    name: "CreatedModifiedDate",
    markdownPlugins(ctx) {
      return [
        () => {
          let dates: Promise<Map<string, number>> | undefined // once per build, not per page
          return async (_tree, file) => {
            let created: MaybeDate = undefined
            let modified: MaybeDate = undefined
            let published: MaybeDate = undefined

            const fp = file.data.relativePath!
            const fullFp = file.data.filePath!
            for (const source of opts.priority) {
              if (source === "filesystem") {
                const st = await fs.promises.stat(fullFp)
                created ||= st.birthtimeMs
                modified ||= st.mtimeMs
              } else if (source === "frontmatter" && file.data.frontmatter) {
                created ||= file.data.frontmatter.created as MaybeDate
                modified ||= file.data.frontmatter.modified as MaybeDate
                published ||= file.data.frontmatter.published as MaybeDate
              } else if (source === "git") {
                // a page git does not have yet gets its file's date
                dates ??= gitDates(ctx.argv.directory)
                modified ||= (await dates).get(fp)
              }
            }

            file.data.dates = {
              created: coerceDate(fp, created),
              modified: coerceDate(fp, modified),
              published: coerceDate(fp, published),
            }
          }
        },
      ]
    },
  }
}

declare module "vfile" {
  interface DataMap {
    dates: {
      created: Date
      modified: Date
      published: Date
    }
  }
}
