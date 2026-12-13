import { useApi, type Now } from '../api'
import { fmtNum, fmtPrice } from '../format'
import { FUELS, FUEL_LABEL, useChartTheme } from '../theme'
import { TimeChart } from './charts'
import { Kpi, Loadable, Panel } from './ui'

const timeOf = (iso: string) =>
  new Date(iso).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', timeZone: 'America/Chicago' })
const pct = (v: number | null | undefined) => (v == null ? 'n/a' : `${Math.round(v * 100)}%`)

export function RightNow() {
  const t = useChartTheme()
  const { data, loading, error } = useApi<Now>('/api/now')
  const series = FUELS.filter((f) => data?.fuels.includes(f)).map((f) => ({
    key: f, name: FUEL_LABEL[f], color: t.fuel[f], kind: 'area' as const,
  }))
  const l = data?.latest
  return (
    <Panel id="now" title="Right now" desc="Where Texas's power has come from over the last 24 hours, every 15 minutes.">
      <Loadable loading={loading} error={error} height={380}>
        {data && (
          <>
            <div className="kpis">
              <Kpi label="Demand" value={data.demand ? `${fmtNum(data.demand.mw)} MW` : 'n/a'}
                sub={data.demand && <>at {timeOf(data.demand.at)}{data.demand.vs_ercot_pct != null && <>, {data.demand.vs_ercot_pct >= 0 ? '+' : '−'}{Math.abs(data.demand.vs_ercot_pct).toFixed(1)}% vs ERCOT forecast</>}</>} />
              <Kpi label="Wind + solar" value={pct(l?.wind_solar_share)} sub="of generation" />
              <Kpi label="Clean share" value={pct(l?.clean_share)}
                sub={l && <>incl. nuclear; batteries {l.storage_mw >= 0 ? 'supplying' : 'charging'} {fmtNum(Math.abs(l.storage_mw))} MW</>} />
              <Kpi label="Carbon (est.)" value={l?.kg_per_mwh != null ? `${fmtNum(l.kg_per_mwh)} kg/MWh` : 'n/a'} sub="CO₂ per MWh generated" />
            </div>
            <TimeChart data={data.mix} x="t" series={series} stacked format={(v) => `${fmtNum(v)} MW`} />
            {data.hubs.length > 0 && (
              <>
                <h3 style={{ marginTop: 18 }}>Real-time prices by hub <span className="note" style={{ fontWeight: 400 }}>($/MWh, {timeOf(data.hubs[0].at)})</span></h3>
                <div className="kpis three-up">
                  {data.hubs.map((h) => (
                    <Kpi key={h.code} label={h.name} value={fmtPrice(h.price)}
                      sub={h.change == null ? undefined : `${h.change >= 0 ? '▲' : '▼'} ${fmtPrice(Math.abs(h.change))} vs 15 min earlier`} />
                  ))}
                </div>
              </>
            )}
          </>
        )}
      </Loadable>
    </Panel>
  )
}
