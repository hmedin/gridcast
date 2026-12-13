import { useEffect, useState } from 'react'

export type Target = 'load' | 'solar' | 'wind'
export const TARGETS: Target[] = ['load', 'solar', 'wind']
export const TARGET_LABEL: Record<Target, string> = { load: 'Load', solar: 'Solar', wind: 'Wind' }

export interface JobStatus {
  job: string
  label: string
  state: 'current' | 'late' | 'stale' | 'missing'
  last_ok: string | null
  minutes_ago?: number
}
export interface Status { jobs: JobStatus[]; open_gaps: number }

export type Basis = 'output' | 'potential'
export const BASIS_LABEL: Record<Basis, string> = { output: 'Delivered output', potential: 'Could have produced' }
export interface ScoreWindow {
  ercot: number | null
  ercot_days: number
  gridcast: number | null
  gridcast_days: number
  verdict: 'win' | 'lose' | null
}
export interface ScoreEntry extends ScoreWindow {
  target: Target
  metric: 'MAPE' | 'MAE'
  unit: '%' | 'MW'
  potential: ScoreWindow | null
}
export interface Scorecard { days: number; targets: ScoreEntry[] }

export interface DailyErrorRow { day: string; ercot: number | null; gridcast: number | null }
export interface DailyError { target: Target; unit: string; rows: DailyErrorRow[] }

export interface ForecastRow {
  hour: string
  label: string
  actual: number | null
  ercot: number | null
  gridcast: number | null
}
export interface ForecastDay { target: Target; day: string; rows: ForecastRow[] }

export interface CurtailmentTarget {
  last30_gwh: number
  share: number | null
  days: number
  series: { day: string; curtailed_mwh: number }[]
}
export type Curtailment = Record<'solar' | 'wind', CurtailmentTarget | null>

export interface PriceLocation { code: string; name: string; label: string }
export interface PriceLocations { default: string | null; locations: PriceLocation[] }
export interface NegativeMarket {
  hours: number
  min_price: number
  series: { day: string; negative_hours: number; min_price: number }[]
}
export type NegativePrices = Record<'RT' | 'DA', NegativeMarket | null>

export interface CarbonHour { hour: string; label: string; kg_per_mwh: number; cleanest: boolean }
export interface Carbon {
  day: string
  hours: CarbonHour[]
  window: { start: string; end: string; kg_per_mwh: number; hours: number[] } | null
  day_avg: number | null
}

export interface ForecastRange {
  target: Target
  now: string
  rows: { hour: string; actual: number | null; potential?: number | null; ercot: number | null; gridcast: number | null }[]
}

export interface HubPrice { code: string; name: string; price: number; change: number | null; at: string }
export interface Now {
  demand: { mw: number; at: string; vs_ercot_pct: number | null } | null
  price: { usd_mwh: number; at: string } | null
  latest?: {
    at: string
    wind_solar_share: number | null
    clean_share: number | null
    storage_mw: number
    kg_per_mwh: number | null
  }
  fuels: string[]
  mix: Record<string, number | string>[]
  hubs: HubPrice[]
}

export interface PriceTrace { location: string; now: string; rows: { t: string; rt: number | null; da: number | null }[] }

export interface NetLoad {
  now: string
  ahead: { min_mw: number; min_at: string; max_mw: number; max_at: string; ramp_3h_mw: number | null } | null
  rows: { hour: string; load: number | null; net: number | null; load_fc: number | null; net_fc: number | null }[]
}

export interface ErcotErrors {
  target: Target
  days: number
  rows: { hour: string; err: number }[]
  by_hour: { hod: number; label: string; bias: number; mae: number }[]
  bias_mw: number | null
  mae_mw: number | null
}

export interface GridConditions {
  latest: {
    at: string
    prc_mw: number | null
    state: 'normal' | 'tight' | 'emergency' | null
    frequency_hz: number | null
    spare_mw: number | null
    min_48h_mw: number | null
  } | null
  rows: { t: string; prc_mw: number | null; frequency_hz: number | null }[]
  thresholds: { eea1: number; tight: number }
}

export interface ApiState<T> { data: T | null; error: string | null; loading: boolean }

/** GET a JSON endpoint; refetches when the URL changes. */
export function useApi<T>(url: string | null): ApiState<T> {
  const [res, setRes] = useState<{ url: string; data: T | null; error: string | null } | null>(null)
  useEffect(() => {
    if (!url) return
    const ctrl = new AbortController()
    fetch(url, { signal: ctrl.signal })
      .then(async (r) => {
        if (!r.ok) throw new Error(`${r.status} ${r.statusText}`)
        return (await r.json()) as T
      })
      .then((data) => setRes({ url, data, error: null }))
      .catch((e: unknown) => {
        if (ctrl.signal.aborted) return
        setRes({ url, data: null, error: e instanceof Error ? e.message : String(e) })
      })
    return () => ctrl.abort()
  }, [url])
  if (!url) return { data: null, error: null, loading: false }
  const fresh = res?.url === url
  return { data: fresh ? res.data : null, error: fresh ? res.error : null, loading: !fresh }
}

export const qs = (params: Record<string, string | number | undefined>) =>
  new URLSearchParams(
    Object.entries(params).filter(([, v]) => v !== undefined).map(([k, v]) => [k, String(v)]),
  ).toString()
