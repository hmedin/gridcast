import { useMemo } from 'react'
import { useUrlState } from '../urlState'
import { BASIS_LABEL, TARGETS, TARGET_LABEL, qs, useApi, type Basis, type ErcotErrors as EE, type Target } from '../api'
import { axisMW, fmtLongDay, fmtNum } from '../format'
import { Heatmap } from './charts'
import { BarsChart } from './BarsChart'
import { Kpi, Loadable, Panel, Rich, ShowMore, Toggle } from './ui'

const signed = (v: number) => `${v >= 0 ? '+' : '−'}${fmtNum(Math.abs(v))} MW`
const CT = 'America/Chicago'
const dayKey = new Intl.DateTimeFormat('en-CA', { timeZone: CT, year: 'numeric', month: '2-digit', day: '2-digit' })
const hourOf = new Intl.DateTimeFormat('en-US', { timeZone: CT, hour: 'numeric', hourCycle: 'h23' })
const dayLabel = new Intl.DateTimeFormat('en-US', { timeZone: CT, month: 'short', day: 'numeric' })

/** Hourly errors -> one row per Central-time day, 24 hour-of-day cells. On the
 * fall-back day the repeated hour is averaged; on spring-forward one cell is empty. */
function toGrid(rows: { hour: string; err: number | null }[]) {
  const days = new Map<string, { label: string; sum: number[]; n: number[] }>()
  for (const r of rows) {
    if (r.err == null) continue
    const t = new Date(r.hour)
    const k = dayKey.format(t)
    const h = Number(hourOf.format(t)) % 24
    if (!days.has(k)) days.set(k, { label: dayLabel.format(t), sum: Array(24).fill(0), n: Array(24).fill(0) })
    const d = days.get(k)!
    d.sum[h] += r.err
    d.n[h] += 1
  }
  return [...days.entries()]
    .sort(([a], [b]) => (a < b ? 1 : -1))
    .map(([day, d]) => ({ day, label: d.label, cells: d.sum.map((s, i) => (d.n[i] ? s / d.n[i] : null)) }))
}

export function ErcotErrors() {
  const [target, setTarget] = useUrlState<Target>('misses', 'solar', TARGETS)
  const [basisPick, setBasis] = useUrlState<Basis>('misses_basis', 'output', ['output', 'potential'] as const)
  const basis: Basis = target === 'load' ? 'output' : basisPick
  const { data, loading, error } = useApi<EE>(`/api/ercot-errors?${qs({ target, days: 30, basis })}`)
  const why = useApi<{ days: { day: string; text: string }[] }>(`/api/explain?${qs({ target, days: 7 })}`)
  const grid = useMemo(() => (data ? toGrid(data.rows) : []), [data])
  const worst = data?.by_hour.length ? data.by_hour.reduce((a, b) => (b.mae > a.mae ? b : a)) : null
  return (
    <Panel id="ercot-errors" title="Where ERCOT's forecast misses" desc="Its day-ahead forecast minus what happened, last 30 days."
      info={<>
        <p>Red means ERCOT expected more than showed up; blue means less. Patterns here are where an independent forecast has the most room to win.</p>
        {target !== 'load' && <p>With <b>Delivered output</b>, much of the red is curtailment rather than a forecasting mistake: ERCOT forecasts what the {target} fleet could produce, but delivered output is after cutbacks. <b>Could have produced</b> compares with the larger of delivered output and ERCOT's high sustained limit each hour.</p>}
        <p>"Why it missed" ties each day's biggest miss to the weather: the observed temperature (NWS stations) against the HRRR forecast available at 10 AM the day before, or for solar and wind, how much of the gap was curtailment.</p>
      </>}>
      <div className="controls">
        <Toggle label="Target" options={TARGETS} value={target} onChange={setTarget} format={(v) => TARGET_LABEL[v]} />
        {target !== 'load' && (
          <Toggle label="Compare with" options={['output', 'potential'] as const} value={basis} onChange={setBasis} format={(v) => BASIS_LABEL[v]} />
        )}
      </div>
      <Loadable loading={loading} error={error} empty={!data?.rows.length} height={420}>
        {data && (
          <>
            <div className="kpis three">
              <Kpi label="Average miss" value={`${fmtNum(data.mae_mw)} MW`} sub="per hour" />
              <Kpi label="Bias" value={data.bias_mw != null ? signed(data.bias_mw) : 'n/a'}
                sub={data.bias_mw == null ? undefined : data.bias_mw >= 0 ? 'runs high on average' : 'runs low on average'} />
              <Kpi label="Hardest hour" value={worst ? worst.label : 'n/a'} sub={worst ? `off by ${fmtNum(worst.mae)} MW on average` : undefined} />
            </div>
            <div className="split">
              <div>
                <h3 className="sub">Every hour, last 30 days</h3>
                <Heatmap rows={grid} format={signed} posLabel="Forecast too high" negLabel="Too low" />
              </div>
              <div>
                <h3 className="sub">Why it missed, recent days</h3>
                {why.data && why.data.days.length > 0 ? (
                  <ShowMore className="why" items={why.data.days} n={3}
                    render={(d) => <li key={d.day}><span className="why-day">{fmtLongDay(d.day)}</span><Rich text={d.text} /></li>} />
                ) : (
                  <div className="empty">No complete days yet.</div>
                )}
                <h3 className="sub">Bias by hour of day (+ = too high)</h3>
                <BarsChart data={data.by_hour} x="label" y="bias" name="Forecast minus actual" zeroLine
                  format={signed} yFormat={axisMW} height={190} />
              </div>
            </div>
          </>
        )}
      </Loadable>
    </Panel>
  )
}
