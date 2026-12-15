import { TARGET_LABEL, useApi, type LiveRecord, type ScoreEntry, type Scorecard as SC, type Target } from '../api'
import { fmtLongDay, fmtMW, fmtPct } from '../format'
import { Loadable } from './ui'

const fmt = (e: ScoreEntry, v: number | null) => (e.unit === '%' ? fmtPct(v) : fmtMW(v))

function Tile({ e }: { e: ScoreEntry }) {
  const live = e.gridcast != null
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
      <div className="score-foot">
        {live ? <>Same {e.gridcast_days} days, same hours</> : <>ERCOT's {e.metric}, last 30 days</>}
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
  const rec = useApi<LiveRecord>('/api/live-record?target=load')
  const first = rec.data?.first_day
  return (
    <section className="panel hero-score" id="scorecard" aria-labelledby="scorecard-h">
      <div className="panel-head">
        <div>
          <h2 id="scorecard-h">Scorecard: gridcast vs ERCOT</h2>
          <p className="desc">
            Average error over the last 30 days, same days and hours for both; lower is better. A verdict needs 28
            scored days, and a missed day counts as a loss.
          </p>
        </div>
      </div>
      {!live && !loading && (
        <div className="banner">
          {first
            ? <><b>gridcast has been live since {fmtLongDay(first)}.</b> Each day is graded the morning after, once ERCOT posts its official actuals; until the first one lands, the tiles show ERCOT's day-ahead error, the number to beat.</>
            : <><b>Live gridcast forecasts haven't started yet.</b> Until they do, these tiles show ERCOT's own day-ahead error: the number gridcast has to beat.</>}
        </div>
      )}
      <Loadable loading={loading} error={error} height={200}>
        <div className="scores">{data?.targets.map((e) => <Tile key={e.target} e={e} />)}</div>
      </Loadable>
    </section>
  )
}
