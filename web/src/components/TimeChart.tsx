import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from 'react'
import * as echarts from 'echarts/core'
import { LineChart } from 'echarts/charts'
import { DataZoomComponent, GraphicComponent, GridComponent, MarkLineComponent, MarkPointComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import type { EChartsCoreOption } from 'echarts/core'
import { useChartTheme, useIsMobile } from '../theme'
import { setHovered, useHovered } from '../hoverSync'
import { Legend, type MarkKind } from './charts'

// Only the pieces we draw, so the bundle carries a fraction of ECharts.
echarts.use([LineChart, GridComponent, TooltipComponent, DataZoomComponent, MarkLineComponent, MarkPointComponent, GraphicComponent, CanvasRenderer])

const CT = 'America/Chicago'
type Row = object
const get = (r: Row, k: string) => (r as Record<string, unknown>)[k]
const hourFmt = new Intl.DateTimeFormat('en-US', { hour: 'numeric', timeZone: CT })
const dayFmt = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', timeZone: CT })
const fullFmt = new Intl.DateTimeFormat('en-US', { weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', timeZone: CT })
const ctHour = (ms: number) => Number(new Intl.DateTimeFormat('en-US', { hour: 'numeric', hourCycle: 'h23', timeZone: CT }).format(ms))
const shortHour = (ms: number) => hourFmt.format(ms).replace(' AM', 'a').replace(' PM', 'p')
const esc = (s: string) => s.replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c] as string)

function swatchSvg(color: string, kind: MarkKind): string {
  if (kind === 'area' || kind === 'bar') return `<svg width="12" height="12"><rect width="12" height="12" rx="3" fill="${color}"/></svg>`
  return `<svg width="20" height="10"><line x1="1" y1="5" x2="19" y2="5" stroke="${color}" stroke-width="2.5" stroke-linecap="round"${kind === 'dash' ? ' stroke-dasharray="4 3"' : kind === 'dot' ? ' stroke-dasharray="0.5 4"' : ''}/></svg>`
}

export interface TimeSeries {
  key: string
  name: string
  color: string
  kind: 'line' | 'dash' | 'dot' | 'step' | 'area'
  width?: number
  /** row field shown in brackets after the name in the tooltip (e.g. a model version) */
  tag?: string
}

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

/** Time-series chart (lines, steps, stacked areas) drawn with ECharts: drag to zoom,
 * a preview slider to pan, ctrl/pinch + wheel to zoom, legend toggles, synced hover. */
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
  const id = useId()
  const el = useRef<HTMLDivElement>(null)
  const chart = useRef<echarts.ECharts | null>(null)
  const [hidden, setHidden] = useState<Set<string>>(() => new Set())
  const [zoom, setZoom] = useState<[number, number] | null>(null) // visible ms range when zoomed
  const [full, setFull] = useState(false)
  const hovered = useHovered()

  const rows = useMemo(
    () => props.data.map((r) => ({ ...r, __x: Date.parse(String(get(r, props.x))) })),
    [props.data, props.x],
  )
  const xs = rows.map((r) => r.__x)
  const x0 = xs[0] ?? 0
  const x1 = xs[xs.length - 1] ?? 0
  const shown = props.series.filter((s) => rows.some((r) => get(r, s.key) != null))
  const visible = shown.filter((s) => !hidden.has(s.key))
  const visibleKey = visible.map((s) => s.key).join()
  const kindOf = (s: TimeSeries) => (s.kind === 'step' ? 'line' : s.kind) as MarkKind
  const spanH = (x1 - x0) / 3.6e6
  const daily = spanH > 24 * 20
  const brushable = rows.length > 24
  const height = full ? Math.max(320, window.innerHeight - 170) : props.height ?? (mobile ? 230 : 290)
  const marks = (props.marks ?? []).slice(0, mobile ? 1 : undefined)
  const nowMs = props.now ? Date.parse(props.now) : null

  // Create once, keep sized to its box, dispose on unmount.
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

  // The full option, rebuilt when the data, theme or visible series change.
  const option = useMemo<EChartsCoreOption>(() => {
    const font = getComputedStyle(document.body).fontFamily
    const yd = props.yDomain
    const yAxis: Record<string, unknown> = {
      type: 'value',
      scale: !(yd && typeof yd[0] === 'number'),
      axisLabel: { color: t.ink2, fontSize: 11, formatter: (v: number) => (props.yFormat ? props.yFormat(v) : String(v)) },
      splitLine: { lineStyle: { color: t.grid } },
      axisLine: { show: false },
      axisTick: { show: false },
    }
    if (props.yTicks && props.yTicks.length > 1) {
      yAxis.min = props.yTicks[0]
      yAxis.max = props.yTicks[props.yTicks.length - 1]
      yAxis.interval = props.yTicks[1] - props.yTicks[0]
    } else if (yd && typeof yd[0] === 'number') {
      yAxis.min = yd[0]
      if (typeof yd[1] === 'number') yAxis.max = yd[1]
    }
    const lines: Record<string, unknown>[] = []
    if (props.zeroLine) lines.push({ yAxis: 0, lineStyle: { color: t.axis, type: 'solid' }, label: { show: false } })
    for (const r of props.refLines ?? [])
      lines.push({ yAxis: r.y, lineStyle: { color: t.ink2, type: [4, 4] }, label: { formatter: r.label, position: 'insideStartTop', color: t.ink2, fontSize: 11 } })
    if (nowMs && nowMs > x0 && nowMs < x1)
      lines.push({ xAxis: nowMs, lineStyle: { color: t.ink2, type: [3, 3] }, label: { formatter: 'now', position: 'insideEndTop', color: t.ink2, fontSize: 11 } })
    const series = visible.map((s) => ({
      id: s.key,
      name: s.name,
      type: 'line',
      data: rows.map((r) => [r.__x, get(r, s.key) ?? null]),
      showSymbol: false,
      symbolSize: 7,
      connectNulls: false,
      smooth: false, // hourly values: straight segments, nothing invented between hours
      smoothMonotone: 'x',
      step: s.kind === 'step' ? 'end' : false,
      stack: props.stacked ? 'a' : undefined,
      stackStrategy: 'samesign',
      lineStyle: { color: s.color, width: props.stacked ? 0 : s.width ?? 2, type: s.kind === 'dash' ? [5, 4] : s.kind === 'dot' ? [0.5, 5] : 'solid', cap: 'round' },
      itemStyle: { color: s.color, borderColor: t.panel, borderWidth: 2 },
      areaStyle: props.stacked ? { color: s.color, opacity: t.dark ? 0.72 : 0.8 } : undefined,
      emphasis: { disabled: true },
      z: s.kind === 'dash' ? 2 : 3,
    }))
    // Reference lines and marks ride on a helper series so hiding a series keeps them.
    series.push({
      id: '__ref', name: '', type: 'line', data: [], silent: true,
      markLine: { symbol: 'none', silent: true, animation: false, data: lines },
      markPoint: {
        animation: false, symbol: 'circle', symbolSize: 8,
        itemStyle: { color: t.ink, borderColor: t.panel, borderWidth: 2 },
        label: { position: 'top', color: t.ink, fontSize: 11, fontWeight: 600, distance: 8, backgroundColor: t.panel, padding: [2, 4], borderRadius: 4 },
        // a label near either edge grows inward, so it never runs over the axis labels
        data: marks.map((m) => {
          const x = Date.parse(m.x)
          const f = x1 > x0 ? (x - x0) / (x1 - x0) : 0.5
          const align = f < 0.2 ? 'left' : f > 0.8 ? 'right' : 'center'
          return { coord: [x, m.y], value: m.label, label: { formatter: m.label, align, offset: [align === 'left' ? -4 : align === 'right' ? 4 : 0, 0] } }
        }),
      },
    } as never)
    series.push({ id: '__guide', name: '', type: 'line', data: [], silent: true, markLine: { symbol: 'none', silent: true, animation: false, data: [] } } as never)
    const kinds = Object.fromEntries(visible.map((s) => [s.name, { key: s.key, color: s.color, kind: kindOf(s), tag: s.tag }]))
    return {
      animation: false,
      textStyle: { fontFamily: font },
      grid: { left: 4, right: mobile ? 8 : 14, top: 14, bottom: brushable ? (mobile ? 58 : 54) : 6, containLabel: true },
      xAxis: {
        type: 'time',
        min: x0,
        max: x1,
        splitNumber: mobile ? 4 : 7,
        axisLine: { lineStyle: { color: t.axis } },
        axisTick: { show: false },
        splitLine: { show: false },
        axisLabel: {
          color: t.ink2, fontSize: 11, hideOverlap: true, lineHeight: 14,
          formatter: (v: number) => {
            if (daily) return dayFmt.format(v)
            return ctHour(v) === 0 ? `12a\n${dayFmt.format(v)}` : shortHour(v)
          },
        },
        axisPointer: { show: true, type: 'line', lineStyle: { color: t.axis }, label: { show: false } },
      },
      yAxis,
      tooltip: {
        trigger: 'axis',
        backgroundColor: 'transparent', borderWidth: 0, padding: 0, extraCssText: 'box-shadow:none',
        axisPointer: { type: 'line', lineStyle: { color: t.axis } },
        formatter: (ps: { seriesName: string; dataIndex: number; value: [number, number | null] }[]) => {
          const list = (Array.isArray(ps) ? ps : [ps]).filter((p) => p.value?.[1] != null && kinds[p.seriesName])
          if (!list.length) return ''
          const head = `<div class="title">${esc(fullFmt.format(list[0].value[0]))}</div>`
          const body = [...list].reverse().map((p) => {
            const k = kinds[p.seriesName]
            const tag = k.tag ? get(rows[p.dataIndex], k.tag) : null
            const name = tag != null ? `${p.seriesName} (${tag})` : p.seriesName
            return `<div class="row"><span class="key">${swatchSvg(k.color, k.kind)}${esc(name)}</span><span class="val">${esc(props.format(Number(p.value[1]), k.key))}</span></div>`
          }).join('')
          return `<div class="tt">${head}${body}</div>`
        },
      },
      dataZoom: [
        // Ctrl/⌘ + wheel or a pinch zooms; plain wheel keeps scrolling the page.
        { type: 'inside', xAxisIndex: 0, filterMode: 'none', zoomOnMouseWheel: 'ctrl', moveOnMouseMove: false, moveOnMouseWheel: false, preventDefaultMouseMove: false, minValueSpan: 3 * 3.6e6 },
        {
          type: 'slider', show: brushable, xAxisIndex: 0, filterMode: 'none', height: mobile ? 30 : 26, bottom: 4,
          left: mobile ? 52 : 70, right: mobile ? 16 : 22,
          borderColor: t.grid, backgroundColor: 'transparent', fillerColor: t.dark ? 'rgba(255,255,255,0.06)' : 'rgba(0,0,0,0.05)',
          showDetail: false, brushSelect: false, minValueSpan: 3 * 3.6e6,
          dataBackground: { lineStyle: { color: t.ink2, opacity: 0.5, width: 1 }, areaStyle: { color: t.ink2, opacity: 0.08 } },
          selectedDataBackground: { lineStyle: { color: t.ink2, opacity: 0.9, width: 1 }, areaStyle: { color: t.ink2, opacity: 0.18 } },
          handleIcon: 'path://M-3,-9h6a3,3 0 0 1 3,3v12a3,3 0 0 1 -3,3h-6a3,3 0 0 1 -3,-3v-12a3,3 0 0 1 3,-3z',
          handleSize: '90%', handleStyle: { color: t.panel, borderColor: t.ink2, borderWidth: 1.2 },
          moveHandleSize: 0, emphasis: { handleStyle: { borderColor: t.ink } },
        },
      ],
      series,
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows, visibleKey, t, mobile, brushable, daily, props.stacked, props.zeroLine, props.refLines, props.yTicks, props.yDomain, props.now, props.marks, full])

  useEffect(() => {
    const c = chart.current
    if (!c) return
    c.setOption(option, { replaceMerge: ['series'] })
  }, [option])

  // Resize after height changes (full screen, phone rotation).
  useEffect(() => { chart.current?.resize() }, [height])

  // Events: zoom state, hover sync, drag-to-zoom, double-click reset.
  useEffect(() => {
    const c = chart.current
    if (!c) return
    const readZoom = () => {
      const dz = (c.getOption() as { dataZoom?: { start: number; end: number }[] }).dataZoom?.[0]
      if (!dz || (dz.start <= 0.01 && dz.end >= 99.99)) setZoom(null)
      else setZoom([x0 + (dz.start / 100) * (x1 - x0), x0 + (dz.end / 100) * (x1 - x0)])
    }
    const onPointer = (e: { axesInfo?: { value: number }[] }) => {
      const v = e.axesInfo?.[0]?.value
      if (typeof v === 'number') setHovered({ t: v, source: id })
    }
    const out = () => setHovered(null)
    c.on('datazoom', readZoom)
    c.on('updateAxisPointer', onPointer as never)
    c.on('globalout', out)

    const zr = c.getZr()
    let start: number | null = null
    const inGrid = (x: number, y: number) => c.containPixel('grid', [x, y])
    const draw = (a: number, b: number) => {
      // Shade from the plot top down to the x axis (above the slider).
      const top = 10
      const bottom = c.getHeight() - (brushable ? 80 : 34)
      c.setOption({ graphic: [{ id: 'sel', type: 'rect', silent: true, z: 100, shape: { x: Math.min(a, b), y: top, width: Math.abs(b - a), height: bottom - top }, style: { fill: t.ink2, opacity: 0.14 } }] })
    }
    const clear = () => c.setOption({ graphic: [{ id: 'sel', $action: 'remove' }] })
    const down = (e: { offsetX: number; offsetY: number; event: MouseEvent }) => {
      if ((e.event as PointerEvent).pointerType === 'touch' || e.event.button !== 0) return
      if (inGrid(e.offsetX, e.offsetY)) start = e.offsetX
    }
    const move = (e: { offsetX: number }) => { if (start != null) draw(start, e.offsetX) }
    const up = (e: { offsetX: number }) => {
      if (start == null) return
      const a = Math.min(start, e.offsetX)
      const b = Math.max(start, e.offsetX)
      start = null
      clear()
      if (b - a < 8) return
      const va = Number(c.convertFromPixel({ xAxisIndex: 0 }, a))
      const vb = Number(c.convertFromPixel({ xAxisIndex: 0 }, b))
      c.dispatchAction({ type: 'dataZoom', dataZoomIndex: 0, startValue: va, endValue: vb })
    }
    const dbl = () => c.dispatchAction({ type: 'dataZoom', dataZoomIndex: 0, start: 0, end: 100 })
    zr.on('mousedown', down as never)
    zr.on('mousemove', move as never)
    zr.on('mouseup', up as never)
    zr.on('globalout', () => { if (start != null) { start = null; clear() } })
    zr.on('dblclick', dbl)
    return () => {
      c.off('datazoom', readZoom)
      c.off('updateAxisPointer')
      c.off('globalout', out)
      zr.off('mousedown')
      zr.off('mousemove')
      zr.off('mouseup')
      zr.off('globalout')
      zr.off('dblclick')
    }
  }, [id, x0, x1, t, brushable])

  // Draw other charts' hovered hour as a guide line (a cheap partial update).
  useEffect(() => {
    const g = hovered && hovered.source !== id && hovered.t >= x0 && hovered.t <= x1 ? hovered.t : null
    chart.current?.setOption({
      series: [{ id: '__guide', markLine: { data: g == null ? [] : [{ xAxis: g, lineStyle: { color: t.ink2, opacity: 0.55, type: 'solid' }, label: { show: false } }] } }],
    })
  }, [hovered, id, x0, x1, t])

  // Full screen: Esc closes, page doesn't scroll behind it.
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

  const resetZoom = () => chart.current?.dispatchAction({ type: 'dataZoom', dataZoomIndex: 0, start: 0, end: 100 })
  const toggle = (key: string) =>
    setHidden((h) => {
      const n = new Set(h)
      if (n.has(key)) n.delete(key)
      else n.add(key)
      return n
    })
  const csvRows = zoom ? rows.filter((r) => r.__x >= zoom[0] && r.__x <= zoom[1]) : rows

  return (
    <div className={`chart ${full ? 'full' : ''}`} role={full ? 'dialog' : undefined} aria-modal={full || undefined}>
      <div className="chart-top">
        <Legend items={shown.map((s) => ({ key: s.key, name: s.name, color: s.color, kind: kindOf(s) }))}
          hidden={hidden} onToggle={shown.length > 1 ? toggle : undefined} />
        <div className="chart-tools">
          {zoom
            ? <button type="button" className="tool" onClick={resetZoom}>Reset zoom</button>
            : !mobile && <span className="tool-hint">Drag to zoom</span>}
          <button type="button" className="tool" onClick={() => setFull(!full)}
            title={full ? 'Close full screen (Esc)' : 'Open this chart full screen'}>
            {full ? 'Close' : 'Expand'}
          </button>
          <button type="button" className="tool" title="Download this chart's data as CSV"
            onClick={() => downloadCsv(csvRows, shown, props.csvName ?? 'chart')}>
            CSV
          </button>
        </div>
      </div>
      <div ref={el} className="echart" style={{ height: height + (brushable ? 44 : 0) }}
        role="img" aria-label={`Chart: ${shown.map((s) => s.name).join(', ')}`} />
      {props.footer}
    </div>
  )
}
