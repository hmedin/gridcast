import { useApi, type Now } from '../api'
import { fmtGW, fmtPrice, fmtTimeTZ, minutesSince } from '../format'

// Each source counts as live within its normal publication lag: demand posts within
// minutes, ERCOT's fuel mix trails by 10-20 min, and a 15-min price settles after it ends.
const LIVE_WITHIN_MIN = { demand: 15, mix: 30, price: 45 } as const

function Freshness({ at, within }: { at: string | null | undefined; within: number }) {
  const m = minutesSince(at)
  if (m == null) return <span className="tag">no data</span>
  return m <= within
    ? <span className="tag live">live</span>
    : <span className="tag delayed">{m < 90 ? `${m} min old` : `${Math.round(m / 60)} h old`}</span>
}

/** One compact line of the grid right now: demand, wind + solar, net load, price. */
export function StatusStrip() {
  const { data } = useApi<Now>('/api/now')
  const last = data?.mix.at(-1)
  const ws = last ? Number(last.wind ?? 0) + Number(last.solar ?? 0) : null
  const demand = data?.demand?.mw ?? null
  const items = [
    { k: 'Demand', v: fmtGW(demand), s: data?.demand?.vs_ercot_pct != null ? `${data.demand.vs_ercot_pct >= 0 ? '+' : '−'}${Math.abs(data.demand.vs_ercot_pct).toFixed(1)}% vs ERCOT forecast` : '', at: data?.demand?.at, within: LIVE_WITHIN_MIN.demand },
    { k: 'Wind + solar', v: fmtGW(ws), s: demand && ws != null ? `${Math.round((ws / demand) * 100)}% of demand` : '', at: last?.t as string | undefined, within: LIVE_WITHIN_MIN.mix },
    { k: 'Net load', v: demand != null && ws != null ? fmtGW(demand - ws) : 'n/a', s: 'demand minus wind and solar', at: last?.t as string | undefined, within: LIVE_WITHIN_MIN.mix },
    { k: 'Price', v: data?.price ? `${fmtPrice(data.price.usd_mwh)}` : 'n/a', s: '$/MWh, hub average, real-time', at: data?.price?.at, within: LIVE_WITHIN_MIN.price },
  ]
  return (
    <section className="strip" aria-label="Texas grid right now">
      {items.map((i) => (
        <div key={i.k} className="strip-item">
          <div className="strip-k">{i.k} <Freshness at={i.at} within={i.within} /></div>
          <div className="strip-v">{i.v}</div>
          <div className="strip-s">{i.s}</div>
        </div>
      ))}
      <div className="strip-time">as of {fmtTimeTZ(data?.demand?.at ?? null)}</div>
    </section>
  )
}
