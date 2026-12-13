import { useApi } from '../api'
import { fmtLongDay } from '../format'
import { Loadable, Panel } from './ui'

interface O { day: string; sentences: string[]; prices_published: boolean }

export function Outlook() {
  const { data, loading, error } = useApi<O>('/api/outlook')
  return (
    <Panel id="outlook" title={data ? `Tomorrow, ${fmtLongDay(data.day)}` : 'Tomorrow'}
      desc="In plain English, from ERCOT's latest forecasts and the day-ahead market.">
      <Loadable loading={loading} error={error} empty={!data?.sentences.length} height={120}>
        {data && (
          <>
            <ul className="outlook">{data.sentences.map((s) => <li key={s}>{s}</li>)}</ul>
            {!data.prices_published && <p className="note">Day-ahead prices for tomorrow are published around 1 PM CT.</p>}
          </>
        )}
      </Loadable>
    </Panel>
  )
}
