import { useState } from 'react'
import { BASIS_LABEL, TARGETS, TARGET_LABEL, qs, useApi, type Basis, type DailyError, type ForecastRange, type ScoreEntry, type Scorecard, type Target } from '../api'
import { fmtMW, fmtNum, fmtPct } from '../format'
import { useChartTheme } from '../theme'
import { TimeChart } from './charts'
import { Kpi, Loadable, Panel, Toggle } from './ui'

const RANGES = [2, 7, 30] as const
const RANGE_LABEL = { 2: 'Today + tomorrow', 7: '7 days', 30: '30 days' } as const
const fmtScore = (e: ScoreEntry, v: number | null) => (e.unit === '%' ? fmtPct(v) : fmtMW(v))

function ScoreTile({ e }: { e: ScoreEntry }) {
  const ours = (w: { gridcast: number | null }) => (w.gridcast == null ? 'gridcast: not live yet' : `gridcast ${fmtScore(e, w.gridcast)}`)
  return (
    <Kpi
      label={`${TARGET_LABEL[e.target]} · ${e.metric}, 30 days`}
      value={
        <>
          {fmtScore(e, e.ercot)}
          {e.verdict && <span className={`verdict ${e.verdict}`}>{e.verdict === 'win' ? '✓ WIN' : '✕ LOSE'}</span>}
        </>
      }
      sub={
        <>
          ERCOT day-ahead · {ours(e)}
          {e.potential && (
            <>
              <br />
              vs could-have-produced: ERCOT {fmtScore(e, e.potential.ercot)} · {ours(e.potential)}
              {e.potential.verdict && <span className={`verdict ${e.potential.verdict}`}>{e.potential.verdict === 'win' ? '✓' : '✕'}</span>}
            </>
          )}
        </>
      }
    />
  )
}

export function DayAhead() {
  const t = useChartTheme()
  const [target, setTarget] = useState<Target>('load')
  const [days, setDays] = useState<(typeof RANGES)[number]>(7)
  const [basisPick, setBasis] = useState<Basis>('output')
  const basis: Basis = target === 'load' ? 'output' : basisPick
  const sc = useApi<Scorecard>('/api/scorecard')
  const fr = useApi<ForecastRange>(`/api/forecast-range?${qs({ target, days })}`)
  const err = useApi<DailyError>(`/api/daily-error?${qs({ target, days: 90, basis })}`)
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
        {target !== 'load' && (
          <Toggle label="Grade against" options={['output', 'potential'] as const} value={basis} onChange={setBasis} format={(v) => BASIS_LABEL[v]} />
        )}
      </div>
      <Loadable loading={fr.loading} error={fr.error} empty={!fr.data?.rows.some((r) => r.actual != null || r.ercot != null)} height={290}>
        {fr.data && (
          <TimeChart data={fr.data.rows} x="hour" now={fr.data.now} format={(v) => `${fmtNum(v)} MW`}
            series={[
              { key: 'actual', name: target === 'load' ? 'Actual' : 'Delivered', color: t.ink, kind: 'line', width: 2 },
              ...(target !== 'load'
                ? [{ key: 'potential', name: 'Could have produced (HSL)', color: t.ink2, kind: 'dash' as const, width: 1.5 }]
                : []),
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
      {target !== 'load' && (
        <p className="note">
          Solar and wind are scored two ways. <b>Delivered output</b> is what plants generated; <b>could have produced</b> adds
          back curtailment (the larger of output and ERCOT's high sustained limit). ERCOT forecasts potential, so the second is
          the fairer test of its forecast; the toggle switches the daily error chart.
        </p>
      )}
      <p className="note">Lower is better. gridcast wins a target when its rolling 30-day error is at or below ERCOT's. Our line appears once the model issues live forecasts.</p>
    </Panel>
  )
}
