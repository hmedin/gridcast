import { useState } from 'react'
import { qs, useApi, type Carbon } from '../api'
import { fmtLongDay, fmtNum } from '../format'
import { BarsChart } from './charts'
import { Loadable, Stat } from './ui'

export function EvHours() {
  const days = useApi<string[]>('/api/carbon/days')
  const factors = useApi<{ kg_co2_per_mwh: Record<string, number> }>('/api/emission-factors')
  const [picked, setDay] = useState<string | null>(null)
  const day = picked ?? days.data?.[0] ?? null
  const ci = useApi<Carbon>(day ? `/api/carbon?${qs({ day })}` : null)
  return (
    <section>
      <h2>Cleanest hours to charge an EV</h2>
      <p className="sub">Estimated carbon intensity of the grid each hour, from ERCOT's fuel mix.</p>
      <div className="card">
        <div className="controls">
          <div className="control">
            <label htmlFor="ev-day">Day</label>
            <select id="ev-day" value={day ?? ''} onChange={(e) => setDay(e.target.value)}>
              {days.data?.map((d) => <option key={d} value={d}>{fmtLongDay(d)}</option>)}
            </select>
          </div>
        </div>
        <Loadable loading={ci.loading || !day} error={ci.error} empty={!ci.data?.hours.length}>
          {ci.data && (
            <>
              <Stat label="Cleanest hours" value={ci.data.cleanest.join(', ')} />
              <p className="note" style={{ marginTop: 2 }}>
                About {fmtNum(ci.data.cleanest_avg)} kg CO₂/MWh in those hours, vs {fmtNum(ci.data.day_avg)} on average that day.
              </p>
              <BarsChart data={ci.data.hours} x="label" y="kg_per_mwh" name="Carbon intensity"
                format={(v) => `${fmtNum(v)} kg/MWh`} highlight={(r) => Boolean((r as { cleanest?: boolean }).cleanest)} yLabel="kg CO₂ per MWh" height={260} />
              <p className="note">Highlighted bars are the 3 cleanest hours.</p>
              <details>
                <summary>How this is estimated</summary>
                <p className="note">
                  Each fuel's output × an emission factor, divided by total output. Batteries count as zero at the moment
                  they discharge. Factors (kg CO₂ per MWh, EPA eGRID-based):
                </p>
                <table>
                  <tbody>
                    {Object.entries(factors.data?.kg_co2_per_mwh ?? {}).map(([f, v]) => (
                      <tr key={f}><td>{f.replaceAll('_', ' ')}</td><td>{fmtNum(v)}</td></tr>
                    ))}
                  </tbody>
                </table>
              </details>
            </>
          )}
        </Loadable>
      </div>
    </section>
  )
}
