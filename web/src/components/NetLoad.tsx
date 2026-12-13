import { useApi, type NetLoad as NL } from '../api'
import { axisGW, fmtGW } from '../format'
import { useChartTheme } from '../theme'
import { TimeChart } from './TimeChart'
import { Kpi, Loadable, Panel } from './ui'

const when = (iso: string) =>
  new Date(iso).toLocaleString('en-US', { weekday: 'short', hour: 'numeric', timeZone: 'America/Chicago' })

export function NetLoad() {
  const t = useChartTheme()
  const { data, loading, error } = useApi<NL>('/api/net-load')
  const a = data?.ahead
  return (
    <Panel id="net-load" title="Net load" desc="Demand minus wind and solar: what other plants must cover."
      info={<><p>Net load dips while the sun is up and climbs steeply at sunset. That evening climb is when gas plants and batteries ramp up and prices tend to spike.</p><p>Past hours use measured demand and wind and solar output; hours ahead use ERCOT's latest forecasts.</p></>}>
      <Loadable loading={loading} error={error} empty={!data?.rows.length} height={330}>
        {data && (
          <>
            {a && (
              <div className="kpis three">
                <Kpi label="Lowest ahead" value={fmtGW(a.min_mw)} sub={when(a.min_at)} />
                <Kpi label="Highest ahead" value={fmtGW(a.max_mw)} sub={when(a.max_at)} />
                <Kpi label="Steepest 3-h climb" value={a.ramp_3h_mw != null ? `+${fmtGW(a.ramp_3h_mw)}` : 'n/a'} sub="other plants must add" />
              </div>
            )}
            <TimeChart data={data.rows} x="hour" now={data.now} format={(v) => fmtGW(v)} yFormat={axisGW}
              series={[
                { key: 'load', name: 'Demand', color: t.ink2, kind: 'line', width: 1.5 },
                { key: 'load_fc', name: 'Demand (forecast)', color: t.ink2, kind: 'dash', width: 1.5 },
                { key: 'net', name: 'Net load', color: t.bar, kind: 'line', width: 2.5 },
                { key: 'net_fc', name: 'Net load (forecast)', color: t.bar, kind: 'dash', width: 2.5 },
              ]} />
          </>
        )}
      </Loadable>
    </Panel>
  )
}
