import { useState } from 'react'
import { qs, useApi, type Carbon } from '../api'
import { fmtLongDay, fmtNum } from '../format'
import { BarsChart } from './charts'
import { Loadable, Panel } from './ui'

export function EvHours() {
  const days = useApi<string[]>('/api/carbon/days')
  const factors = useApi<{ kg_co2_per_mwh: Record<string, number> }>('/api/emission-factors')
  const [picked, setDay] = useState<string | null>(null)
  const day = picked ?? days.data?.[0] ?? null
  const ci = useApi<Carbon>(day ? `/api/carbon?${qs({ day })}` : null)
  return (
    <Panel id="ev" title="When to plug in"
      desc="The cleanest hours to charge an EV or run big appliances: estimated carbon intensity of ERCOT's generation each hour, from the fuel mix.">
      <div className="controls">
        <label className="field" htmlFor="ev-day">
          Day
          <select id="ev-day" value={day ?? ''} onChange={(e) => setDay(e.target.value)}>
            {days.data?.map((d) => <option key={d} value={d}>{fmtLongDay(d)}</option>)}
          </select>
        </label>
      </div>
      <Loadable loading={ci.loading || !day} error={ci.error} empty={!ci.data?.hours.length} height={260}>
        {ci.data && (
          <>
            {ci.data.window && (
              <div className="callout">
                Best window: <b>{ci.data.window.start} to {ci.data.window.end}</b>, about {fmtNum(ci.data.window.kg_per_mwh)} kg CO₂/MWh
                vs {fmtNum(ci.data.day_avg)} on average that day.
              </div>
            )}
            <BarsChart data={ci.data.hours} x="label" y="kg_per_mwh" name="Carbon intensity"
              format={(v) => `${fmtNum(v)} kg/MWh`} highlight={(r) => Boolean((r as { cleanest?: boolean }).cleanest)} height={240} />
            <p className="note">Highlighted bars are the cleanest 3-hour window. Most Texas households don't pay wholesale prices, so cleanest isn't always cheapest at home.</p>
            <details>
              <summary>How this is estimated</summary>
              <p className="note">
                Each fuel's output × an emission factor, divided by total output. Batteries count as zero at the moment
                they discharge. Factors (kg CO₂ per MWh, EPA eGRID-based):
              </p>
              <div className="table-wrap">
                <table>
                  <tbody>
                    {Object.entries(factors.data?.kg_co2_per_mwh ?? {}).map(([f, v]) => (
                      <tr key={f}><td>{f.replaceAll('_', ' ')}</td><td>{fmtNum(v)}</td></tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          </>
        )}
      </Loadable>
    </Panel>
  )
}
