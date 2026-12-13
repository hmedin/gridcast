import { useState } from 'react'
import { TARGETS, TARGET_LABEL, qs, useApi, type DailyError, type ScoreEntry, type Scorecard as SC, type Target } from '../api'
import { fmtLongDay, fmtMW, fmtPct, fmtShortDay } from '../format'
import { LinesChart } from './charts'
import { Loadable, Segmented, Stat } from './ui'

const fmt = (e: ScoreEntry, v: number | null) => (e.unit === '%' ? fmtPct(v) : fmtMW(v))

function ScoreCard({ e }: { e: ScoreEntry }) {
  return (
    <div className="card">
      <h3>{TARGET_LABEL[e.target]}</h3>
      <Stat label={`ERCOT day-ahead ${e.metric}`} value={fmt(e, e.ercot)}
        title={`Average daily error over ${e.ercot_days} days with complete actuals`} />
      <Stat
        label={`gridcast ${e.metric}`}
        small={e.gridcast == null}
        value={
          e.gridcast == null ? (
            <span className="muted">not live yet</span>
          ) : (
            <>
              {fmt(e, e.gridcast)}
              <span className={`verdict ${e.verdict}`}>{e.verdict === 'win' ? '✓ WIN' : '✕ LOSE'}</span>
            </>
          )
        }
      />
    </div>
  )
}

export function Scorecard() {
  const sc = useApi<SC>('/api/scorecard')
  const [target, setTarget] = useState<Target>('load')
  const err = useApi<DailyError>(`/api/daily-error?${qs({ target, days: 90 })}`)
  const pct = target === 'load'
  return (
    <section>
      <h2>Scorecard: rolling 30 days</h2>
      <p className="sub">Average daily error. Lower is better; we win a target when ours is at or below ERCOT's.</p>
      <Loadable loading={sc.loading} error={sc.error}>
        <div className="grid-3">{sc.data?.targets.map((e) => <ScoreCard key={e.target} e={e} />)}</div>
      </Loadable>
      <div className="card" style={{ marginTop: 16 }}>
        <div className="controls">
          <Segmented label="Daily error for" options={TARGETS} value={target} onChange={setTarget} format={(t) => TARGET_LABEL[t]} />
        </div>
        <Loadable loading={err.loading} error={err.error} empty={!err.data?.rows.length} emptyText="No ERCOT day-ahead history yet.">
          <LinesChart
            data={err.data?.rows ?? []}
            x="day"
            xFormat={fmtShortDay}
            series={[
              { key: 'ercot', name: 'ERCOT day-ahead', slot: 1 },
              { key: 'gridcast', name: 'gridcast', slot: 2 },
            ]}
            format={(v) => (pct ? fmtPct(v) : fmtMW(v))}
            yLabel={pct ? 'MAPE (%)' : 'MAE (MW)'}
          />
          <p className="note">
            Daily {pct ? 'MAPE' : 'MAE'}, last 90 days
            {err.data?.rows.length ? ` (${fmtLongDay(err.data.rows[0].day)} onward)` : ''}. Our line appears once the
            model issues live forecasts.
          </p>
        </Loadable>
      </div>
    </section>
  )
}
