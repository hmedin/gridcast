import { useApi, type Curtailment as C } from '../api'
import { fmtNum, fmtShortDay } from '../format'
import { BarsChart } from './charts'
import { Kpi, Loadable, Panel } from './ui'

export function Curtailment() {
  const c = useApi<C>('/api/curtailment?days=90')
  return (
    <Panel id="curtailment" title="Curtailment (estimate)"
      desc="Each hour's high sustained limit (what plants said they could produce) minus what they produced, per day. Includes cutbacks for price as well as grid limits, so it's an estimate, not an official ERCOT figure.">
      <div className="subpanel-grid">
        {(['solar', 'wind'] as const).map((t) => {
          const d = c.data?.[t]
          return (
            <div key={t}>
              <Loadable loading={c.loading} error={c.error} empty={!d} height={240}>
                {d && (
                  <>
                    <div className="kpis" style={{ gridTemplateColumns: '1fr 1fr' }}>
                      <Kpi label={`${t === 'solar' ? 'Solar' : 'Wind'}, last 30 days`} value={`${fmtNum(d.last30_gwh)} GWh`} sub="curtailed" />
                      <Kpi label="Share of potential" value={d.share == null ? 'n/a' : `${(d.share * 100).toFixed(1)}%`} sub={`over ${d.days} days`} />
                    </div>
                    <BarsChart data={d.series} x="day" y="curtailed_mwh" name="Curtailed" xFormat={fmtShortDay}
                      format={(v) => `${fmtNum(v)} MWh`} />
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
