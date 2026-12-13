import { useApi, type Status } from '../api'
import { ago } from '../format'

const ICON = { current: '✓', late: '!', stale: '✕', missing: '✕' } as const
const CLASS = { current: 'good', late: 'warn', stale: 'bad', missing: 'bad' } as const
const WORD = { current: 'current', late: 'late', stale: 'stale', missing: 'no successful run yet' } as const

export function StatusBar() {
  const { data } = useApi<Status>('/api/status')
  if (!data) return null
  return (
    <div className="grid-3" style={{ marginTop: 20 }} aria-label="Data freshness">
      {data.jobs.map((j) => (
        <div key={j.job} className={`pill ${CLASS[j.state]}`}>
          <span aria-hidden>{ICON[j.state]}</span>
          <span>
            {j.label}: {WORD[j.state]}
            {j.state !== 'missing' && <span className="muted">, updated {ago(j.minutes_ago)}</span>}
          </span>
        </div>
      ))}
      <div className={`pill ${data.open_gaps ? 'warn' : 'good'}`}>
        <span aria-hidden>{data.open_gaps ? '!' : '✓'}</span>
        <span>
          {data.open_gaps ? `${data.open_gaps} data gaps in the last 2 days` : 'No data gaps in the last 2 days'}
        </span>
      </div>
    </div>
  )
}
