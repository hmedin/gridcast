import { Fragment, useEffect, useId, useMemo, useRef, useState, type PointerEvent as RPointerEvent, type ReactNode } from 'react'
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  Brush,
  CartesianGrid,
  Cell,
  Line,
  LineChart,
  ReferenceArea,
  ReferenceDot,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import type { MouseHandlerDataParam, TooltipContentProps } from 'recharts'
import { useChartTheme, useIsMobile } from '../theme'
import { setHovered, useHovered } from '../hoverSync'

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

/** Save what a chart shows as a CSV file (timestamps in UTC, values as plotted). */
function downloadCsv(rows: { __x: number }[], series: { key: string; name: string }[], name: string) {
  const q = (s: string) => (/[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s)
  const lines = [
    ['time_utc', ...series.map((s) => s.name)].map(q).join(','),
    ...rows.map((r) => [new Date(r.__x).toISOString(), ...series.map((s) => {
      const v = get(r, s.key)
      return v == null ? '' : String(v)
    })].join(',')),
  ]
  const url = URL.createObjectURL(new Blob([lines.join('\n')], { type: 'text/csv' }))
  const a = document.createElement('a')
  a.href = url
  a.download = `gridcast-${name}.csv`
  a.click()
  URL.revokeObjectURL(url)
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

/** Round axis ticks (steps of 1, 2, 2.5 or 5 x 10^k) covering ``lo``..``hi``. */
function niceTicks(lo: number, hi: number, target = 5): number[] {
  if (!Number.isFinite(lo) || !Number.isFinite(hi)) return []
  if (lo === hi) { lo -= 1; hi += 1 }
  const raw = (hi - lo) / target
  const mag = 10 ** Math.floor(Math.log10(raw))
  const step = ([1, 2, 2.5, 5, 10].find((m) => m * mag >= raw) ?? 10) * mag
  const out: number[] = []
  for (let v = Math.floor(lo / step) * step; v <= Math.ceil(hi / step) * step + step / 2; v += step) out.push(Number(v.toFixed(6)))
  return out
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
  /** File name for the CSV download. */
  csvName?: string
}) {
  const t = useChartTheme()
  const mobile = useIsMobile()
  const rows = useMemo(
    () => props.data.map((r) => ({ ...r, __x: Date.parse(String(get(r, props.x))) })),
    [props.data, props.x],
  )
  const allXs = useMemo(() => rows.map((r) => r.__x), [rows])
  // Zoom window as row indices; drag on the plot or move the slider to set it.
  const [win, setWin] = useState<[number, number] | null>(null)
  const [brushKey, setBrushKey] = useState(0)
  const [drag, setDrag] = useState<{ a: number; b: number } | null>(null)
  const [hidden, setHidden] = useState<Set<string>>(() => new Set())
  const w = win && win[1] < rows.length && win[0] < win[1] ? win : null
  const zoomed = w != null && (w[0] > 0 || w[1] < rows.length - 1)
  const xs = w ? allXs.slice(w[0], w[1] + 1) : allXs
  const resetZoom = () => {
    setWin(null)
    setBrushKey((k) => k + 1)
  }
  const toggle = (key: string) =>
    setHidden((h) => {
      const n = new Set(h)
      if (n.has(key)) n.delete(key)
      else n.add(key)
      return n
    })
  // Drag-to-zoom reads the pointer directly (not the chart's delayed events): pixel x
  // inside the plot area maps linearly onto the visible time range.
  const box = useRef<HTMLDivElement>(null)
  const xAt = (clientX: number, clientY: number, mustBeInside: boolean): number | null => {
    const grid = box.current?.querySelector('.recharts-cartesian-grid')
    if (!grid || xs.length < 2) return null
    const r = grid.getBoundingClientRect()
    if (mustBeInside && (clientX < r.left || clientX > r.right || clientY < r.top || clientY > r.bottom)) return null
    const f = Math.min(1, Math.max(0, (clientX - r.left) / r.width))
    return xs[0] + f * (xs[xs.length - 1] - xs[0])
  }
  const onPointerDown = (e: RPointerEvent<HTMLDivElement>) => {
    if (e.pointerType !== 'mouse' || e.button !== 0) return
    const x = xAt(e.clientX, e.clientY, true)
    if (x != null) setDrag({ a: x, b: x })
  }
  const onPointerMove = (e: RPointerEvent<HTMLDivElement>) => {
    if (!drag) return
    const x = xAt(e.clientX, e.clientY, false)
    if (x != null) setDrag({ ...drag, b: x })
  }
  const finishDrag = () => {
    if (drag) {
      const lo = Math.min(drag.a, drag.b)
      const hi = Math.max(drag.a, drag.b)
      const i0 = allXs.findIndex((x) => x >= lo)
      let i1 = -1
      for (let i = allXs.length - 1; i >= 0; i--) if (allXs[i] <= hi) { i1 = i; break }
      if (i0 >= 0 && i1 - i0 >= 2 && hi - lo > 0.015 * (xs[xs.length - 1] - xs[0])) {
        setWin([i0, i1])
        setBrushKey((k) => k + 1)
      }
    }
    setDrag(null)
  }
  // A release outside the plot (or one the chart never sees) still ends the drag.
  useEffect(() => {
    if (!drag) return
    window.addEventListener('pointerup', finishDrag)
    return () => window.removeEventListener('pointerup', finishDrag)
  })
  const brushable = rows.length > 24
  const frame = useRef<number | null>(null)
  const pending = useRef<[number, number] | null>(null)
  useEffect(() => () => { if (frame.current != null) cancelAnimationFrame(frame.current) }, [])
  // Synced hover: publish the hovered hour; draw other charts' hover as a guide line.
  const id = useId()
  const hovered = useHovered()
  const onHover = (e: MouseHandlerDataParam) => {
    const x = e.activeLabel == null ? NaN : Number(e.activeLabel)
    if (!Number.isNaN(x)) setHovered({ t: x, source: id })
  }
  // Full-screen view.
  const [full, setFull] = useState(false)
  useEffect(() => {
    if (!full) return
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setFull(false)
    window.addEventListener('keydown', onKey)
    document.body.style.overflow = 'hidden'
    return () => {
      window.removeEventListener('keydown', onKey)
      document.body.style.overflow = ''
    }
  }, [full])
  const shown = props.series.filter((s) => rows.some((r) => get(r, s.key) != null))
  const ticks = timeTicks(xs, mobile)
  const spanH = xs.length ? (xs[xs.length - 1] - xs[0]) / 3.6e6 : 0
  const daily = spanH > 24 * 20
  const kindOf = (s: TimeSeries) => (s.kind === 'step' ? 'line' : s.kind) as MarkKind
  const kinds = Object.fromEntries(
    shown.filter((s) => !hidden.has(s.key)).map((s) => [s.key, { color: s.color, kind: kindOf(s), name: s.name }]),
  )
  const lo = xs[0] ?? 0
  const hi = xs[xs.length - 1] ?? 0
  // Narrow screens keep only the first mark (the peak); longer labels clip at the edges.
  const marks = props.marks?.filter((m) => { const x = Date.parse(m.x); return x >= lo && x <= hi }).slice(0, mobile ? 1 : undefined)
  const nowMs = props.now ? Date.parse(props.now) : null
  const height = full ? Math.max(320, window.innerHeight - 190) : props.height ?? (mobile ? 230 : 290)
  // Round y ticks from what's visible, unless the caller fixed them (stacked charts do).
  const yd = props.yDomain
  let yTicks = props.yTicks
  let yDomain = yd
  if (!yTicks && !props.stacked && (!yd || (typeof yd[0] === 'number' && yd[1] === 'auto'))) {
    const vis = w ? rows.slice(w[0], w[1] + 1) : rows
    let mn = Infinity
    let mx = -Infinity
    for (const r of vis)
      for (const s of shown) {
        if (hidden.has(s.key)) continue
        const v = get(r, s.key)
        if (typeof v === 'number') { mn = Math.min(mn, v); mx = Math.max(mx, v) }
      }
    for (const m of marks ?? []) { mn = Math.min(mn, m.y); mx = Math.max(mx, m.y) }
    if (yd && typeof yd[0] === 'number') mn = Math.min(mn, yd[0])
    if (Number.isFinite(mn)) {
      yTicks = niceTicks(mn, mx, mobile ? 4 : 5)
      yDomain = [yTicks[0], yTicks[yTicks.length - 1]]
    }
  }
  const guide = hovered && hovered.source !== id && hovered.t >= lo && hovered.t <= hi ? hovered.t : null
  const preview = shown.find((s) => !hidden.has(s.key)) ?? shown[0]
  const common = {
    data: rows,
    margin: { top: 10, right: mobile ? 6 : 12, bottom: 0, left: 0 },
    onMouseMove: onHover,
    onMouseLeave: () => setHovered(null),
    style: { cursor: drag ? 'col-resize' : 'crosshair', userSelect: 'none' as const },
  }
  const axes = (
    <>
      <CartesianGrid vertical={false} stroke={t.grid} />
      <XAxis dataKey="__x" type="number" scale="time" domain={['dataMin', 'dataMax']} ticks={ticks}
        tick={<TimeTick fill={t.ink2} daily={daily} />} height={daily ? 22 : 34} stroke={t.axis} tickLine={false} interval={0} />
      <YAxis tickFormatter={props.yFormat ?? compact} tick={{ fill: t.ink2, fontSize: 11 }} stroke={t.axis}
        width={mobile ? 50 : 62} tickLine={false} axisLine={false} domain={yDomain ?? ['auto', 'auto']}
        ticks={yTicks} interval={0} />
      <Tooltip
        cursor={{ stroke: t.axis, strokeWidth: 1 }}
        content={(p) => <Tip {...p} kinds={kinds} format={props.format} title={(l) => fullFmt.format(Number(l))} />}
      />
      {props.zeroLine && <ReferenceLine y={0} stroke={t.ink2} strokeDasharray="2 3" />}
      {props.refLines?.map((r) => (
        <ReferenceLine key={r.label} y={r.y} stroke={t.ink2} strokeDasharray="4 4"
          label={{ value: r.label, position: 'insideBottomLeft', fill: t.ink2, fontSize: 11 }} />
      ))}
      {marks?.map((m) => (
        <ReferenceDot key={m.label} x={Date.parse(m.x)} y={m.y} r={4} fill={t.ink} stroke={t.panel} strokeWidth={2}
          ifOverflow="extendDomain"
          label={{ value: m.label, position: 'top', fill: t.ink, fontSize: 11, fontWeight: 600, offset: 8 }} />
      ))}
      {nowMs && xs.length > 0 && nowMs > xs[0] && nowMs < xs[xs.length - 1] && (
        <ReferenceLine x={nowMs} stroke={t.ink2} strokeDasharray="3 3"
          label={{ value: 'now', position: 'insideTopRight', fill: t.ink2, fontSize: 11 }} />
      )}
      {guide != null && <ReferenceLine x={guide} stroke={t.ink2} strokeOpacity={0.55} />}
      {drag && drag.a !== drag.b && (
        <ReferenceArea x1={Math.min(drag.a, drag.b)} x2={Math.max(drag.a, drag.b)} fill={t.ink2} fillOpacity={0.15}
          stroke={t.ink2} strokeOpacity={0.4} />
      )}
      {brushable && (
        <Brush key={brushKey} dataKey="__x" height={mobile ? 40 : 36} travellerWidth={mobile ? 12 : 9}
          stroke={t.axis} fill="transparent" startIndex={w?.[0] ?? 0} endIndex={w?.[1] ?? rows.length - 1}
          traveller={(p) => (
            <g>
              <rect x={p.x} y={p.y} width={p.width} height={p.height} rx={4} fill={t.panel} stroke={t.ink2} strokeWidth={1.2} />
              <line x1={p.x + p.width / 2} x2={p.x + p.width / 2} y1={p.y + p.height * 0.32} y2={p.y + p.height * 0.68}
                stroke={t.ink2} strokeWidth={1.4} strokeLinecap="round" />
            </g>
          )}
          tickFormatter={(v: number) => (daily ? dayFmt.format(v) : `${dayFmt.format(v)} ${shortHour(v)}`)}
          onChange={(r) => {
            // Coalesce slider moves to one redraw per frame so dragging stays smooth.
            if (r.startIndex == null || r.endIndex == null) return
            pending.current = [r.startIndex, r.endIndex]
            if (frame.current == null)
              frame.current = requestAnimationFrame(() => {
                frame.current = null
                if (pending.current) setWin(pending.current)
              })
          }}>
          <LineChart data={rows}>
            {preview && <Line dataKey={preview.key} stroke={t.ink2} strokeOpacity={0.6} strokeWidth={1} dot={false}
              activeDot={false} isAnimationActive={false} />}
          </LineChart>
        </Brush>
      )}
    </>
  )
  return (
    <div className={`chart ${full ? 'full' : ''}`} ref={box} onDoubleClick={zoomed ? resetZoom : undefined}
      onPointerDown={onPointerDown} onPointerMove={onPointerMove}
      role={full ? 'dialog' : undefined} aria-modal={full || undefined}>
      <div className="chart-top">
        <Legend items={shown.map((s) => ({ key: s.key, name: s.name, color: s.color, kind: kindOf(s) }))}
          hidden={hidden} onToggle={shown.length > 1 ? toggle : undefined} />
        <div className="chart-tools">
          {zoomed
            ? <button type="button" className="tool" onClick={resetZoom}>Reset zoom</button>
            : !mobile && <span className="tool-hint">Drag to zoom</span>}
          <button type="button" className="tool" onClick={() => setFull(!full)}
            title={full ? 'Close full screen (Esc)' : 'Open this chart full screen'}>
            {full ? 'Close' : 'Expand'}
          </button>
          <button type="button" className="tool" title="Download this chart's data as CSV"
            onClick={() => downloadCsv(w ? rows.slice(w[0], w[1] + 1) : rows, shown, props.csvName ?? 'chart')}>
            CSV
          </button>
        </div>
      </div>
      <ResponsiveContainer width="100%" height={height + (brushable ? 46 : 0)}>
        {props.stacked ? (
          <AreaChart {...common} stackOffset="sign">
            {axes}
            {shown.map((s) => (
              <Area key={s.key} dataKey={s.key} name={s.name} stackId="a" type="monotone" stroke={s.color}
                hide={hidden.has(s.key)}
                strokeWidth={0} fill={s.color} fillOpacity={0.9} isAnimationActive={false} />
            ))}
          </AreaChart>
        ) : (
          <LineChart {...common}>
            {axes}
            {shown.map((s) => (
              <Line key={s.key} dataKey={s.key} name={s.name} stroke={s.color} isAnimationActive={false}
                hide={hidden.has(s.key)}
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
