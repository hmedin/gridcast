import { useState } from 'react'
import { qs, useApi, type NegativePrices as NP, type PriceLocations } from '../api'
import { fmtNum, fmtPrice, fmtShortDay } from '../format'
import { BarsChart } from './charts'
import { Loadable, Stat } from './ui'

const MARKET = { RT: 'Real-time', DA: 'Day-ahead' } as const

export function NegativePrices() {
  const locs = useApi<PriceLocations>('/api/prices/locations')
  const [picked, setLoc] = useState<string | null>(null)
  const loc = picked ?? locs.data?.default ?? null
  const neg = useApi<NP>(loc ? `/api/prices/negative?${qs({ location: loc, days: 30 })}` : null)
  return (
    <section>
      <h2>Negative-price hours</h2>
      <p className="sub">
        Hours per day with a settlement price below $0/MWh, last 30 days. They cluster in the West and Panhandle, where
        wind and solar outrun the power lines.
      </p>
      <div className="controls">
        <div className="control">
          <label htmlFor="loc" title="Hubs are wholesale trading points for a region; load zones are what utilities and customers in that area pay.">
            Location
          </label>
          <select id="loc" value={loc ?? ''} onChange={(e) => setLoc(e.target.value)}>
            {locs.data?.locations.map((l) => (
              <option key={l.code} value={l.code}>{l.label}</option>
            ))}
          </select>
        </div>
      </div>
      <div className="grid-2">
        {(['RT', 'DA'] as const).map((m) => {
          const d = neg.data?.[m]
          return (
            <div className="card" key={m}>
              <h3>{MARKET[m]}</h3>
              <Loadable loading={neg.loading || !loc} error={neg.error} empty={!d}>
                {d && (
                  <>
                    <Stat label="Negative hours, last 30 days" value={`${fmtNum(d.hours, 1)} h`} />
                    <p className="note" style={{ marginTop: 2 }}>Lowest price: {fmtPrice(d.min_price)}/MWh</p>
                    <BarsChart data={d.series} x="day" y="negative_hours" name="Negative hours" xFormat={fmtShortDay}
                      format={(v) => `${fmtNum(v, 2)} h`} yLabel="hours per day" />
                  </>
                )}
              </Loadable>
            </div>
          )
        })}
      </div>
    </section>
  )
}
