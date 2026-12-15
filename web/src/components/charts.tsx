import { Fragment, useState } from 'react'
import { useChartTheme, useIsMobile } from '../theme'



/* ---------- legend ---------- */

export type MarkKind = 'line' | 'dash' | 'dot' | 'area' | 'bar'
export interface LegendItem { name: string; color: string; kind: MarkKind }

function Swatch({ color, kind }: { color: string; kind: MarkKind }) {
  if (kind === 'area' || kind === 'bar')
    return <svg width="12" height="12" aria-hidden><rect width="12" height="12" rx="3" fill={color} /></svg>
  return (
    <svg width="20" height="10" aria-hidden>
      <line x1="1" y1="5" x2="19" y2="5" stroke={color} strokeWidth="2.5" strokeLinecap="round"
        strokeDasharray={kind === 'dash' ? '4 3' : kind === 'dot' ? '0.5 4' : undefined} />
    </svg>
  )
}

export function Legend({ items, hidden, onToggle }: {
  items: (LegendItem & { key?: string })[]
  hidden?: Set<string>
  onToggle?: (key: string) => void
}) {
  if (!onToggle)
    return (
      <div className="legend" role="list">
        {items.map((i) => (
          <span className="item" role="listitem" key={i.name}><Swatch color={i.color} kind={i.kind} />{i.name}</span>
        ))}
      </div>
    )
  return (
    <div className="legend">
      {items.map((i) => {
        const off = hidden?.has(i.key ?? i.name) ?? false
        return (
          <button type="button" className={`item toggle ${off ? 'off' : ''}`} key={i.name} aria-pressed={!off}
            title={off ? `Show ${i.name}` : `Hide ${i.name}`} onClick={() => onToggle(i.key ?? i.name)}>
            <Swatch color={i.color} kind={i.kind} />{i.name}
          </button>
        )
      })}
    </div>
  )
}


/* ---------- sparkline (no axes; for headline tiles) ---------- */

export function Sparkline(props: { values: (number | null)[]; color: string; label: string; height?: number }) {
  const v = props.values.map((x) => (x == null || !Number.isFinite(x) ? null : x))
  const nums = v.filter((x): x is number => x != null)
  if (nums.length < 2) return null
  const w = 120
  const h = props.height ?? 32
  const lo = Math.min(...nums)
  const hi = Math.max(...nums)
  const y = (x: number) => h - 3 - ((x - lo) / (hi - lo || 1)) * (h - 6)
  const step = w / (v.length - 1)
  let d = ''
  v.forEach((x, i) => {
    if (x == null) return
    d += `${d && v[i - 1] != null ? 'L' : 'M'}${(i * step).toFixed(1)},${y(x).toFixed(1)}`
  })
  const last = v.length - 1 - [...v].reverse().findIndex((x) => x != null)
  return (
    <svg className="spark" viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" role="img" aria-label={props.label}>
      <path d={d} fill="none" stroke={props.color} strokeWidth={2} vectorEffect="non-scaling-stroke"
        strokeLinejoin="round" strokeLinecap="round" />
      <circle cx={last * step} cy={y(v[last] as number)} r={2.5} fill={props.color} />
    </svg>
  )
}

/* ---------- heatmap: day x hour of day, diverging colour ---------- */

const hex = (c: string) => [1, 3, 5].map((i) => parseInt(c.slice(i, i + 2), 16))
const mix = (a: string, b: string, k: number) => {
  const [x, y] = [hex(a), hex(b)]
  return `rgb(${x.map((v, i) => Math.round(v + (y[i] - v) * k)).join(',')})`
}

