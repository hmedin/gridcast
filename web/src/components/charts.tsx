import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import type { TooltipContentProps } from 'recharts'
import { useChartTheme } from '../theme'

export interface SeriesDef {
  key: string
  name: string
  slot: 0 | 1 | 2
}

type Row = object
const get = (r: Row, k: string) => (r as Record<string, unknown>)[k]
const tickStyle = (fill: string) => ({ fill, fontSize: 12 })
const compact = (v: number) =>
  Math.abs(v) >= 1000 ? `${(v / 1000).toLocaleString('en-US', { maximumFractionDigits: 1 })}k` : `${v}`

function TipBox(props: TooltipContentProps & { colors: Record<string, string>; format: (v: number) => string; title?: (label: string) => string }) {
  const { active, payload, label } = props
  if (!active || !payload?.length) return null
  return (
    <div className="tt">
      <div style={{ marginBottom: 4 }}>{props.title ? props.title(String(label)) : String(label)}</div>
      {payload.map((p) =>
        p.value == null ? null : (
          <div className="row" key={String(p.dataKey)}>
            <span className="key">
              <span className="swatch" style={{ background: props.colors[String(p.dataKey)] ?? p.color }} />
              {p.name}
            </span>
            <span className="val">{props.format(Number(p.value))}</span>
          </div>
        ),
      )}
    </div>
  )
}

/** Lines with names at their right-hand ends (no legend needed) and a crosshair tooltip. */
export function LinesChart(props: {
  data: readonly Row[]
  x: string
  series: SeriesDef[]
  format: (v: number) => string
  xFormat?: (v: string) => string
  height?: number
  yLabel: string
}) {
  const t = useChartTheme()
  const colors = Object.fromEntries(props.series.map((s) => [s.key, t.series[s.slot]]))
  const shown = props.series.filter((s) => props.data.some((r) => get(r, s.key) != null))
  const endLabel = (s: SeriesDef) => (p: { x?: number | string; y?: number | string; index?: number }) => {
    let last = -1
    props.data.forEach((r, i) => { if (get(r, s.key) != null) last = i })
    if (p.index !== last || p.x == null || p.y == null) return null
    return (
      <text x={Number(p.x) + 6} y={Number(p.y)} dy={4} fill={t.ink2} fontSize={12}>
        {s.name}
      </text>
    )
  }
  return (
    <ResponsiveContainer width="100%" height={props.height ?? 300}>
      <LineChart data={props.data} margin={{ top: 8, right: 120, bottom: 4, left: 4 }}>
        <CartesianGrid vertical={false} stroke={t.grid} />
        <XAxis dataKey={props.x} tickFormatter={props.xFormat} tick={tickStyle(t.ink2)} stroke={t.axis} minTickGap={24} />
        <YAxis tickFormatter={compact} tick={tickStyle(t.ink2)} stroke={t.axis} width={56}
          label={{ value: props.yLabel, angle: -90, position: 'insideLeft', fill: t.ink2, fontSize: 12, dx: 4 }}
          domain={['auto', 'auto']} />
        <Tooltip
          cursor={{ stroke: t.axis }}
          content={(p) => <TipBox {...p} colors={colors} format={props.format} title={props.xFormat} />}
        />
        {shown.map((s) => (
          <Line key={s.key} type="monotone" dataKey={s.key} name={s.name} stroke={colors[s.key]}
            strokeWidth={2} dot={false} activeDot={{ r: 4, stroke: t.surface, strokeWidth: 2 }}
            connectNulls={false} isAnimationActive={false} label={endLabel(s)} />
        ))}
      </LineChart>
    </ResponsiveContainer>
  )
}

/** One series of bars; optional highlighted bars in a darker step of the same hue. */
export function BarsChart(props: {
  data: readonly Row[]
  x: string
  y: string
  name: string
  format: (v: number) => string
  xFormat?: (v: string) => string
  highlight?: (row: Row) => boolean
  height?: number
  yLabel: string
}) {
  const t = useChartTheme()
  const base = props.highlight ? t.muted : t.series[0]
  return (
    <ResponsiveContainer width="100%" height={props.height ?? 240}>
      <BarChart data={props.data} margin={{ top: 8, right: 8, bottom: 4, left: 4 }} barCategoryGap="15%">
        <CartesianGrid vertical={false} stroke={t.grid} />
        <XAxis dataKey={props.x} tickFormatter={props.xFormat} tick={tickStyle(t.ink2)} stroke={t.axis} minTickGap={16} />
        <YAxis tickFormatter={compact} tick={tickStyle(t.ink2)} stroke={t.axis} width={56}
          label={{ value: props.yLabel, angle: -90, position: 'insideLeft', fill: t.ink2, fontSize: 12, dx: 4 }} />
        <Tooltip
          cursor={{ fill: t.grid, opacity: 0.5 }}
          content={(p) => <TipBox {...p} colors={{ [props.y]: t.series[0] }} format={props.format} title={props.xFormat} />}
        />
        <Bar dataKey={props.y} name={props.name} radius={[4, 4, 0, 0]} isAnimationActive={false}>
          {props.data.map((r, i) => (
            <Cell key={i} fill={props.highlight?.(r) ? t.emphasis : base} />
          ))}
        </Bar>
      </BarChart>
    </ResponsiveContainer>
  )
}
