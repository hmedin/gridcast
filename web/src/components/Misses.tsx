import { TARGETS, TARGET_LABEL, qs, useApi, type MissesByHour, type Target } from '../api'
import { axisMW, fmtNum } from '../format'
import { useChartTheme } from '../theme'
import { useUrlState } from '../urlState'
import { HourChart } from './HourChart'
import { Kpi, Loadable, Panel, Toggle } from './ui'

const signed = (v: number) => `${v >= 0 ? '+' : '−'}${fmtNum(Math.abs(v))} MW`

/** gridcast's and ERCOT's error by hour of day, on the same graded hours. */
export function Misses() {
  const t = useChartTheme()
  const [target, setTarget] = useUrlState<Target>('misses', 'load', TARGETS)
  const { data, loading, error } = useApi<MissesByHour>(`/api/misses-by-hour?${qs({ target, days: 30 })}`)
  const s = data?.summary
  const both = [
    { key: 'gridcast_mae', name: 'gridcast', color: t.gridcast },
    { key: 'ercot_mae', name: 'ERCOT day-ahead', color: t.ercot, dash: true },
  ]
  const bias = [
    { key: 'gridcast_bias', name: 'gridcast', color: t.gridcast },
    { key: 'ercot_bias', name: 'ERCOT day-ahead', color: t.ercot, dash: true },
  ]
  return (
    <Panel id="misses" title="Where each forecast misses" desc="Error by hour of day, last 30 days, on hours both forecasts were graded."
      info={<p>Average miss is the mean absolute error in MW. Bias is forecast minus actual: above zero means the forecast ran high. Only hours with an official ERCOT actual, a locked gridcast forecast and ERCOT's day-ahead forecast are counted.</p>}>
      <div className="controls">
        <Toggle label="Target" options={TARGETS} value={target} onChange={setTarget} format={(v) => TARGET_LABEL[v]} />
      </div>
      <Loadable loading={loading} error={error} empty={!data?.rows.length} height={200}
        emptyText="Fills in as gridcast's locked forecasts are graded (each day posts the next morning).">
        {data && s && (
          <>
            <div className="kpis three">
              <Kpi label="Average miss" value={`${fmtNum(s.gridcast_mae)} vs ${fmtNum(s.ercot_mae)} MW`} sub="gridcast vs ERCOT, per hour" />
              <Kpi label="gridcast bias" value={signed(s.gridcast_bias)} sub={s.gridcast_bias >= 0 ? 'runs high' : 'runs low'} />
              <Kpi label="ERCOT bias" value={signed(s.ercot_bias)} sub={`${data.days} day${data.days > 1 ? 's' : ''}, ${data.hours} hours`} />
            </div>
            <div className="split">
              <div>
                <h3 className="sub">Average miss by hour (MW)</h3>
                <HourChart rows={data.rows} series={both} format={(v) => `${fmtNum(v)} MW`} yFormat={axisMW} />
              </div>
              <div>
                <h3 className="sub">Bias by hour (+ = too high)</h3>
                <HourChart rows={data.rows} series={bias} format={signed} yFormat={axisMW} zeroLine />
              </div>
            </div>
          </>
        )}
      </Loadable>
    </Panel>
  )
}
