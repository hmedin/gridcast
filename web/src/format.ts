const CT = 'America/Chicago'

export const fmtMW = (v: number | null | undefined) =>
  v == null ? 'n/a' : `${Math.round(v).toLocaleString('en-US')} MW`
export const fmtPct = (v: number | null | undefined, digits = 2) =>
  v == null ? 'n/a' : `${v.toFixed(digits)}%`
export const fmtNum = (v: number | null | undefined, digits = 0) =>
  v == null ? 'n/a' : v.toLocaleString('en-US', { maximumFractionDigits: digits, minimumFractionDigits: digits })
export const fmtPrice = (v: number | null | undefined) =>
  v == null ? 'n/a' : `${v < 0 ? '−' : ''}$${Math.abs(v).toFixed(2)}`
export const fmtShortDay = (iso: string) =>
  new Date(`${iso}T12:00:00Z`).toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' })
export const fmtLongDay = (iso: string) =>
  new Date(`${iso}T12:00:00Z`).toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric', timeZone: 'UTC' })

/** Today's date in US Central as YYYY-MM-DD. */
export function centralToday(offsetDays = 0): string {
  const parts = new Intl.DateTimeFormat('en-CA', { timeZone: CT, year: 'numeric', month: '2-digit', day: '2-digit' })
    .format(new Date())
  const d = new Date(`${parts}T12:00:00Z`)
  d.setUTCDate(d.getUTCDate() + offsetDays)
  return d.toISOString().slice(0, 10)
}

export function ago(minutes: number | undefined): string {
  if (minutes == null) return 'never'
  return minutes < 90 ? `${minutes} min ago` : `${(minutes / 60).toFixed(1)} h ago`
}

/** "9:10 PM CST" / "3:05 PM CDT": Central time with the daylight-saving label. */
const timeTZ = new Intl.DateTimeFormat('en-US', { timeZone: CT, hour: 'numeric', minute: '2-digit', timeZoneName: 'short' })
export const fmtTimeTZ = (iso: string | null | undefined) => (iso ? timeTZ.format(new Date(iso)) : 'n/a')

/** Minutes since an ISO timestamp. */
export const minutesSince = (iso: string | null | undefined) =>
  iso ? Math.max(0, Math.round((Date.now() - Date.parse(iso)) / 60000)) : undefined

/** Grid-scale power in GW (inputs are MW). */
export const fmtGW = (mw: number | null | undefined, digits = 1) =>
  mw == null ? 'n/a' : `${(mw / 1000).toFixed(digits)} GW`
/** Axis tick for MW data shown in GW: 45000 -> "45 GW". */
export const axisGW = (mw: number) => `${Number((mw / 1000).toFixed(1))}\u00a0GW`
/** Axis tick for MW data kept in MW: 1500 -> "1.5k MW". */
export const axisMW = (mw: number) =>
  Math.abs(mw) >= 1000 ? `${Number((mw / 1000).toFixed(1))}k\u00a0MW` : `${mw}\u00a0MW`