export function Heatmap(props: {
  rows: { day: string; label: string; cells: (number | null)[] }[]
  format: (v: number) => string
  posLabel: string
  negLabel: string
}) {
  const t = useChartTheme()
  const mobile = useIsMobile()
  const [hover, setHover] = useState<{ r: number; c: number } | null>(null)
  const all = props.rows.flatMap((r) => r.cells).filter((x): x is number => x != null)
  const sorted = all.map(Math.abs).sort((a, b) => a - b)
  const scale = sorted.length ? sorted[Math.floor(0.95 * (sorted.length - 1))] || 1 : 1 // robust max
  const color = (v: number | null) => {
    if (v == null) return 'transparent'
    const k = Math.min(1, Math.abs(v) / scale)
    return mix(t.divMid, v > 0 ? t.divPos : t.divNeg, k)
  }
  const hourLabel = (h: number) => (h === 0 ? '12a' : h < 12 ? `${h}a` : h === 12 ? '12p' : `${h - 12}p`)
  // Phones: 3-hour blocks (mean of the hours that have data), so 8 tappable cells fit
  // the screen without sideways scrolling. Desktop: every hour.
  const block = mobile ? 3 : 1
  const ncol = 24 / block
  const cols = Array.from({ length: ncol }, (_, i) => i * block)
  const rows = props.rows.map((r) => ({
    ...r,
    cells: cols.map((c) => {
      const v = r.cells.slice(c, c + block).filter((x): x is number => x != null)
      return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null
    }),
  }))
  const colLabel = (c: number) => (block === 1 ? hourLabel(cols[c]) : `${hourLabel(cols[c])}–${hourLabel((cols[c] + block) % 24)}`)
  const tick = mobile ? 1 : 3
  const h = hover ? rows[hover.r] : null
  const hv = hover && h ? h.cells[hover.c] : null
  return (
    <div className="heat">
      <div className="heat-legend" aria-hidden>
        <span>{props.negLabel}</span>
        <span className="heat-ramp" style={{ background: `linear-gradient(90deg, ${t.divNeg}, ${t.divMid}, ${t.divPos})` }} />
        <span>{props.posLabel}</span>
        <span className="heat-readout" aria-live="polite">
          {h && hover ? `${h.label}, ${colLabel(hover.c)}${block > 1 ? ' avg' : ''}: ${hv == null ? 'no data' : props.format(hv)}` : (mobile ? 'Tap a cell for the value' : 'Hover a cell for the value')}
        </span>
      </div>
      <div className="heat-grid" role="grid" tabIndex={0}
        style={{ gridTemplateColumns: `${mobile ? 38 : 46}px repeat(${ncol}, minmax(0, 1fr))` }}
        aria-label="Forecast error by day and hour. Use the arrow keys to move between cells."
        onMouseLeave={() => setHover(null)}
        onFocus={() => { if (!hover) setHover({ r: 0, c: 0 }) }}
        onKeyDown={(e) => {
          const step: Record<string, [number, number]> = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] }
          const d = step[e.key]
          if (!d) return
          e.preventDefault()
          const cur = hover ?? { r: 0, c: 0 }
          setHover({
            r: Math.min(rows.length - 1, Math.max(0, cur.r + d[0])),
            c: Math.min(ncol - 1, Math.max(0, cur.c + d[1])),
          })
        }}>
        <div className="heat-corner" />
        {cols.map((hh, ci) => (
          <div key={hh} className="heat-col" aria-hidden>{ci % tick === 0 ? hourLabel(hh) : ''}</div>
        ))}
        {rows.map((r, ri) => (
          <Fragment key={r.day}>
            <div className="heat-row" aria-hidden>{ri % (mobile ? 3 : 2) === 0 ? r.label : ''}</div>
            {r.cells.map((v, ci) => (
              <div key={ci} className="heat-cell" role="gridcell" tabIndex={-1}
                aria-label={`${r.label} ${colLabel(ci)}: ${v == null ? 'no data' : props.format(v)}`}
                style={{ background: color(v), outline: hover && hover.r === ri && hover.c === ci ? `2px solid ${t.ink}` : undefined }}
                onMouseEnter={() => setHover({ r: ri, c: ci })} onClick={() => setHover({ r: ri, c: ci })} />
            ))}
          </Fragment>
        ))}
      </div>
    </div>
  )
}
