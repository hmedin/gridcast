import { useApi, type GridConditions } from '../api'
import { axisGW, fmtGW, fmtNum } from '../format'
import { useChartTheme } from '../theme'
import { TimeChart } from './TimeChart'
import { Kpi, Loadable, Panel } from './ui'

const STATE = {
  normal: { cls: 'good', icon: '✓', word: 'Normal' },
  tight: { cls: 'warn', icon: '!', word: 'Tight' },
  emergency: { cls: 'bad', icon: '✕', word: 'Emergency range' },
} as const

export function GridTightness() {
  const t = useChartTheme()
  const { data, loading, error } = useApi<GridConditions>('/api/grid-conditions?hours=48')
  const l = data?.latest
  const s = l?.state ? STATE[l.state] : null
  return (
    <Panel id="tightness" title="How tight is the grid?" desc="Reserves ERCOT can call on within minutes."
      info={<><p>ERCOT's <b>physical responsive capability</b> (PRC): power that can be called on within minutes if a plant trips or demand jumps. ERCOT declares an energy emergency when it falls below {fmtNum(data?.thresholds.eea1 ?? 2500)} MW. The chart starts at zero, so changes appear at their true size next to that line.</p><p>ERCOT publishes this only as a live reading, so the history starts when gridcast began recording it (Dec 12, 2026). "Tight" (under {fmtNum(data?.thresholds.tight ?? 6000)} MW) is our own early-warning band, not an ERCOT term.</p></>}>
      <Loadable loading={loading} error={error} empty={!l} emptyText="Recording started recently; the first readings appear within 5 minutes." height={260}>
        {data && l && (
          <>
            <div className="kpis">
              <Kpi label="Reserves" value={fmtGW(l.prc_mw)}
                sub={s && <span className={`chip ${s.cls} mini`}><span className="dot" aria-hidden>{s.icon}</span>{s.word}</span>} />
              <Kpi label="Lowest, 48 h" value={fmtGW(l.min_48h_mw)} sub="of what we've recorded" />
              <Kpi label="Spare capacity" value={fmtGW(l.spare_mw)} sub="online minus demand" />
              <Kpi label="Frequency" value={l.frequency_hz != null ? `${l.frequency_hz.toFixed(3)} Hz` : 'n/a'} sub="target 60.000" />
            </div>
            {data.rows.length >= 6 ? (
              <TimeChart data={data.rows} x="t" height={200} format={(v) => fmtGW(v, 2)} yFormat={axisGW}
                yDomain={[0, 'auto']}
                refLines={[{ y: data.thresholds.eea1, label: 'Emergency level' }]}
                series={[{ key: 'prc_mw', name: 'Reserves (PRC)', color: t.bar, kind: 'line', width: 2 }]} />
            ) : (
              <div className="empty">The chart appears after about half an hour of readings.</div>
            )}
          </>
        )}
      </Loadable>
    </Panel>
  )
}
