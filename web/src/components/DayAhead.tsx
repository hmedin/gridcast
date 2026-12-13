import { useState } from 'react'
import { TARGETS, TARGET_LABEL, qs, useApi, type DailyError, type ForecastRange, type ScoreEntry, type Scorecard, type Target } from '../api'
import { fmtMW, fmtNum, fmtPct } from '../format'
import { useChartTheme } from '../theme'
import { TimeChart } from './charts'
import { Kpi, Loadable, Panel, Toggle } from './ui'

const RANGES = [2, 7, 30] as const
const RANGE_LABEL = { 2: 'Today + tomorrow', 7: '7 days', 30: '30 days' } as const
const fmtScore = (e: ScoreEntry, v: number | null) => (e.unit === '%' ? fmtPct(v) : fmtMW(v))

function ScoreTile({ e }: { e: ScoreEntry }) {
  return (
    <Kpi
      label={`${TARGET_LABEL[e.target]} · ${e.metric}, 30 days`}
      value={
        <>
          {fmtScore(e, e.ercot)}
          {e.verdict && <span className={`verdict ${e.verdict}`}>{e.verdict === 'win' ? '✓ WIN' : '✕ LOSE'}</span>}
        </>
      }
      sub={e.gridcast == null ? <>ERCOT day-ahead · gridcast: not live yet</> : <>ERCOT day-ahead · gridcast {fmtScore(e, e.gridcast)}</>}
    />
  )
}

export function DayAhead() {
  const t = useChartTheme()
  const [target, setTarget] = useState<Target>('load')
  const [days, setDays] = useState<(typeof RANGES)[number]>(7)
  const sc = useApi<Scorecard>('/api/scorecard')
  const fr = useApi<ForecastRange>(`/api/forecast-range?${qs({ target, days })}`)
  const err = useApi<DailyError>(`/api/daily-error?${qs({ target, days: 90 })}`)
  const pct = target === 'load'
  return (
    <Panel id="forecast" title="Day-ahead forecast"
      desc={<>Every morning at 10:00 CT gridcast locks a forecast for the next day, hour by hour, from weather forecasts and recent history. Each one is graded against what happened and against ERCOT's own day-ahead forecast.</>}>
      <Loadable loading={sc.loading} error={sc.error}>
        <div className="kpis three">{sc.data?.targets.map((e) => <ScoreTile key={e.target} e={e} />)}</div>
      </Loadable>
      <div className="controls">
        <Toggle label="Target" options={TARGETS} value={target} onChange={setTarget} format={(v) => TARGET_LABEL[v]} />
        <Toggle label="Range" options={RANGES} value={days} onChange={setDays} format={(v) => RANGE_LABEL[v]} />
      </div>
      <Loadable loading={fr.loading} error={fr.error} empty={!fr.data?.rows.some((r) => r.actual != null || r.ercot != null)} height={290}>
        {fr.data && (
          <TimeChart data={fr.data.rows} x="hour" now={fr.data.now} format={(v) => `${fmtNum(v)} MW`}
            series={[
              { key: 'actual', name: 'Actual', color: t.ink, kind: 'line', width: 2 },
              { key: 'ercot', name: 'ERCOT day-ahead', color: t.ercot, kind: 'dash', width: 2 },
              { key: 'gridcast', name: 'gridcast', color: t.gridcast, kind: 'line', width: 2 },
            ]} />
        )}
      </Loadable>
      <h3 style={{ marginTop: 20 }}>Daily error, last 90 days</h3>
      <Loadable loading={err.loading} error={err.error} empty={!err.data?.rows.length} height={200}>
        {err.data && (
          <TimeChart data={err.data.rows.map((r) => ({ ...r, day: `${r.day}T12:00:00-06:00` }))} x="day" height={200}
            format={(v) => (pct ? fmtPct(v) : fmtMW(v))} yFormat={(v) => (pct ? `${v}%` : `${(v / 1000).toFixed(1)}k`)}
            series={[
              { key: 'ercot', name: `ERCOT day-ahead ${pct ? 'MAPE' : 'MAE'}`, color: t.ercot, kind: 'line' },
              { key: 'gridcast', name: `gridcast ${pct ? 'MAPE' : 'MAE'}`, color: t.gridcast, kind: 'line' },
            ]} />
        )}
      </Loadable>
      <p className="note">Lower is better. gridcast wins a target when its rolling 30-day error is at or below ERCOT's. Our line appears once the model issues live forecasts.</p>
    </Panel>
  )
}
