import { Fragment, useState, type ReactNode } from 'react'

/** Copies a link to this panel, including the current view (query string). */
function CopyLink({ id }: { id: string }) {
  const [state, setState] = useState<'idle' | 'copied' | 'shown'>('idle')
  const copy = async () => {
    const path = `${window.location.pathname}${window.location.search}#${id}`
    // Put the link in the address bar either way, so it can be seen and copied by hand.
    window.history.replaceState(null, '', path)
    const url = `${window.location.origin}${path}`
    // The async clipboard API can hang waiting on a permission, so give it a moment,
    // then fall back to the older copy command, which works on any user click.
    let ok = false
    try {
      ok = await Promise.race([
        navigator.clipboard.writeText(url).then(() => true),
        new Promise<boolean>((r) => window.setTimeout(() => r(false), 700)),
      ])
    } catch {
      ok = false
    }
    if (!ok) {
      const ta = document.createElement('textarea')
      ta.value = url
      ta.setAttribute('readonly', '')
      ta.style.cssText = 'position:fixed;opacity:0;top:0;left:0'
      document.body.appendChild(ta)
      ta.select()
      try { ok = document.execCommand('copy') } catch { ok = false }
      ta.remove()
    }
    setState(ok ? 'copied' : 'shown')
    window.setTimeout(() => setState('idle'), 2500)
  }
  return (
    <button type="button" className={`copy-link ${state}`} onClick={copy}
      title="Copy a link to this chart, with your current selections">
      <svg width="13" height="13" viewBox="0 0 24 24" aria-hidden fill="none" stroke="currentColor" strokeWidth="2.2"
        strokeLinecap="round" strokeLinejoin="round">
        <path d="M10 13a5 5 0 0 0 7.07 0l3-3a5 5 0 0 0-7.07-7.07l-1.5 1.5" />
        <path d="M14 11a5 5 0 0 0-7.07 0l-3 3a5 5 0 0 0 7.07 7.07l1.5-1.5" />
      </svg>
      <span aria-live="polite">
        {state === 'copied' ? 'Link copied' : state === 'shown' ? 'Link in address bar' : 'Copy link'}
      </span>
    </button>
  )
}

/** A dashboard panel. ``desc`` is one short line; longer explanations go in ``info``,
 * behind an "About this chart" disclosure, so the page stays scannable. */
export function Panel(props: {
  title: string
  desc?: ReactNode
  info?: ReactNode
  children: ReactNode
  id?: string
  className?: string
  action?: ReactNode
}) {
  return (
    <section
      className={`panel ${props.className ?? ''}`}
      id={props.id}
      aria-labelledby={props.id ? `${props.id}-h` : undefined}
    >
      <div className="panel-head">
        <div>
          <h2 id={props.id ? `${props.id}-h` : undefined}>{props.title}</h2>
          {props.desc && <p className="desc">{props.desc}</p>}
        </div>
        <div className="panel-actions">
          {props.action}
          {props.id && <CopyLink id={props.id} />}
        </div>
      </div>
      {props.children}
      {props.info && (
        <details className="about">
          <summary>About this chart</summary>
          <div className="about-body">{props.info}</div>
        </details>
      )}
    </section>
  )
}

export function Toggle<T extends string | number>(props: {
  label: string
  options: readonly T[]
  value: T
  onChange: (v: T) => void
  format?: (v: T) => string
}) {
  return (
    <div className="toggle" role="group" aria-label={props.label}>
      {props.options.map((o) => (
        <button key={String(o)} type="button" aria-pressed={o === props.value} onClick={() => props.onChange(o)}>
          {props.format ? props.format(o) : String(o)}
        </button>
      ))}
    </div>
  )
}

export function Kpi(props: { label: string; value: ReactNode; sub?: ReactNode; muted?: boolean }) {
  return (
    <div className="kpi">
      <div className="k">{props.label}</div>
      <div className={props.muted ? 'v muted' : 'v'}>{props.value}</div>
      {props.sub && <div className="s">{props.sub}</div>}
    </div>
  )
}

const NUM = /([+−-]?\$?\d[\d,]*(?:\.\d+)?\s?(?:GW|MW|°F|%|\/MWh))/g

/** Text with its key numbers (values with units) in bold. */
export function Rich({ text }: { text: string }) {
  const parts = text.split(NUM)
  return (
    <>
      {parts.map((p, i) => (i % 2 ? <b key={i}>{p}</b> : <Fragment key={i}>{p}</Fragment>))}
    </>
  )
}

/** A list that shows the first ``n`` items and a button for the rest. */
export function ShowMore<T>(props: { items: T[]; n: number; render: (item: T) => ReactNode; className?: string }) {
  const [open, setOpen] = useState(false)
  const shown = open ? props.items : props.items.slice(0, props.n)
  const rest = props.items.length - props.n
  return (
    <>
      <ul className={props.className}>{shown.map(props.render)}</ul>
      {rest > 0 && (
        <button type="button" className="linkish" onClick={() => setOpen(!open)} aria-expanded={open}>
          {open ? 'Show fewer' : `Show ${rest} more`}
        </button>
      )}
    </>
  )
}

/** Loading / error / empty states, so every panel says what's going on. */
export function Loadable(props: {
  loading: boolean
  error: string | null
  empty?: boolean
  emptyText?: string
  height?: number
  children: ReactNode
}) {
  if (props.error) return <div className="empty">Couldn't load this ({props.error}).</div>
  if (props.loading) return <div className="skeleton" style={{ height: props.height }} aria-busy="true" />
  if (props.empty) return <div className="empty">{props.emptyText ?? 'No data yet.'}</div>
  return <>{props.children}</>
}
