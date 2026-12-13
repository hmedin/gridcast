import { Fragment, useState } from 'react'
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import type { TooltipContentProps } from 'recharts'
import { useChartTheme, useIsMobile } from '../theme'

type Row = object
const get = (r: Row, k: string) => (r as Record<string, unknown>)[k]

const compact = (v: number) =>
  Math.abs(v) >= 1000 ? `${(v / 1000).toLocaleString('en-US', { maximumFractionDigits: 1 })}k` : `${v}`

/* ---------- legend ---------- */

export type MarkKind = 'line' | 'dash' | 'area' | 'bar'
export interface LegendItem { name: string; color: string; kind: MarkKind }

function Swatch({ color, kind }: { color: string; kind: MarkKind }) {
  if (kind === 'area' || kind === 'bar')
    return <svg width="12" height="12" aria-hidden><rect width="12" height="12" rx="3" fill={color} /></svg>
  return (
    <svg width="20" height="10" aria-hidden>
      <line x1="1" y1="5" x2="19" y2="5" stroke={color} strokeWidth="2.5" strokeLinecap="round"
        strokeDasharray={kind === 'dash' ? '4 3' : undefined} />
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


/* ---------- tooltip ---------- */

interface TipProps extends TooltipContentProps {
  title: (label: unknown) => string
  format: (v: number, key: string) => string
  kinds: Record<string, { color: string; kind: MarkKind; name: string }>
}

function Tip({ active, payload, label, title, format, kinds }: TipProps) {
  if (!active || !payload?.length) return null
  const rows = payload.filter((p) => p.value != null && kinds[String(p.dataKey)])
  if (!rows.length) return null
  return (
    <div className="tt">
      <div className="title">{title(label)}</div>
      {[...rows].reverse().map((p) => {
        const k = kinds[String(p.dataKey)]
        return (
          <div className="row" key={String(p.dataKey)}>
            <span className="key"><Swatch color={k.color} kind={k.kind} />{k.name}</span>
            <span className="val">{format(Number(p.value), String(p.dataKey))}</span>
          </div>
        )
      })}
    </div>
  )
}

/* ---------- bars ---------- */

export function BarsChart(props: {
  data: Row[]
  x: string
  y: string
  name: string
  format: (v: number) => string
  xFormat?: (v: string) => string
  tipTitle?: (v: string) => string
  highlight?: (row: Row) => boolean
  height?: number
  zeroLine?: boolean
  color?: string
  yFormat?: (v: number) => string
}) {
  const t = useChartTheme()
  const mobile = useIsMobile()
  const vals = props.data.map((r) => Number(get(r, props.y))).filter(Number.isFinite)
  const lo = vals.length ? Math.min(...vals) : 0
  const hi = vals.length ? Math.max(...vals) : 0
  // Only make room below zero when the negative bars are a real part of the picture.
  const realNeg = lo < 0 && -lo > 0.08 * Math.max(hi, 0)
  const yMin = realNeg ? lo * 1.1 : 0
  const base = props.color ?? (props.highlight ? t.barMuted : t.bar)
  const kinds = { [props.y]: { color: t.bar, kind: 'bar' as MarkKind, name: props.name } }
  return (
    <ResponsiveContainer width="100%" height={props.height ?? (mobile ? 190 : 220)}>
      <BarChart data={props.data} margin={{ top: 8, right: 4, bottom: 0, left: 0 }} barCategoryGap="18%">
        <CartesianGrid vertical={false} stroke={t.grid} />
        <XAxis dataKey={props.x} tickFormatter={props.xFormat} tick={{ fill: t.ink2, fontSize: 11 }}
          stroke={t.axis} tickLine={false} minTickGap={mobile ? 24 : 16} />
        <YAxis tickFormatter={props.yFormat ?? compact} tick={{ fill: t.ink2, fontSize: 11 }} width={mobile ? 50 : 62}
          tickLine={false} axisLine={false} domain={[yMin, 'auto']} allowDataOverflow={!realNeg} />
        <Tooltip
          cursor={{ fill: t.grid, opacity: 0.6 }}
          content={(p) => (
            <Tip {...p} kinds={kinds} format={props.format}
              title={(l) => (props.tipTitle ?? props.xFormat ?? String)(String(l))} />
          )}
        />
        {props.zeroLine && <ReferenceLine y={0} stroke={t.ink2} />}
        <Bar dataKey={props.y} name={props.name} radius={[4, 4, 0, 0]} isAnimationActive={false}>
          {props.data.map((r, i) => (
            <Cell key={i} fill={props.highlight?.(r) ? t.barStrong : base} />
          ))}
        </Bar>
      </BarChart>
    </ResponsiveContainer>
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
  const hours = Array.from({ length: 24 }, (_, i) => i)
  const hourLabel = (h: number) => (h === 0 ? '12a' : h < 12 ? `${h}a` : h === 12 ? '12p' : `${h - 12}p`)
  const tick = mobile ? 6 : 3
  const h = hover ? props.rows[hover.r] : null
  const hv = hover && h ? h.cells[hover.c] : null
  return (
    <div className="heat">
      <div className="heat-legend" aria-hidden>
        <span>{props.negLabel}</span>
        <span className="heat-ramp" style={{ background: `linear-gradient(90deg, ${t.divNeg}, ${t.divMid}, ${t.divPos})` }} />
        <span>{props.posLabel}</span>
        <span className="heat-readout">
          {h && hover ? `${h.label}, ${hourLabel(hover.c)}: ${hv == null ? 'no data' : props.format(hv)}` : (mobile ? 'Tap a cell for the value' : 'Hover a cell for the value')}
        </span>
      </div>
      <div className="heat-grid" role="grid" aria-label="Forecast error by day and hour" onMouseLeave={() => setHover(null)}>
        <div className="heat-corner" />
        {hours.map((hh) => (
          <div key={hh} className="heat-col" aria-hidden>{hh % tick === 0 ? hourLabel(hh) : ''}</div>
        ))}
        {props.rows.map((r, ri) => (
          <Fragment key={r.day}>
            <div className="heat-row" aria-hidden>{ri % (mobile ? 3 : 2) === 0 ? r.label : ''}</div>
            {r.cells.map((v, ci) => (
              <div key={ci} className="heat-cell" role="gridcell" tabIndex={-1}
                aria-label={`${r.label} ${hourLabel(ci)}: ${v == null ? 'no data' : props.format(v)}`}
                style={{ background: color(v), outline: hover && hover.r === ri && hover.c === ci ? `2px solid ${t.ink}` : undefined }}
                onMouseEnter={() => setHover({ r: ri, c: ci })} onClick={() => setHover({ r: ri, c: ci })} />
            ))}
          </Fragment>
        ))}
      </div>
    </div>
  )
}
