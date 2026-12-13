import { useState } from 'react'
import { BASIS_LABEL, TARGETS, TARGET_LABEL, qs, useApi, type Basis, type ErcotErrors as EE, type Target } from '../api'
import { fmtLongDay, fmtNum } from '../format'
import { useChartTheme } from '../theme'
import { BarsChart, TimeChart } from './charts'
import { Kpi, Loadable, Panel, Toggle } from './ui'

const signed = (v: number) => `${v >= 0 ? '+' : '−'}${fmtNum(Math.abs(v))} MW`

export function ErcotErrors() {
  const t = useChartTheme()
  const [target, setTarget] = useState<Target>('solar')
  const [basisPick, setBasis] = useState<Basis>('output')
  const basis: Basis = target === 'load' ? 'output' : basisPick
  const { data, loading, error } = useApi<EE>(`/api/ercot-errors?${qs({ target, days: 30, basis })}`)
  const why = useApi<{ days: { day: string; text: string }[] }>(`/api/explain?${qs({ target, days: 7 })}`)
  const worst = data?.by_hour.length ? data.by_hour.reduce((a, b) => (b.mae > a.mae ? b : a)) : null
  return (
    <Panel id="ercot-errors" title="Where ERCOT's forecast misses"
      desc="ERCOT's day-ahead forecast minus what actually happened, last 30 days. Above zero, ERCOT expected more than showed up; below zero, less. Patterns here are where an independent forecast has the most room to win.">
      <div className="controls">
        <Toggle label="Target" options={TARGETS} value={target} onChange={setTarget} format={(v) => TARGET_LABEL[v]} />
        {target !== 'load' && (
          <Toggle label="Compare with" options={['output', 'potential'] as const} value={basis} onChange={setBasis} format={(v) => BASIS_LABEL[v]} />
        )}
      </div>
      <Loadable loading={loading} error={error} empty={!data?.rows.length} height={420}>
        {data && (
          <>
            <div className="kpis three">
              <Kpi label="Average miss" value={`${fmtNum(data.mae_mw)} MW`} sub="mean absolute error per hour" />
              <Kpi label="Bias" value={data.bias_mw != null ? signed(data.bias_mw) : 'n/a'}
                sub={data.bias_mw == null ? undefined : data.bias_mw >= 0 ? 'forecast runs high on average' : 'forecast runs low on average'} />
              <Kpi label="Hardest hour" value={worst ? worst.label : 'n/a'} sub={worst ? `misses by ${fmtNum(worst.mae)} MW on average` : undefined} />
            </div>
            {why.data && why.data.days.length > 0 && (
              <>
                <h3>Why it missed, recent days</h3>
                <ul className="outlook">
                  {why.data.days.map((d) => <li key={d.day}><b>{fmtLongDay(d.day)}:</b> {d.text}</li>)}
                </ul>
              </>
            )}
            <h3>Average miss by hour of day</h3>
            <BarsChart data={data.by_hour} x="label" y="bias" name="Average forecast minus actual" zeroLine
              format={signed} height={200} />
            <h3 style={{ marginTop: 16 }}>Every hour</h3>
            <TimeChart data={data.rows} x="hour" zeroLine height={200} format={signed}
              series={[{ key: 'err', name: 'ERCOT day-ahead minus actual', color: t.ercot, kind: 'line', width: 1.25 }]} />
            {target !== 'load' && basis === 'output' && (
              <p className="note">
                Much of this is curtailment, not a forecasting mistake: ERCOT forecasts what the {target} fleet could
                produce, but delivered output is after cutbacks. Switch to <b>Could have produced</b> to compare against
                potential output instead.
              </p>
            )}
            {target !== 'load' && basis === 'potential' && (
              <p className="note">Compared with what the fleet could have produced: the larger of delivered output and ERCOT's high sustained limit each hour.</p>
            )}
          </>
        )}
      </Loadable>
    </Panel>
  )
}
