import { useApi, type Curtailment as C } from '../api'
import { fmtNum, fmtShortDay } from '../format'
import { BarsChart } from './charts'
import { Loadable, Stat } from './ui'

export function Curtailment() {
  const c = useApi<C>('/api/curtailment?days=90')
  return (
    <section>
      <h2>Curtailment (estimate)</h2>
      <p className="sub">
        Each hour's high sustained limit (what plants said they could produce) minus what they produced. Includes
        cutbacks for price as well as grid limits; an estimate, not an official ERCOT figure.
      </p>
      <div className="grid-2">
        {(['solar', 'wind'] as const).map((t) => {
          const d = c.data?.[t]
          return (
            <div className="card" key={t}>
              <h3>{t === 'solar' ? 'Solar' : 'Wind'}</h3>
              <Loadable loading={c.loading} error={c.error} empty={!d}>
                {d && (
                  <>
                    <Stat label="Curtailed, last 30 days" value={`${fmtNum(d.last30_gwh)} GWh`} />
                    <p className="note" style={{ marginTop: 2 }}>
                      {d.share == null ? '' : `${(d.share * 100).toFixed(1)}% of potential output over ${d.days} days`}
                    </p>
                    <BarsChart data={d.series} x="day" y="curtailed_mwh" name="Curtailed" xFormat={fmtShortDay}
                      format={(v) => `${fmtNum(v)} MWh`} yLabel="MWh per day" />
                  </>
                )}
              </Loadable>
            </div>
          )
        })}
      </div>
    </section>
  )
}
