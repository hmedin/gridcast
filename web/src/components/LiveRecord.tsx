import { TARGETS, TARGET_LABEL, qs, useApi, type LiveRecord as LR, type LiveRecordRow, type Target } from '../api'
import { fmtMW, fmtPct } from '../format'
import { useChartTheme } from '../theme'
import { useUrlState } from '../urlState'
import { BarsChart } from './BarsChart'
import { Loadable, Panel, Toggle } from './ui'

const dayFmt = new Intl.DateTimeFormat('en-US', { timeZone: 'UTC', weekday: 'short', month: 'short', day: 'numeric' })
const short = (iso: string) => dayFmt.format(new Date(`${iso}T12:00:00Z`))
const STATUS = { graded: 'graded', pending: 'waiting for actuals', missed: 'missed (counts as a loss)' } as const

/** Every day since go-live: gridcast's error minus ERCOT's (below zero = gridcast better). */
export function LiveRecord() {
  const t = useChartTheme()
  const [target, setTarget] = useUrlState<Target>('record', 'load', TARGETS)
  const { data, loading, error } = useApi<LR>(`/api/live-record?${qs({ target })}`)
  const pct = data?.unit === '%'
  const f = (v: number | null) => (pct ? fmtPct(v) : fmtMW(v))
  const graded = data?.rows.filter((r) => r.diff != null) ?? []
  const byDay = new Map(data?.rows.map((r) => [r.day, r]))
  const missed = data?.rows.filter((r) => r.status === 'missed').length ?? 0
  const tip = (day: string) => {
    const r = byDay.get(day) as LiveRecordRow
    return `${short(day)} · ${r.version ?? 'no forecast'} · gridcast ${f(r.gridcast)} vs ERCOT ${f(r.ercot)}`
  }
  return (
    <Panel id="record" title="Live record" desc="Every locked forecast since go-live, graded against ERCOT's day-ahead on the same hours.">
      <div className="controls">
        <Toggle label="Target" options={TARGETS} value={target} onChange={setTarget} format={(v) => TARGET_LABEL[v]} />
      </div>
      <Loadable loading={loading} error={error} empty={!data?.rows.length} height={120}>
        {data && (
          <>
            <p className="record-tally">
              {data.graded
                ? <><b>gridcast ahead on {data.ahead} of {data.graded}</b> graded day{data.graded > 1 ? 's' : ''}</>
                : <>No graded days yet</>}
              {' '}· live since {data.first_day ? short(data.first_day) : '–'}
              {missed > 0 && <> · <span className="warn-text">{missed} missed</span></>}
            </p>
            {graded.length > 0 && (
              <BarsChart data={graded} x="day" y="diff" height={180} zeroLine
                name={`gridcast minus ERCOT (${pct ? 'MAPE points' : 'MAE, MW'})`}
                format={(v) => (pct ? `${v > 0 ? '+' : ''}${v.toFixed(2)} pts` : `${v > 0 ? '+' : ''}${fmtMW(v)}`)}
                yFormat={(v) => (pct ? `${v}` : `${v}`)} xFormat={short} tipTitle={tip}
                colorOf={(r) => (Number((r as LiveRecordRow).diff) <= 0 ? t.gridcast : t.ercot)} />
            )}
            <div className="table-wrap">
            <table className="record-table">
              <thead><tr><th>Day</th><th>Model</th><th>gridcast</th><th>ERCOT</th><th>Status</th></tr></thead>
              <tbody>
                {[...data.rows].reverse().slice(0, 14).map((r) => (
                  <tr key={r.day} className={r.status}>
                    <td>{short(r.day)}</td>
                    <td>{r.version ?? '–'}</td>
                    <td className={r.diff != null && r.diff <= 0 ? 'ahead' : undefined}>{f(r.gridcast)}</td>
                    <td>{f(r.ercot)}</td>
                    <td>{STATUS[r.status]}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            </div>
          </>
        )}
      </Loadable>
    </Panel>
  )
}
