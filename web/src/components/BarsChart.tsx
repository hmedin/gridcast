import { useEffect, useMemo, useRef } from 'react'
import * as echarts from 'echarts/core'
import { BarChart } from 'echarts/charts'
import { GridComponent, MarkLineComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import type { EChartsCoreOption } from 'echarts/core'
import { useChartTheme, useIsMobile } from '../theme'

echarts.use([BarChart, GridComponent, TooltipComponent, MarkLineComponent, CanvasRenderer])

type Row = object
const get = (r: Row, k: string) => (r as Record<string, unknown>)[k]
const esc = (s: string) => s.replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c] as string)
const compact = (v: number) =>
  Math.abs(v) >= 1000 ? `${(v / 1000).toLocaleString('en-US', { maximumFractionDigits: 1 })}k` : `${v}`

/** Category bar chart (one series), drawn with ECharts to match the time charts. */
export function BarsChart(props: {
  data: Row[]
  x: string
  y: string
  name: string
  format: (v: number) => string
  xFormat?: (v: string) => string
  tipTitle?: (v: string) => string
  highlight?: (row: Row) => boolean
  /** per-bar colour (overrides highlight) */
  colorOf?: (row: Row) => string
  height?: number
  zeroLine?: boolean
  color?: string
  yFormat?: (v: number) => string
}) {
  const t = useChartTheme()
  const mobile = useIsMobile()
  const el = useRef<HTMLDivElement>(null)
  const chart = useRef<echarts.ECharts | null>(null)

  useEffect(() => {
    if (!el.current) return
    const c = echarts.init(el.current, null, { renderer: 'canvas' })
    chart.current = c
    const ro = new ResizeObserver(() => c.resize())
    ro.observe(el.current)
    return () => {
      ro.disconnect()
      c.dispose()
      chart.current = null
    }
  }, [])

  const option = useMemo<EChartsCoreOption>(() => {
    const vals = props.data.map((r) => Number(get(r, props.y))).filter(Number.isFinite)
    const lo = vals.length ? Math.min(...vals) : 0
    const hi = vals.length ? Math.max(...vals) : 0
    // Only make room below zero when the negative bars are a real part of the picture.
    const realNeg = lo < 0 && -lo > 0.08 * Math.max(hi, 0)
    const base = props.color ?? (props.highlight ? t.barMuted : t.bar)
    const cats = props.data.map((r) => String(get(r, props.x)))
    return {
      animation: false,
      textStyle: { fontFamily: getComputedStyle(document.body).fontFamily },
      grid: { left: 4, right: 6, top: 12, bottom: 4, containLabel: true },
      xAxis: {
        type: 'category',
        data: cats,
        axisLine: { lineStyle: { color: t.axis } },
        axisTick: { show: false },
        axisLabel: { color: t.ink2, fontSize: 11, hideOverlap: true, formatter: (v: string) => (props.xFormat ? props.xFormat(v) : v) },
      },
      yAxis: {
        type: 'value',
        min: realNeg ? undefined : 0,
        axisLabel: { color: t.ink2, fontSize: 11, formatter: (v: number) => (props.yFormat ?? compact)(v) },
        splitLine: { lineStyle: { color: t.grid } },
        axisLine: { show: false },
        axisTick: { show: false },
      },
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'shadow', shadowStyle: { color: t.grid, opacity: 0.6 } },
        backgroundColor: 'transparent', borderWidth: 0, padding: 0, extraCssText: 'box-shadow:none',
        formatter: (ps: { dataIndex: number; value: number }[]) => {
          const p = Array.isArray(ps) ? ps[0] : ps
          if (!p || p.value == null) return ''
          const title = (props.tipTitle ?? props.xFormat ?? String)(cats[p.dataIndex])
          const sw = `<svg width="12" height="12"><rect width="12" height="12" rx="3" fill="${t.bar}"/></svg>`
          return `<div class="tt"><div class="title">${esc(title)}</div><div class="row"><span class="key">${sw}${esc(props.name)}</span><span class="val">${esc(props.format(Number(p.value)))}</span></div></div>`
        },
      },
      series: [{
        type: 'bar',
        name: props.name,
        barCategoryGap: '18%',
        data: props.data.map((r) => ({
          value: get(r, props.y) as number,
          itemStyle: { color: props.colorOf?.(r) ?? (props.highlight?.(r) ? t.barStrong : base), borderRadius: Number(get(r, props.y)) < 0 ? [0, 0, 4, 4] : [4, 4, 0, 0] },
        })),
        emphasis: { disabled: true },
        markLine: props.zeroLine
          ? { symbol: 'none', silent: true, animation: false, label: { show: false }, data: [{ yAxis: 0, lineStyle: { color: t.ink2, type: 'solid' } }] }
          : undefined,
      }],
    }
  }, [props, t])

  useEffect(() => { chart.current?.setOption(option, { notMerge: true }) }, [option])

  return (
    <div ref={el} className="echart" style={{ height: props.height ?? (mobile ? 190 : 220) }}
      role="img" aria-label={`Bar chart: ${props.name}`} />
  )
}
