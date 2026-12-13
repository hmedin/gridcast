import { useState } from 'react'
import { useApi, type PriceRisk as PR, type PriceRiskRow, type RiskLevel } from '../api'
import { axisGW, fmtGW, fmtLongDay, fmtNum, fmtPrice } from '../format'
import { useChartTheme } from '../theme'
import { TimeChart } from './TimeChart'
import { Loadable, Panel } from './ui'

const RISK: Record<RiskLevel, { label: string; icon: string }> = {
  normal: { label: 'Normal', icon: '✓' },
  elevated: { label: 'Elevated', icon: '!' },
  high: { label: 'High risk', icon: '!!' },
}

function Evidence({ r, spike }: { r: PriceRiskRow; spike: number }) {
  const ws = r.wind != null && r.solar != null ? r.wind + r.solar : null
  return (
    <div className="risk-detail">
      <div className="risk-head">
        <span className={`risk-badge ${r.level}`}><span aria-hidden>{RISK[r.level].icon}</span> {RISK[r.level].label}</span>
        <b>{r.label}</b>
      </div>
      {r.reasons.length > 0 && <p className="risk-why">{r.reasons.join('; ')}.</p>}
      <dl className="risk-facts">
        <dt>Demand</dt><dd>{fmtGW(r.load)}</dd>
        <dt>Wind + solar</dt><dd>{fmtGW(ws)}</dd>
        <dt>Net load</dt><dd>{fmtGW(r.net)}</dd>
        <dt>Available capacity</dt><dd>{fmtGW(r.available)}</dd>
        <dt>Supply cushion</dt><dd>{fmtGW(r.cushion)}</dd>
        <dt>Outages</dt><dd>{fmtGW(r.outage)}</dd>
        <dt>Day-ahead price</dt><dd>{r.da == null ? 'not yet published' : `${fmtPrice(r.da)}/MWh`}</dd>
      </dl>
      {r.similar_n > 0 && r.similar_share != null && (
        <p className="risk-hist">
          In <b>{fmtNum(r.similar_n)}</b> past hours with net load of {fmtGW(r.similar_low, 0)}–{fmtGW(r.similar_high, 0)},
          real-time prices topped ${spike} <b>{fmtNum(r.similar_share * 100, r.similar_share < 0.01 ? 1 : 0)}%</b> of the time
          (median {fmtPrice(r.similar_median)}).
        </p>
      )}
    </div>
  )
}

export function PriceRisk() {
  const t = useChartTheme()
  const { data, loading, error } = useApi<PR>('/api/price-risk')
  const [pick, setPick] = useState<number | null>(null)
  const tightIdx = data ? data.rows.reduce((best, r, i, a) =>
    r.cushion != null && (a[best].cushion == null || r.cushion < (a[best].cushion as number)) ? i : best, 0) : 0
  const sel = data?.rows[pick ?? tightIdx]
  const th = data?.thresholds
  return (
    <Panel id="risk" title="Tomorrow's price risk"
      desc={data ? `${fmtLongDay(data.day)}, hour by hour: how tight supply looks and how prices behaved in similar hours.` : 'Hour by hour, from ERCOT\'s supply outlook and the past year of prices.'}
      info={<>
        <p>A transparent risk indicator, not a price forecast. Each hour gets the worse of two signals:</p>
        <p><b>Supply cushion</b>: ERCOT's available-capacity forecast minus its load forecast. Under {th ? fmtGW(th.elevated_cushion, 0) : '10 GW'} is elevated, under {th ? fmtGW(th.high_cushion, 0) : '5 GW'} high.</p>
        <p><b>Similar hours</b>: net load (ERCOT's demand forecast minus its wind and solar forecasts) is matched to the past year's hours with similar net load. If real-time prices at the hub average topped ${data?.spike_price ?? 100} in at least {th ? th.elevated_share * 100 : 5}% of them it's elevated, {th ? th.high_share * 100 : 20}% high.</p>
        <p>Outages come from ERCOT's hourly resource outage report. Day-ahead prices appear around 1:30 PM the day before.</p>
      </>}>
      <Loadable loading={loading} error={error} empty={!data?.rows.length} height={260}>
        {data && sel && (
          <>
            <div className="risk-summary">
              <span className={`risk-badge ${data.worst}`}><span aria-hidden>{RISK[data.worst].icon}</span> {data.worst === 'normal' ? 'Normal all day' : `${RISK[data.worst].label} in ${data.counts[data.worst]} hour${data.counts[data.worst] > 1 ? 's' : ''}`}</span>
              {data.tightest && <span className="muted-text">Tightest hour <b>{data.tightest.label}</b>: {fmtGW(data.tightest.cushion)} of spare capacity</span>}
            </div>
            <div className="risk-strip" role="list" aria-label="Risk by hour">
              {data.rows.map((r, i) => (
                <button key={r.t} role="listitem" className={`risk-cell ${r.level}${i === (pick ?? tightIdx) ? ' on' : ''}`}
                  aria-label={`${r.label}: ${RISK[r.level].label}`} aria-pressed={i === (pick ?? tightIdx)}
                  onMouseEnter={() => setPick(i)} onFocus={() => setPick(i)} onClick={() => setPick(i)}>
                  <span className="risk-hour">{i % 3 === 0 ? r.label.replace(' ', '').toLowerCase().replace('m', '') : ''}</span>
                </button>
              ))}
            </div>
            <div className="risk-legend">
              {(['normal', 'elevated', 'high'] as const).map((k) => (
                <span key={k} className="item"><span className={`risk-swatch ${k}`} aria-hidden /> {RISK[k].label}</span>
              ))}
            </div>
            <div className="split">
              <div>
                <h3 className="sub">Net load vs supply cushion</h3>
                <TimeChart data={data.rows} x="t" height={240} yFormat={axisGW} yDomain={[0, 'auto']}
                  format={(v) => fmtGW(v)}
                  series={[
                    { key: 'net', name: 'Net load (forecast)', color: t.bar, kind: 'line', width: 2 },
                    { key: 'cushion', name: 'Supply cushion', color: t.ink2, kind: 'dash', width: 2 },
                  ]} />
              </div>
              <Evidence r={sel} spike={data.spike_price} />
            </div>
          </>
        )}
      </Loadable>
    </Panel>
  )
}
