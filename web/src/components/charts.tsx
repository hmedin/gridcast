import { Fragment, useState, type ReactNode } from 'react'
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Line,
  LineChart,
  ReferenceDot,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import type { TooltipContentProps } from 'recharts'
import { useChartTheme, useIsMobile } from '../theme'

const CT = 'America/Chicago'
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

export function Legend({ items }: { items: LegendItem[] }) {
  return (
    <div className="legend" role="list">
      {items.map((i) => (
        <span className="item" role="listitem" key={i.name}><Swatch color={i.color} kind={i.kind} />{i.name}</span>
      ))}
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

/* ---------- time helpers ---------- */

const hourFmt = new Intl.DateTimeFormat('en-US', { hour: 'numeric', timeZone: CT })
const dayFmt = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', timeZone: CT })
const fullFmt = new Intl.DateTimeFormat('en-US', { weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', timeZone: CT })
const ctHour = (ms: number) => Number(new Intl.DateTimeFormat('en-US', { hour: 'numeric', hourCycle: 'h23', timeZone: CT }).format(ms))
const shortHour = (ms: number) => hourFmt.format(ms).replace(' AM', 'a').replace(' PM', 'p')

/** Ticks on whole Central-time hours: every 6 h (or 12 h / 24 h when the span is long). */
function timeTicks(xs: number[], mobile: boolean): number[] {
  if (!xs.length) return []
  const spanH = (xs[xs.length - 1] - xs[0]) / 3.6e6
  const per = mobile ? 4 : 8
  const step = [3, 6, 12, 24, 48, 72, 168, 336, 504, 720].find((s) => spanH / s <= per) ?? 1440
  const start = Math.ceil(xs[0] / 3.6e6) * 3.6e6
  const out: number[] = []
  let midnights = 0
  for (let t = start; t <= xs[xs.length - 1]; t += 3.6e6) {
    const h = ctHour(t)
    if (step < 24) {
      if (h % step === 0) out.push(t)
    } else if (h === 0) {
      if (midnights % (step / 24) === 0) out.push(t)
      midnights++
    }
  }
  return out
}

function TimeTick(props: { x?: number; y?: number; payload?: { value: number }; fill: string; daily: boolean }) {
  const { x = 0, y = 0, payload, fill, daily } = props
  if (!payload) return null
  const t = payload.value
  const midnight = ctHour(t) === 0
  return (
    <g transform={`translate(${x},${y})`}>
      <text dy={12} textAnchor="middle" fill={fill} fontSize={11}>{daily ? dayFmt.format(t) : midnight ? '12a' : shortHour(t)}</text>
      {!daily && midnight && <text dy={25} textAnchor="middle" fill={fill} fontSize={11}>{dayFmt.format(t)}</text>}
    </g>
  )
}

/* ---------- time series (lines, steps, stacked areas) ---------- */

export interface TimeSeries {
  key: string
  name: string
  color: string
  kind: 'line' | 'dash' | 'step' | 'area'
  width?: number
}

export function TimeChart(props: {
  data: Row[]
  x: string // ISO timestamp field
  series: TimeSeries[]
  format: (v: number, key: string) => string
  height?: number
  now?: string | null
  zeroLine?: boolean
  refLines?: { y: number; label: string }[]
  /** Labelled points, e.g. the peak or the biggest miss. */
  marks?: { x: string; y: number; label: string }[]
  stacked?: boolean
  yFormat?: (v: number) => string
  yDomain?: [number | string | ((v: number) => number), number | string | ((v: number) => number)]
  yTicks?: number[]
  footer?: ReactNode
}) {
  const t = useChartTheme()
  const mobile = useIsMobile()
  const rows = props.data.map((r) => ({ ...r, __x: Date.parse(String(get(r, props.x))) }))
  const xs = rows.map((r) => r.__x)
  const shown = props.series.filter((s) => rows.some((r) => get(r, s.key) != null))
  const ticks = timeTicks(xs, mobile)
  const spanH = xs.length ? (xs[xs.length - 1] - xs[0]) / 3.6e6 : 0
  const daily = spanH > 24 * 20
  const kinds = Object.fromEntries(
    shown.map((s) => [s.key, { color: s.color, kind: (s.kind === 'step' ? 'line' : s.kind) as MarkKind, name: s.name }]),
  )
  const nowMs = props.now ? Date.parse(props.now) : null
  const height = props.height ?? (mobile ? 230 : 290)
  const common = {
    data: rows,
    margin: { top: 10, right: mobile ? 6 : 12, bottom: 0, left: 0 },
  }
  const axes = (
    <>
      <CartesianGrid vertical={false} stroke={t.grid} />
      <XAxis dataKey="__x" type="number" scale="time" domain={['dataMin', 'dataMax']} ticks={ticks}
        tick={<TimeTick fill={t.ink2} daily={daily} />} height={daily ? 22 : 34} stroke={t.axis} tickLine={false} interval={0} />
      <YAxis tickFormatter={props.yFormat ?? compact} tick={{ fill: t.ink2, fontSize: 11 }} stroke={t.axis}
        width={mobile ? 50 : 62} tickLine={false} axisLine={false} domain={props.yDomain ?? ['auto', 'auto']}
        ticks={props.yTicks} interval={0} />
      <Tooltip
        cursor={{ stroke: t.axis, strokeWidth: 1 }}
        content={(p) => <Tip {...p} kinds={kinds} format={props.format} title={(l) => fullFmt.format(Number(l))} />}
      />
      {props.zeroLine && <ReferenceLine y={0} stroke={t.ink2} strokeDasharray="2 3" />}
      {props.refLines?.map((r) => (
        <ReferenceLine key={r.label} y={r.y} stroke={t.ink2} strokeDasharray="4 4"
          label={{ value: r.label, position: 'insideBottomLeft', fill: t.ink2, fontSize: 11 }} />
      ))}
      {props.marks?.map((m) => (
        <ReferenceDot key={m.label} x={Date.parse(m.x)} y={m.y} r={4} fill={t.ink} stroke={t.panel} strokeWidth={2}
          ifOverflow="extendDomain"
          label={{ value: m.label, position: 'top', fill: t.ink, fontSize: 11, fontWeight: 600, offset: 8 }} />
      ))}
      {nowMs && xs.length > 0 && nowMs > xs[0] && nowMs < xs[xs.length - 1] && (
        <ReferenceLine x={nowMs} stroke={t.ink2} strokeDasharray="3 3"
          label={{ value: 'now', position: 'insideTopRight', fill: t.ink2, fontSize: 11 }} />
      )}
    </>
  )
  return (
    <div>
      <Legend items={shown.map((s) => ({ name: s.name, color: s.color, kind: kinds[s.key].kind }))} />
      <ResponsiveContainer width="100%" height={height}>
        {props.stacked ? (
          <AreaChart {...common} stackOffset="sign">
            {axes}
            {shown.map((s) => (
              <Area key={s.key} dataKey={s.key} name={s.name} stackId="a" type="monotone" stroke={s.color}
                strokeWidth={0} fill={s.color} fillOpacity={0.9} isAnimationActive={false} />
            ))}
          </AreaChart>
        ) : (
          <LineChart {...common}>
            {axes}
            {shown.map((s) => (
              <Line key={s.key} dataKey={s.key} name={s.name} stroke={s.color} isAnimationActive={false}
                type={s.kind === 'step' ? 'stepAfter' : 'monotone'} strokeWidth={s.width ?? 2}
                strokeDasharray={s.kind === 'dash' ? '5 4' : undefined} dot={false} connectNulls={false}
                activeDot={{ r: 4, stroke: t.panel, strokeWidth: 2 }} />
            ))}
          </LineChart>
        )}
      </ResponsiveContainer>
      {props.footer}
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
