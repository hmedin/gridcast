import { useState } from 'react'
import { qs, useApi, type NegativePrices as NP, type PriceLocations, type PriceTrace } from '../api'
import { fmtNum, fmtPrice, fmtShortDay } from '../format'
import { useChartTheme } from '../theme'
import { BarsChart, TimeChart } from './charts'
import { Kpi, Loadable, Panel } from './ui'

export function Prices() {
  const t = useChartTheme()
  const locs = useApi<PriceLocations>('/api/prices/locations')
  const [picked, setLoc] = useState<string | null>(null)
  const loc = picked ?? locs.data?.default ?? null
  const trace = useApi<PriceTrace>(loc ? `/api/prices/trace?${qs({ location: loc, hours: 36 })}` : null)
  const neg = useApi<NP>(loc ? `/api/prices/negative?${qs({ location: loc, days: 30 })}` : null)
  return (
    <Panel id="prices" title="Prices and negative hours"
      desc="Wholesale prices in $/MWh. They go negative when wind and solar outrun demand or the power lines, most often in West Texas and the Panhandle.">
      <div className="controls">
        <label className="field" htmlFor="loc" title="Hubs are wholesale trading points for a region; load zones are what utilities in that area pay.">
          Location
          <select id="loc" value={loc ?? ''} onChange={(e) => setLoc(e.target.value)}>
            {locs.data?.locations.map((l) => <option key={l.code} value={l.code}>{l.label}</option>)}
          </select>
        </label>
      </div>
      <Loadable loading={trace.loading || !loc} error={trace.error} empty={!trace.data?.rows.length} height={260}>
        {trace.data && (
          <TimeChart data={trace.data.rows} x="t" now={trace.data.now} zeroLine height={260}
            format={(v) => `${fmtPrice(v)}/MWh`} yFormat={(v) => `$${v}`}
            series={[
              { key: 'da', name: 'Day-ahead (hourly)', color: t.bar, kind: 'step', width: 2 },
              { key: 'rt', name: 'Real-time (15 min)', color: t.ercot, kind: 'step', width: 1.5 },
            ]} />
        )}
      </Loadable>
      <h3 style={{ marginTop: 20 }}>Negative-price hours per day, last 30 days</h3>
      <div className="subpanel-grid">
        {(['RT', 'DA'] as const).map((m) => {
          const d = neg.data?.[m]
          return (
            <div key={m}>
              <Loadable loading={neg.loading || !loc} error={neg.error} empty={!d} height={220}>
                {d && (
                  <>
                    <div className="kpis three-up" style={{ gridTemplateColumns: '1fr 1fr' }}>
                      <Kpi label={m === 'RT' ? 'Real-time' : 'Day-ahead'} value={`${fmtNum(d.hours, 1)} h`} sub="below $0, 30 days" />
                      <Kpi label="Lowest price" value={fmtPrice(d.min_price)} sub="$/MWh" />
                    </div>
                    <BarsChart data={d.series} x="day" y="negative_hours" name="Negative hours" xFormat={fmtShortDay}
                      format={(v) => `${fmtNum(v, 2)} h`} />
                  </>
                )}
              </Loadable>
            </div>
          )
        })}
      </div>
    </Panel>
  )
}
