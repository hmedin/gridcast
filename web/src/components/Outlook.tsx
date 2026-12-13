import { useApi } from '../api'
import { fmtLongDay } from '../format'
import { Loadable, Panel, Rich } from './ui'

interface O { day: string; sentences: string[]; prices_published: boolean }

export function Outlook() {
  const { data, loading, error } = useApi<O>('/api/outlook')
  return (
    <Panel id="outlook" className="outlook-card" title={data ? `Tomorrow, ${fmtLongDay(data.day)}` : 'Tomorrow'}
      desc="In plain English."
      info={<p>Built from ERCOT's latest load, solar and wind forecasts and the day-ahead market. Once gridcast issues live forecasts, they'll be used here.</p>}>
      <Loadable loading={loading} error={error} empty={!data?.sentences.length} height={120}>
        {data && (
          <>
            <ul className="outlook">{data.sentences.map((s) => <li key={s}><Rich text={s} /></li>)}</ul>
            {!data.prices_published && <p className="note">Day-ahead prices for tomorrow are published around 1 PM CT.</p>}
          </>
        )}
      </Loadable>
    </Panel>
  )
}
