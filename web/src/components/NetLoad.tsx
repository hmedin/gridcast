import { useApi, type NetLoad as NL } from '../api'
import { fmtNum } from '../format'
import { useChartTheme } from '../theme'
import { TimeChart } from './charts'
import { Kpi, Loadable, Panel } from './ui'

const when = (iso: string) =>
  new Date(iso).toLocaleString('en-US', { weekday: 'short', hour: 'numeric', timeZone: 'America/Chicago' })
const gw = (mw: number) => `${(mw / 1000).toFixed(1)} GW`

export function NetLoad() {
  const t = useChartTheme()
  const { data, loading, error } = useApi<NL>('/api/net-load')
  const a = data?.ahead
  return (
    <Panel id="net-load" title="Net load"
      desc="Demand minus wind and solar: what's left for gas, coal, nuclear and batteries to cover. It dips when the sun is up and climbs steeply at sunset, and that evening climb is when prices tend to spike.">
      <Loadable loading={loading} error={error} empty={!data?.rows.length} height={330}>
        {data && (
          <>
            {a && (
              <div className="kpis three">
                <Kpi label="Lowest net load ahead" value={gw(a.min_mw)} sub={when(a.min_at)} />
                <Kpi label="Highest net load ahead" value={gw(a.max_mw)} sub={when(a.max_at)} />
                <Kpi label="Steepest 3-hour ramp ahead" value={a.ramp_3h_mw != null ? `+${gw(a.ramp_3h_mw)}` : 'n/a'}
                  sub="that other plants must climb" />
              </div>
            )}
            <TimeChart data={data.rows} x="hour" now={data.now} format={(v) => `${fmtNum(v)} MW`}
              series={[
                { key: 'load', name: 'Demand', color: t.ink2, kind: 'line', width: 1.5 },
                { key: 'load_fc', name: 'Demand (ERCOT forecast)', color: t.ink2, kind: 'dash', width: 1.5 },
                { key: 'net', name: 'Net load', color: t.bar, kind: 'line', width: 2.5 },
                { key: 'net_fc', name: 'Net load (ERCOT forecast)', color: t.bar, kind: 'dash', width: 2.5 },
              ]} />
            <p className="note">Past hours use measured demand and wind and solar output; hours ahead use ERCOT's latest forecasts.</p>
          </>
        )}
      </Loadable>
    </Panel>
  )
}
