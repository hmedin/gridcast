import { TARGET_LABEL, qs, useApi, type DailyError, type ScoreEntry, type Scorecard as SC, type Target } from '../api'
import { fmtMW, fmtPct } from '../format'
import { useChartTheme } from '../theme'
import { Sparkline } from './charts'
import { Loadable } from './ui'

const fmt = (e: ScoreEntry, v: number | null) => (e.unit === '%' ? fmtPct(v) : fmtMW(v))

function Tile({ e }: { e: ScoreEntry }) {
  const t = useChartTheme()
  const err = useApi<DailyError>(`/api/daily-error?${qs({ target: e.target, days: 30 })}`)
  const live = e.gridcast != null
  const values = err.data?.rows.map((r) => r.ercot) ?? []
  return (
    <div className={`score ${e.verdict ?? ''}`}>
      <div className="score-top">
        <span className="score-target">{TARGET_LABEL[e.target as Target]}</span>
        {e.verdict === 'win' || e.verdict === 'lose' ? (
          <span className={`verdict ${e.verdict}`}>{e.verdict === 'win' ? '✓ gridcast ahead' : '✕ ERCOT ahead'}</span>
        ) : e.verdict === 'incomplete' ? (
          <span className="score-metric">{e.gridcast_days} of 30 days scored</span>
        ) : (
          <span className="score-metric">{e.metric}, 30 days</span>
        )}
      </div>
      <div className="score-nums">
        <div>
          <div className="score-k">ERCOT day-ahead</div>
          <div className="score-v">{fmt(e, e.ercot)}</div>
        </div>
        <div className="score-vs" aria-hidden>vs</div>
        <div>
          <div className="score-k">gridcast</div>
          <div className={`score-v ${live ? 'ours' : 'pending'}`}>{live ? fmt(e, e.gridcast) : 'soon'}</div>
        </div>
      </div>
      <Sparkline values={values} color={t.ercot} label={`ERCOT daily ${e.metric}, last 30 days`} />
      <div className="score-foot">
        {live ? <>Same {e.gridcast_days} days, same hours</> : <>ERCOT's daily {e.metric}, last 30 days</>}
        {e.missed_days > 0 && <> · {e.missed_days} missed day{e.missed_days > 1 ? 's' : ''} (counts as a loss)</>}
        {e.potential && (
          <>
            {' '}· vs could-have-produced: ERCOT {fmt(e, e.potential.ercot)}
            {live && <>, gridcast {fmt(e, e.potential.gridcast)}</>}
          </>
        )}
      </div>
    </div>
  )
}

export function Scorecard() {
  const { data, loading, error } = useApi<SC>('/api/scorecard')
  const live = data?.targets.some((e) => e.gridcast != null)
  return (
    <section className="panel hero-score" id="scorecard" aria-labelledby="scorecard-h">
      <div className="panel-head">
        <div>
          <h2 id="scorecard-h">Scorecard: gridcast vs ERCOT</h2>
          <p className="desc">
            Average forecast error over the last 30 days, on the same days and hours for both. Lower is better.
            Solar and wind count as a win only if gridcast is ahead on delivered output and on what plants could
            have produced (so curtailment ERCOT didn't forecast can't hand us a win). A missed day counts as a loss.
          </p>
        </div>
      </div>
      {!live && !loading && (
        <div className="banner">
          <b>Live gridcast forecasts haven't started yet.</b> Until they do, these tiles show ERCOT's own day-ahead
          error: the number gridcast has to beat.
        </div>
      )}
      <Loadable loading={loading} error={error} height={200}>
        <div className="scores">{data?.targets.map((e) => <Tile key={e.target} e={e} />)}</div>
      </Loadable>
    </section>
  )
}
