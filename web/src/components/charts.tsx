import type { ReactNode } from 'react'
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Line,
  LineChart,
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
  stacked?: boolean
  yFormat?: (v: number) => string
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
        width={mobile ? 38 : 48} tickLine={false} axisLine={false} domain={['auto', 'auto']} />
      <Tooltip
        cursor={{ stroke: t.axis, strokeWidth: 1 }}
        content={(p) => <Tip {...p} kinds={kinds} format={props.format} title={(l) => fullFmt.format(Number(l))} />}
      />
      {props.zeroLine && <ReferenceLine y={0} stroke={t.ink2} strokeDasharray="2 3" />}
      {props.refLines?.map((r) => (
        <ReferenceLine key={r.label} y={r.y} stroke={t.ink2} strokeDasharray="4 4"
          label={{ value: r.label, position: 'insideBottomLeft', fill: t.ink2, fontSize: 11 }} />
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
}) {
  const t = useChartTheme()
  const mobile = useIsMobile()
  const base = props.color ?? (props.highlight ? t.barMuted : t.bar)
  const kinds = { [props.y]: { color: t.bar, kind: 'bar' as MarkKind, name: props.name } }
  return (
    <ResponsiveContainer width="100%" height={props.height ?? (mobile ? 190 : 220)}>
      <BarChart data={props.data} margin={{ top: 8, right: 4, bottom: 0, left: 0 }} barCategoryGap="18%">
        <CartesianGrid vertical={false} stroke={t.grid} />
        <XAxis dataKey={props.x} tickFormatter={props.xFormat} tick={{ fill: t.ink2, fontSize: 11 }}
          stroke={t.axis} tickLine={false} minTickGap={mobile ? 24 : 16} />
        <YAxis tickFormatter={compact} tick={{ fill: t.ink2, fontSize: 11 }} width={mobile ? 34 : 44}
          tickLine={false} axisLine={false} />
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
