import { useUrlState } from '../urlState'
import { qs, useApi, type PriceLocations, type PriceTrace } from '../api'
import { fmtPrice } from '../format'
import { useChartTheme } from '../theme'
import { TimeChart } from './TimeChart'
import { Loadable, Panel } from './ui'

export function Prices() {
  const t = useChartTheme()
  const locs = useApi<PriceLocations>('/api/prices/locations')
  const [picked, setLoc] = useUrlState<string>('loc', '')
  const loc = (picked && locs.data?.locations.some((l) => l.code === picked) ? picked : null) ?? locs.data?.default ?? null
  const trace = useApi<PriceTrace>(loc ? `/api/prices/trace?${qs({ location: loc, hours: 36 })}` : null)
  return (
    <Panel id="prices" title="Prices" desc="Wholesale $/MWh: day-ahead vs real-time, last 36 hours and tomorrow."
      info={<p>Day-ahead prices are set the day before; real-time prices settle every 15 minutes. Hubs are wholesale trading points for a region; load zones are what utilities in that area pay.</p>}>
      <div className="controls">
        <label className="field" htmlFor="loc" title="Hubs are wholesale trading points for a region; load zones are what utilities in that area pay.">
          Location
          <select id="loc" value={loc ?? ''} onChange={(e) => setLoc(e.target.value)}>
            {locs.data?.locations.map((l) => <option key={l.code} value={l.code}>{l.label}</option>)}
          </select>
        </label>
      </div>
      <Loadable loading={trace.loading || !loc} error={trace.error} empty={!trace.data?.rows.length} height={300}>
        {trace.data && (
          <TimeChart data={trace.data.rows} x="t" now={trace.data.now} zeroLine height={300}
            format={(v) => `${fmtPrice(v)}/MWh`} yFormat={(v) => `$${v}`}
            series={[
              { key: 'da', name: 'Day-ahead (hourly)', color: t.bar, kind: 'step', width: 2 },
              { key: 'rt', name: 'Real-time (15 min)', color: t.ercot, kind: 'step', width: 1.5 },
            ]} />
        )}
      </Loadable>
    </Panel>
  )
}
