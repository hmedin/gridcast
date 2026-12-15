import { useEffect, useMemo, useRef } from 'react'
import * as echarts from 'echarts/core'
import { LineChart } from 'echarts/charts'
import { GridComponent, MarkLineComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import type { EChartsCoreOption } from 'echarts/core'
import { useChartTheme, useIsMobile } from '../theme'
import { Legend } from './charts'

echarts.use([LineChart, GridComponent, TooltipComponent, MarkLineComponent, CanvasRenderer])

const label = (h: number) => (h === 0 ? '12a' : h < 12 ? `${h}a` : h === 12 ? '12p' : `${h - 12}p`)
const esc = (s: string) => s.replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c] as string)

/** Lines across the 24 hours of the day (Central), one per series; straight segments. */
export function HourChart(props: {
  rows: ({ hour: number } & Record<string, number>)[]
  series: { key: string; name: string; color: string; dash?: boolean }[]
  format: (v: number) => string
  yFormat?: (v: number) => string
  zeroLine?: boolean
  height?: number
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
    const byHour = new Map(props.rows.map((r) => [r.hour, r]))
    const hours = Array.from({ length: 24 }, (_, h) => h)
    return {
      animation: false,
      textStyle: { fontFamily: getComputedStyle(document.body).fontFamily },
      grid: { left: mobile ? 48 : 62, right: 14, top: 10, bottom: 26 },
      xAxis: {
        type: 'category', data: hours.map(label), boundaryGap: false,
        axisLine: { lineStyle: { color: t.axis } }, axisTick: { show: false },
        axisLabel: { color: t.ink2, fontSize: 11, interval: mobile ? 5 : 2 },
      },
      yAxis: {
        type: 'value', splitLine: { lineStyle: { color: t.grid } },
        axisLabel: { color: t.ink2, fontSize: 11, formatter: (v: number) => (props.yFormat ? props.yFormat(v) : String(v)) },
      },
      tooltip: {
        trigger: 'axis', backgroundColor: 'transparent', borderWidth: 0, padding: 0, extraCssText: 'box-shadow:none',
        axisPointer: { type: 'line', lineStyle: { color: t.axis } },
        formatter: (ps: { seriesName: string; value: number | null; axisValue: string }[]) => {
          const list = (Array.isArray(ps) ? ps : [ps]).filter((p) => p.value != null && p.seriesName)
          if (!list.length) return ''
          const body = list.map((p) => `<div class="row"><span class="key">${esc(p.seriesName)}</span><span class="val">${esc(props.format(Number(p.value)))}</span></div>`).join('')
          return `<div class="tt"><div class="title">${esc(list[0].axisValue)} hour</div>${body}</div>`
        },
      },
      series: [
        ...props.series.map((s) => ({
          name: s.name, type: 'line', showSymbol: false, symbolSize: 7, emphasis: { disabled: true },
          data: hours.map((h) => byHour.get(h)?.[s.key] ?? null),
          lineStyle: { color: s.color, width: 2, type: s.dash ? [5, 4] : 'solid' },
          itemStyle: { color: s.color, borderColor: t.panel, borderWidth: 2 },
        })),
        ...(props.zeroLine
          ? [{ name: '', type: 'line', data: [], silent: true,
              markLine: { symbol: 'none', silent: true, label: { show: false }, data: [{ yAxis: 0, lineStyle: { color: t.axis, type: 'solid' } }] } }]
          : []),
      ],
    }
  }, [props, t, mobile])

  useEffect(() => {
    chart.current?.setOption(option, true)
  }, [option])

  return (
    <div className="chart">
      <div className="chart-top">
        <Legend items={props.series.map((s) => ({ key: s.key, name: s.name, color: s.color, kind: s.dash ? 'dash' : 'line' }))} />
      </div>
      <div ref={el} style={{ height: props.height ?? 220, width: '100%' }} />
    </div>
  )
}
