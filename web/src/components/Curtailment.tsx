import { useApi, type Curtailment as C } from '../api'
import { fmtNum, fmtShortDay } from '../format'
import { BarsChart } from './BarsChart'
import { Kpi, Loadable, Panel } from './ui'

export function Curtailment() {
  const c = useApi<C>('/api/curtailment?days=90')
  return (
    <Panel id="curtailment" title="Curtailment (estimate)" desc="Wind and solar output held back, per day."
      info={<p>Each hour's high sustained limit (what plants said they could produce) minus what they produced, summed per day. It includes cutbacks for low prices as well as grid limits, so it's an estimate, not an official ERCOT figure.</p>}>
      <div className="subpanel-grid">
        {(['solar', 'wind'] as const).map((t) => {
          const d = c.data?.[t]
          return (
            <div key={t}>
              <Loadable loading={c.loading} error={c.error} empty={!d} height={240}>
                {d && (
                  <>
                    <div className="kpis two">
                      <Kpi label={`${t === 'solar' ? 'Solar' : 'Wind'}, last 30 days`} value={`${fmtNum(d.last30_gwh)} GWh`} sub="curtailed" />
                      <Kpi label="Share of potential" value={d.share == null ? 'n/a' : `${(d.share * 100).toFixed(1)}%`} sub={`over ${d.days} days`} />
                    </div>
                    <BarsChart data={d.series.map((r) => ({ ...r, gwh: r.curtailed_mwh / 1000 }))} x="day" y="gwh" name="Curtailed"
                      xFormat={fmtShortDay} format={(v) => `${fmtNum(v, 1)} GWh`} yFormat={(v) => `${v} GWh`} height={190} />
                  </>
                )}
              </Loadable>
            </div>
          )
        })}
      </div>
    </Panel>
  )
}
