import { Curtailment } from './components/Curtailment'
import { EvHours } from './components/EvHours'
import { ForecastVsActual } from './components/ForecastVsActual'
import { NegativePrices } from './components/NegativePrices'
import { Scorecard } from './components/Scorecard'
import { StatusBar } from './components/StatusBar'

export default function App() {
  return (
    <main className="page">
      <header>
        <h1>gridcast</h1>
        <p className="lede">
          Can a model built only on public data forecast the Texas grid as well as ERCOT? Every morning we lock a
          forecast for the next day by 10:00 CT and grade it against what happened and against ERCOT's day-ahead
          forecast.
        </p>
        <StatusBar />
      </header>
      <Scorecard />
      <ForecastVsActual />
      <Curtailment />
      <NegativePrices />
      <EvHours />
      <footer>Data: ERCOT, NOAA HRRR, NWS. Times in US Central.</footer>
    </main>
  )
}
