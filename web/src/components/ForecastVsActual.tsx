import { useState } from 'react'
import { TARGETS, TARGET_LABEL, qs, useApi, type ForecastDay, type Target } from '../api'
import { centralToday, fmtMW } from '../format'
import { LinesChart } from './charts'
import { Loadable, Segmented } from './ui'

export function ForecastVsActual() {
  const [target, setTarget] = useState<Target>('load')
  const [day, setDay] = useState(centralToday(-1))
  const fv = useApi<ForecastDay>(`/api/forecast?${qs({ target, day })}`)
  const rows = fv.data?.rows ?? []
  const any = rows.some((r) => r.actual != null || r.ercot != null || r.gridcast != null)
  return (
    <section>
      <h2>Forecast vs actual</h2>
      <p className="sub">One operating day, hour by hour, in US Central time.</p>
      <div className="card">
        <div className="controls">
          <Segmented label="Target" options={TARGETS} value={target} onChange={setTarget} format={(t) => TARGET_LABEL[t]} />
          <div className="control">
            <label htmlFor="fv-day">Operating day</label>
            <input id="fv-day" type="date" value={day} max={centralToday(1)} onChange={(e) => e.target.value && setDay(e.target.value)} />
          </div>
        </div>
        <Loadable loading={fv.loading} error={fv.error} empty={!any} emptyText="No data for that day yet.">
          <LinesChart
            data={rows}
            x="label"
            series={[
              { key: 'actual', name: 'Actual', slot: 0 },
              { key: 'ercot', name: 'ERCOT day-ahead', slot: 1 },
              { key: 'gridcast', name: 'gridcast', slot: 2 },
            ]}
            format={fmtMW}
            yLabel="MW"
            height={340}
          />
          <details>
            <summary>Table</summary>
            <table>
              <thead>
                <tr><th>Hour</th><th>Actual</th><th>ERCOT day-ahead</th><th>gridcast</th></tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.hour}>
                    <td>{r.label}</td><td>{fmtMW(r.actual)}</td><td>{fmtMW(r.ercot)}</td><td>{fmtMW(r.gridcast)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
        </Loadable>
      </div>
    </section>
  )
}
