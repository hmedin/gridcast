import { useApi, type Status } from '../api'
import { ago } from '../format'
import { setThemeMode, useThemeMode, type ThemeMode } from '../theme'
import { PAGE } from '../page'

const LINKS = {
  main: [
    ['scorecard', 'Scorecard'],
    ['record', 'Record'],
    ['forecast', 'Forecast'],
    ['misses', 'Misses'],
    ['outlook', 'Tomorrow'],
    ['prices', 'Prices'],
    ['ev', 'Plug in'],
  ],
  explore: [
    ['risk', 'Price risk'],
    ['map', 'Map'],
    ['now', 'Now'],
    ['net-load', 'Grid'],
    ['ercot-errors', 'ERCOT misses'],
    ['batteries', 'Batteries'],
  ],
} as const

export function Logo() {
  return (
    <svg width="22" height="22" viewBox="0 0 24 24" aria-hidden className="logo">
      <rect width="24" height="24" rx="6" fill="currentColor" opacity="0.14" />
      <path d="M3 15c2.5 0 3-6 5.5-6S11 17 13.5 17 16 7 18.5 7 21 12 21 12" fill="none"
        stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  )
}

const NEXT: Record<ThemeMode, ThemeMode> = { auto: 'light', light: 'dark', dark: 'auto' }
const MODE_LABEL: Record<ThemeMode, string> = { auto: 'Auto', light: 'Light', dark: 'Dark' }

function ThemeButton() {
  const m = useThemeMode()
  return (
    <button type="button" className="theme-btn" onClick={() => setThemeMode(NEXT[m])}
      title={`Theme: ${MODE_LABEL[m]}${m === 'auto' ? ' (follows your device)' : ''}. Click for ${MODE_LABEL[NEXT[m]]}.`}
      aria-label={`Theme: ${MODE_LABEL[m]}. Switch to ${MODE_LABEL[NEXT[m]]}`}>
      <svg width="13" height="13" viewBox="0 0 24 24" aria-hidden fill="none" stroke="currentColor" strokeWidth="2">
        {m === 'dark'
          ? <path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z" />
          : m === 'light'
            ? <><circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" /></>
            : <><circle cx="12" cy="12" r="9" /><path d="M12 3v18a9 9 0 0 0 0-18z" fill="currentColor" /></>}
      </svg>
      {MODE_LABEL[m]}
    </button>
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
          {LINKS[PAGE].map(([id, label]) => <a key={id} href={`#${id}`}>{label}</a>)}
          <a className="page-link" href={PAGE === 'explore' ? '/' : '/explore'}>{PAGE === 'explore' ? 'Scorecard page' : 'Explore →'}</a>
        </div>
        {data && (
          <a href="#status" className={`pill ${bad ? 'warn' : 'good'}`}
            title={`Last update ${ago(Number.isFinite(freshest) ? freshest : undefined)}`}>
            <span className="dot" aria-hidden>{bad ? '!' : '✓'}</span>
            {bad ? `${bad} data issue${bad > 1 ? 's' : ''}` : 'Live'}
          </a>
        )}
        <ThemeButton />
      </div>
    </nav>
  )
}
