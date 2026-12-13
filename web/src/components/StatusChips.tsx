import { useApi, type Status } from '../api'
import { ago } from '../format'

const ICON = { current: '✓', late: '!', stale: '✕', missing: '✕' } as const
const CLASS = { current: 'good', late: 'warn', stale: 'bad', missing: 'bad' } as const
const WORD = { current: 'up to date', late: 'late', stale: 'stale', missing: 'no run yet' } as const

export function StatusChips() {
  const { data } = useApi<Status>('/api/status')
  if (!data) return null
  return (
    <div className="chips" aria-label="Data freshness">
      {data.jobs.map((j) => (
        <span key={j.job} className={`chip ${CLASS[j.state]}`} title={j.state === 'missing' ? undefined : `Updated ${ago(j.minutes_ago)}`}>
          <span className="dot" aria-hidden>{ICON[j.state]}</span>
          {j.label}: {WORD[j.state]}
        </span>
      ))}
      <span className={`chip ${data.open_gaps ? 'warn' : 'good'}`}>
        <span className="dot" aria-hidden>{data.open_gaps ? '!' : '✓'}</span>
        {data.open_gaps ? `${data.open_gaps} failed pull${data.open_gaps > 1 ? 's' : ''} in the last 48 h` : 'No failed pulls'}
      </span>
    </div>
  )
}
