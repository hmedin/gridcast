import type { ReactNode } from 'react'

export function Segmented<T extends string>(props: {
  label: string
  options: readonly T[]
  value: T
  onChange: (v: T) => void
  format?: (v: T) => string
}) {
  return (
    <div className="control">
      <label>{props.label}</label>
      <div className="seg" role="group" aria-label={props.label}>
        {props.options.map((o) => (
          <button key={o} type="button" aria-pressed={o === props.value} onClick={() => props.onChange(o)}>
            {props.format ? props.format(o) : o}
          </button>
        ))}
      </div>
    </div>
  )
}

export function Stat(props: { label: string; value: ReactNode; small?: boolean; title?: string }) {
  return (
    <div title={props.title}>
      <div className="stat-label">{props.label}</div>
      <div className={props.small ? 'stat small' : 'stat'}>{props.value}</div>
    </div>
  )
}

/** Loading / error / empty states, so every panel says what's going on. */
export function Loadable(props: {
  loading: boolean
  error: string | null
  empty?: boolean
  emptyText?: string
  children: ReactNode
}) {
  if (props.error) return <div className="empty">Couldn't load this ({props.error}).</div>
  if (props.loading) return <div className="skeleton" aria-busy="true" />
  if (props.empty) return <div className="empty">{props.emptyText ?? 'No data yet.'}</div>
  return <>{props.children}</>
}
