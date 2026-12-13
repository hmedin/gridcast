import { useApi, type Status } from '../api'
import { ago } from '../format'

const LINKS = [
  ['scorecard', 'Scorecard'],
  ['risk', 'Price risk'],
  ['map', 'Map'],
  ['now', 'Now'],
  ['net-load', 'Grid'],
  ['forecast', 'Forecast'],
  ['ercot-errors', 'ERCOT misses'],
  ['ev', 'Plug in'],
  ['prices', 'Prices'],
  ['curtailment', 'Curtailment'],
] as const

export function Logo() {
  return (
    <svg width="22" height="22" viewBox="0 0 24 24" aria-hidden className="logo">
      <rect width="24" height="24" rx="6" fill="currentColor" opacity="0.14" />
      <path d="M3 15c2.5 0 3-6 5.5-6S11 17 13.5 17 16 7 18.5 7 21 12 21 12" fill="none"
        stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  )
}

export function TopBar() {
  const { data } = useApi<Status>('/api/status')
  const bad = data ? data.jobs.filter((j) => j.state !== 'current').length + (data.open_gaps ? 1 : 0) : 0
  const freshest = data ? Math.min(...data.jobs.map((j) => j.minutes_ago ?? Infinity)) : undefined
  return (
    <nav className="topbar" aria-label="Sections">
      <div className="topbar-inner">
        <a className="brand" href="#top"><Logo />gridcast</a>
        <div className="navlinks">
          {LINKS.map(([id, label]) => <a key={id} href={`#${id}`}>{label}</a>)}
        </div>
        {data && (
          <a href="#status" className={`pill ${bad ? 'warn' : 'good'}`}
            title={`Last update ${ago(Number.isFinite(freshest) ? freshest : undefined)}`}>
            <span className="dot" aria-hidden>{bad ? '!' : '✓'}</span>
            {bad ? `${bad} data issue${bad > 1 ? 's' : ''}` : 'Live'}
          </a>
        )}
      </div>
    </nav>
  )
}
