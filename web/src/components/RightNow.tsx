import { useApi, type Now } from '../api'
import { axisGW, fmtGW, fmtNum, fmtPrice } from '../format'
import { FUELS, FUEL_LABEL, useChartTheme } from '../theme'
import { TimeChart } from './charts'
import { Kpi, Loadable, Panel } from './ui'

const timeOf = (iso: string) =>
  new Date(iso).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', timeZone: 'America/Chicago' })
const pct = (v: number | null | undefined) => (v == null ? 'n/a' : `${Math.round(v * 100)}%`)
/** Ticks every 10 GW (20 GW for a tall stack) from just below the lowest value
 * (battery charging) to just above the highest stacked total. */
function stackTicks(mix: Record<string, unknown>[], fuels: string[]): number[] {
  let lo = 0
  let hi = 0
  for (const r of mix) {
    let pos = 0
    let neg = 0
    for (const f of fuels) {
      const v = Number(r[f] ?? 0)
      if (v >= 0) pos += v
      else neg += v
    }
    hi = Math.max(hi, pos)
    lo = Math.min(lo, neg)
  }
  const step = hi > 80000 ? 20000 : 10000
  const out: number[] = []
  for (let v = Math.floor(lo / step) * step; v <= Math.ceil(hi / step) * step; v += step) out.push(v)
  return out
}

export function RightNow() {
  const t = useChartTheme()
  const { data, loading, error } = useApi<Now>('/api/now')
  const series = FUELS.filter((f) => data?.fuels.includes(f)).map((f) => ({
    key: f, name: FUEL_LABEL[f], color: t.fuel[f], kind: 'area' as const,
  }))
  const l = data?.latest
  const ticks = data ? stackTicks(data.mix, series.map((x) => x.key)) : [0]
  return (
    <Panel id="now" title="Right now" desc="Where Texas's power has come from over the last 24 hours."
      info={<p>ERCOT's generation by fuel, averaged every 15 minutes. Batteries show above zero while supplying the grid and below zero while charging. "Clean share" counts wind, solar, hydro, nuclear and batteries supplying the grid. Carbon is estimated from the fuel mix (see "When to plug in" for the emission factors). Hub prices are ERCOT's real-time settlement prices; the arrow compares with the previous 15-minute price.</p>}>
      <Loadable loading={loading} error={error} height={380}>
        {data && (
          <>
            <div className="kpis">
              <Kpi label="Demand" value={data.demand ? fmtGW(data.demand.mw) : 'n/a'}
                sub={data.demand && <>at {timeOf(data.demand.at)}{data.demand.vs_ercot_pct != null && <>, {data.demand.vs_ercot_pct >= 0 ? '+' : '−'}{Math.abs(data.demand.vs_ercot_pct).toFixed(1)}% vs ERCOT forecast</>}</>} />
              <Kpi label="Wind + solar" value={pct(l?.wind_solar_share)} sub="of generation" />
              <Kpi label="Clean share" value={pct(l?.clean_share)}
                sub={l && <>batteries {l.storage_mw >= 0 ? 'supplying' : 'charging'} {fmtGW(Math.abs(l.storage_mw))}</>} />
              <Kpi label="Carbon (est.)" value={l?.kg_per_mwh != null ? `${fmtNum(l.kg_per_mwh)} kg` : 'n/a'} sub="CO₂ per MWh generated" />
            </div>
            <TimeChart data={data.mix} x="t" series={series} stacked format={(v) => fmtGW(v, 2)}
              yFormat={axisGW} yTicks={ticks} yDomain={[ticks[0], ticks[ticks.length - 1]]} />
            {data.hubs.length > 0 && (
              <>
                <h3 className="sub">Real-time prices by hub <span className="h3-note">$/MWh, {timeOf(data.hubs[0].at)}</span></h3>
                <div className="kpis hubs">
                  {data.hubs.map((h) => (
                    <Kpi key={h.code} label={h.name} value={fmtPrice(h.price)}
                      sub={h.change == null ? undefined : <span className={h.change >= 0 ? 'up' : 'down'}>{h.change >= 0 ? '▲' : '▼'} {fmtPrice(Math.abs(h.change))} vs 15 min</span>} />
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

export function Batteries() {
  const t = useChartTheme()
  const { data, loading, error } = useApi<Now>('/api/now')
  return (
    <Panel id="batteries" title="Batteries" desc="Charging on midday sun, supplying the evening peak."
      info={<p>Battery output over the last 24 hours: above zero they're supplying the grid, below zero they're charging. Texas batteries usually charge when solar is plentiful and prices are low, then discharge into the evening peak as the sun sets.</p>}>
      <Loadable loading={loading} error={error} height={220}>
        {data && (
          <TimeChart
            data={data.mix.map((r) => {
              const v = Number(r.power_storage ?? 0)
              return { t: r.t, discharge: v > 0 ? v : 0, charge: v < 0 ? v : 0 }
            })}
            x="t" stacked zeroLine height={300} yFormat={axisGW}
            format={(v) => fmtGW(Math.abs(v), 2)}
            series={[
              { key: 'discharge', name: 'Supplying the grid', color: t.fuel.power_storage, kind: 'area' },
              { key: 'charge', name: 'Charging', color: t.bar, kind: 'area' },
            ]}
          />
        )}
      </Loadable>
    </Panel>
  )
}
