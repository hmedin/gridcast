import { Curtailment } from './components/Curtailment'
import { DayAhead } from './components/DayAhead'
import { ErcotErrors } from './components/ErcotErrors'
import { EvHours } from './components/EvHours'
import { GridTightness } from './components/GridTightness'
import { NetLoad } from './components/NetLoad'
import { Outlook } from './components/Outlook'
import { Prices } from './components/Prices'
import { RightNow } from './components/RightNow'
import { StatusChips } from './components/StatusChips'

export default function App() {
  return (
    <main className="page">
      <header>
        <p className="eyebrow">gridcast · hmedin.dev</p>
        <h1>The Texas grid, forecast in public</h1>
        <p className="lede">
          ERCOT's grid, live, with a next-day forecast built only from public data and scored every day against ERCOT's
          own. Times are US Central.
        </p>
        <StatusChips />
      </header>
      <Outlook />
      <RightNow />
      <NetLoad />
      <GridTightness />
      <DayAhead />
      <ErcotErrors />
      <EvHours />
      <Prices />
      <Curtailment />
      <footer>
        Data: ERCOT (load, fuel mix, prices, forecasts), NOAA HRRR and NWS (weather). Forecasts are locked at 10:00 CT the
        day before and never edited.
      </footer>
    </main>
  )
}
