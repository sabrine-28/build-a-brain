import { concatenateResources } from "../util/resources"
import { FullSlug, resolveRelative } from "../util/path"
import { QuartzComponent, QuartzComponentConstructor, QuartzComponentProps } from "./types"
import style from "./styles/topnav.scss"

// Site-wide bar fixed to the top of the window: brand, section tabs, and any extra
// components (search, dark mode) on the right. Tabs are set in quartz.layout.ts.

export interface TopNavTab {
  label: string
  /** Page the tab opens, e.g. "index" or "my-wiki/index". */
  slug: string
  /** Slugs (or slug prefixes ending in "/") that mark this tab as the current one. */
  match: string[]
}

interface TopNavOptions {
  tabs: TopNavTab[]
  right: QuartzComponent[]
}

export default ((opts: TopNavOptions) => {
  const TopNav: QuartzComponent = (props: QuartzComponentProps) => {
    const slug = props.fileData.slug!
    const isOn = (t: TopNavTab) =>
      t.match.some((m) => (m.endsWith("/") ? slug.startsWith(m) : slug === m))
    const current = opts.tabs.find(isOn)
    return (
      <nav class="topnav" aria-label="Site">
        <div class="topnav-inner">
          <a class="topnav-brand internal" href={resolveRelative(slug, "index" as FullSlug)}>
            <svg viewBox="0 0 32 32" aria-hidden="true">
              <circle cx="16" cy="16" r="15" fill="#e7f6ec" />
              <g stroke="#27a356" stroke-width="1.2" opacity=".7">
                <line x1="10" y1="11" x2="21" y2="9" />
                <line x1="10" y1="11" x2="12" y2="21" />
                <line x1="21" y1="9" x2="22" y2="20" />
                <line x1="12" y1="21" x2="22" y2="20" />
                <line x1="10" y1="11" x2="22" y2="20" />
              </g>
              <circle cx="10" cy="11" r="2.6" fill="#137a3e" />
              <circle cx="21" cy="9" r="2" fill="#27a356" />
              <circle cx="12" cy="21" r="2.2" fill="#27a356" />
              <circle cx="22" cy="20" r="2.8" fill="#1a8f49" />
            </svg>
            <span>{props.cfg.pageTitle}</span>
          </a>
          <div class="topnav-tabs">
            {opts.tabs.map((t) => (
              <a
                class={"topnav-tab internal" + (t === current ? " on" : "")}
                href={resolveRelative(slug, t.slug as FullSlug)}
                aria-current={t === current ? "page" : undefined}
              >
                {t.label}
              </a>
            ))}
          </div>
          <div class="topnav-right">
            {opts.right.map((C) => (
              <C {...props} />
            ))}
          </div>
        </div>
      </nav>
    )
  }

  TopNav.css = concatenateResources(style, ...opts.right.map((c) => c.css))
  TopNav.afterDOMLoaded = concatenateResources(...opts.right.map((c) => c.afterDOMLoaded))
  TopNav.beforeDOMLoaded = concatenateResources(...opts.right.map((c) => c.beforeDOMLoaded))
  return TopNav
}) satisfies QuartzComponentConstructor<TopNavOptions>
