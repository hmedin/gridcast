import { useUrlState } from '../urlState'
import { BASIS_LABEL, TARGETS, TARGET_LABEL, qs, useApi, type Basis, type DailyError, type ForecastRange, type Target } from '../api'
import { axisGW, axisMW, fmtGW, fmtMW, fmtPct } from '../format'
import type { ForecastRange as FR } from '../api'
import { useChartTheme } from '../theme'
import { TimeChart } from './charts'
import { Loadable, Panel, Toggle } from './ui'

const RANGES = [2, 7, 30] as const
const RANGE_LABEL = { 2: 'Today + tomorrow', 7: '7 days', 30: '30 days' } as const

const hourFmt = new Intl.DateTimeFormat('en-US', { timeZone: 'America/Chicago', hour: 'numeric', weekday: 'short' })

/** Mark the highest actual hour and ERCOT's biggest miss in view (skipped on 30 days:
 * too many hours for two dots to mean much). */
function annotations(data: FR, days: number): { x: string; y: number; label: string }[] {
  if (days > 7) return []
  const marks: { x: string; y: number; label: string }[] = []
  let peak: FR['rows'][number] | null = null
  let miss: FR['rows'][number] | null = null
  for (const r of data.rows) {
    if (r.actual == null) continue
    if (!peak || r.actual > (peak.actual as number)) peak = r
    if (r.ercot != null && (!miss || Math.abs(r.ercot - r.actual) > Math.abs((miss.ercot as number) - (miss.actual as number)))) miss = r
  }
  if (peak && peak.actual != null) marks.push({ x: peak.hour, y: peak.actual, label: `Peak ${fmtGW(peak.actual)}` })
  if (miss && miss.actual != null && miss.ercot != null && miss.hour !== peak?.hour) {
    const d = miss.ercot - miss.actual
    marks.push({ x: miss.hour, y: miss.actual, label: `ERCOT ${d > 0 ? '+' : '−'}${fmtGW(Math.abs(d))} · ${hourFmt.format(new Date(miss.hour))}` })
  }
  return marks
}

export function DayAhead() {
  const t = useChartTheme()
  const [target, setTarget] = useUrlState<Target>('target', 'load', TARGETS)
  const [days, setDays] = useUrlState<(typeof RANGES)[number]>('range', 7, RANGES)
  const [basisPick, setBasis] = useUrlState<Basis>('basis', 'output', ['output', 'potential'] as const)
  const basis: Basis = target === 'load' ? 'output' : basisPick
  const fr = useApi<ForecastRange>(`/api/forecast-range?${qs({ target, days })}`)
  const err = useApi<DailyError>(`/api/daily-error?${qs({ target, days: 90, basis })}`)
  const pct = target === 'load'
  return (
    <Panel id="forecast" title="Day-ahead forecast vs what happened" desc="Hour by hour, for the target you pick."
      info={<>
        <p>Every morning at 10:00 CT gridcast locks a forecast for the next day, hour by hour, from weather forecasts and recent history. Each one is graded against what happened and against ERCOT's own day-ahead forecast, published at the same time. gridcast wins a target when its rolling 30-day error is at or below ERCOT's. Locked forecasts are never edited.</p>
        <p>Solar and wind are scored two ways. <b>Delivered output</b> is what plants generated; <b>could have produced</b> adds back curtailment (the larger of output and ERCOT's high sustained limit). ERCOT forecasts potential output, so the second is the fairer test of its forecast.</p>
      </>}>
      <div className="controls">
        <Toggle label="Target" options={TARGETS} value={target} onChange={setTarget} format={(v) => TARGET_LABEL[v]} />
        <Toggle label="Range" options={RANGES} value={days} onChange={setDays} format={(v) => RANGE_LABEL[v]} />
        {target !== 'load' && (
          <Toggle label="Grade against" options={['output', 'potential'] as const} value={basis} onChange={setBasis} format={(v) => BASIS_LABEL[v]} />
        )}
      </div>
      <Loadable loading={fr.loading} error={fr.error} empty={!fr.data?.rows.some((r) => r.actual != null || r.ercot != null)} height={300}>
        {fr.data && (
          <TimeChart data={fr.data.rows} x="hour" now={fr.data.now} height={300} format={(v) => fmtGW(v, 2)} yFormat={axisGW}
            marks={annotations(fr.data, days)} csvName={`forecast-${target}-${days}d`}
            series={[
              { key: 'actual', name: target === 'load' ? 'Actual' : 'Delivered', color: t.ink, kind: 'line', width: 2 },
              ...(target !== 'load'
                ? [{ key: 'potential', name: 'Could have produced', color: t.ink2, kind: 'dash' as const, width: 1.5 }]
                : []),
              { key: 'ercot', name: 'ERCOT day-ahead', color: t.ercot, kind: 'dash', width: 2 },
              { key: 'gridcast', name: 'gridcast', color: t.gridcast, kind: 'line', width: 2.5 },
            ]} />
        )}
      </Loadable>
      <h3 className="sub">Daily error, last 90 days</h3>
      <Loadable loading={err.loading} error={err.error} empty={!err.data?.rows.length} height={190}>
        {err.data && (
          <TimeChart data={err.data.rows.map((r) => ({ ...r, day: `${r.day}T12:00:00-06:00` }))} x="day" height={190}
            format={(v) => (pct ? fmtPct(v) : fmtMW(v))} yFormat={(v) => (pct ? `${v}%` : axisMW(v))}
            yDomain={[0, 'auto']}
            series={[
              { key: 'ercot', name: `ERCOT ${pct ? 'MAPE' : 'MAE'}`, color: t.ercot, kind: 'line' },
              { key: 'gridcast', name: `gridcast ${pct ? 'MAPE' : 'MAE'}`, color: t.gridcast, kind: 'line' },
            ]} />
        )}
      </Loadable>
    </Panel>
  )
}
