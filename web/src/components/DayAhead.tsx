import { useUrlState } from '../urlState'
import { BASIS_LABEL, TARGETS, TARGET_LABEL, qs, useApi, type Basis, type DailyError, type ForecastRange, type Target } from '../api'
import { axisGW, axisMW, fmtGW, fmtMW, fmtPct } from '../format'
import type { ForecastRange as FR } from '../api'
import { useChartTheme } from '../theme'
import { TimeChart } from './TimeChart'
import { Loadable, Panel, Toggle } from './ui'

const RANGES = [2, 7, 30] as const
const RANGE_LABEL = { 2: 'Today + tomorrow', 7: '7 days', 30: '30 days' } as const
const COMPARE = ['none', 'day', 'week'] as const
type Compare = (typeof COMPARE)[number]
const COMPARE_LABEL = { none: 'Nothing', day: 'Day before', week: 'Week before' } as const
const COMPARE_DAYS = { none: 0, day: 1, week: 7 } as const

/** Add ``earlier``: the actual from 1 or 7 days before each hour, and trim the extra
 * days that were fetched only to supply it. */
function withEarlier(data: FR, days: number, back: number): FR['rows'] {
  const rows = data.rows
  if (!back || !rows.length) return rows
  const byT = new Map(rows.map((r) => [Date.parse(r.hour), r.actual]))
  const last = Date.parse(rows[rows.length - 1].hour)
  const cutoff = last - (days * 24 - 1) * 3.6e6
  return rows
    .filter((r) => Date.parse(r.hour) >= cutoff)
    .map((r) => ({ ...r, earlier: byT.get(Date.parse(r.hour) - back * 24 * 3.6e6) ?? null }))
}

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

const dayFmt = new Intl.DateTimeFormat('en-US', { timeZone: 'America/Chicago', weekday: 'short', month: 'short', day: 'numeric' })
const lockFmt = new Intl.DateTimeFormat('en-US', { timeZone: 'America/Chicago', weekday: 'short', hour: 'numeric', minute: '2-digit' })

/** Which model locked each of the last two forecast days in view, and when. */
function LockedBy({ rows }: { rows: FR['rows'] }) {
  const byDay = new Map<string, { version: string; issued: string }>()
  for (const r of rows) {
    if (r.gridcast_version && r.gridcast_issued) {
      byDay.set(dayFmt.format(new Date(r.hour)), { version: r.gridcast_version, issued: r.gridcast_issued })
    }
  }
  const last = [...byDay.entries()].slice(-2)
  if (!last.length) return null
  return (
    <p className="chart-note">
      gridcast forecasts:{' '}
      {last.map(([day, v], i) => (
        <span key={day}>{i > 0 && ' · '}{day}: {v.version}, locked {lockFmt.format(new Date(v.issued))} CT</span>
      ))}
    </p>
  )
}

export function DayAhead() {
  const t = useChartTheme()
  const [target, setTarget] = useUrlState<Target>('target', 'load', TARGETS)
  const [days, setDays] = useUrlState<(typeof RANGES)[number]>('range', 7, RANGES)
  const [basisPick, setBasis] = useUrlState<Basis>('basis', 'output', ['output', 'potential'] as const)
  const basis: Basis = target === 'load' ? 'output' : basisPick
  const [comparePick, setCompare] = useUrlState<Compare>('compare', 'none', COMPARE)
  const compare: Compare = days > 7 ? 'none' : comparePick
  const back = COMPARE_DAYS[compare]
  const fr = useApi<ForecastRange>(`/api/forecast-range?${qs({ target, days: days + back })}`)
  const rows = fr.data ? withEarlier(fr.data, days, back) : []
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
        {days <= 7 && (
          <Toggle label="Compare with" options={COMPARE} value={compare} onChange={setCompare} format={(v) => COMPARE_LABEL[v]} />
        )}
        {target !== 'load' && (
          <Toggle label="Grade against" options={['output', 'potential'] as const} value={basis} onChange={setBasis} format={(v) => BASIS_LABEL[v]} />
        )}
      </div>
      <Loadable loading={fr.loading} error={fr.error} empty={!fr.data?.rows.some((r) => r.actual != null || r.preliminary != null || r.ercot != null)} height={300}>
        {fr.data && (
          <TimeChart data={rows} x="hour" now={fr.data.now} height={300} format={(v) => fmtGW(v, 2)} yFormat={axisGW}
            marks={annotations({ ...fr.data, rows }, days)} csvName={`forecast-${target}-${days}d`}
            series={[
              { key: 'actual', name: target === 'load' ? 'Actual' : 'Delivered', color: t.ink, kind: 'line', width: 2 },
              { key: 'preliminary', name: 'Preliminary (live 5-min)', color: t.ink, kind: 'dot', width: 2.5 },
              ...(target !== 'load'
                ? [{ key: 'potential', name: 'Could have produced', color: t.ink2, kind: 'dash' as const, width: 1.5 }]
                : []),
              ...(back
                ? [{ key: 'earlier', name: `Actual, ${compare === 'day' ? 'day' : 'week'} before`, color: t.bar, kind: 'dash' as const, width: 1.5 }]
                : []),
              { key: 'ercot', name: 'ERCOT day-ahead', color: t.ercot, kind: 'dash', width: 2 },
              { key: 'gridcast', name: 'gridcast', color: t.gridcast, kind: 'line', width: 2.5, tag: 'gridcast_version' },
            ]} />
        )}
      </Loadable>
      {fr.data && <LockedBy rows={rows} />}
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
