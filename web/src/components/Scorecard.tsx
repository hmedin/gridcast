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
        {e.verdict ? (
          <span className={`verdict ${e.verdict}`}>{e.verdict === 'win' ? '✓ gridcast ahead' : '✕ ERCOT ahead'}</span>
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
        ERCOT's daily {e.metric}, last 30 days
        {e.potential && <> · vs could-have-produced: {fmt(e, e.potential.ercot)}</>}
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
          <p className="desc">Average forecast error over the last 30 days. Lower is better.</p>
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
