import type { ReactNode } from 'react'

export function Panel(props: { title: string; desc?: ReactNode; children: ReactNode; id?: string }) {
  return (
    <section className="panel" id={props.id} aria-labelledby={props.id ? `${props.id}-h` : undefined}>
      <h2 id={props.id ? `${props.id}-h` : undefined}>{props.title}</h2>
      {props.desc && <p className="desc">{props.desc}</p>}
      {props.children}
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
