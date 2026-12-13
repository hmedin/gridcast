import { Curtailment } from './components/Curtailment'
import { DayAhead } from './components/DayAhead'
import { ErcotErrors } from './components/ErcotErrors'
import { EvHours } from './components/EvHours'
import { GridTightness } from './components/GridTightness'
import { NetLoad } from './components/NetLoad'
import { Outlook } from './components/Outlook'
import { Prices } from './components/Prices'
import { PriceRisk } from './components/PriceRisk'
import { TexasMap } from './components/TexasMap'
import { StatusStrip } from './components/StatusStrip'
import { Batteries, RightNow } from './components/RightNow'
import { Scorecard } from './components/Scorecard'
import { StatusChips } from './components/StatusChips'
import { TopBar } from './components/TopBar'

export default function App() {
  return (
    <>
      <TopBar />
      <main className="page" id="top">
        <header className="hero">
          <h1>The Texas grid, forecast in public</h1>
          <p className="lede">
            A next-day forecast of Texas demand, solar and wind, built only from public data and scored every day
            against <span className="ercot-word">ERCOT's own</span>. Live grid data alongside. Times are US Central.
          </p>
        </header>
        <StatusStrip />
        <div className="row hero-row">
          <Scorecard />
          <Outlook />
        </div>
        <PriceRisk />
        <TexasMap />
        <RightNow />
        <div className="row">
          <NetLoad />
          <GridTightness />
        </div>
        <DayAhead />
        <ErcotErrors />
        <div className="row">
          <Batteries />
          <EvHours />
        </div>
        <Prices />
        <Curtailment />
        <footer className="foot">
          <section id="status" aria-labelledby="status-h">
            <h2 id="status-h">Data status</h2>
            <StatusChips />
          </section>
          <section id="how" aria-labelledby="how-h">
            <h2 id="how-h">How gridcast works</h2>
            <ul>
              <li>Every morning at <b>10:00 CT</b>, gridcast forecasts the next day hour by hour for demand, solar and wind, using only what was public at that moment.</li>
              <li>Inputs are NOAA's HRRR <b>weather forecasts</b> (never observed weather for the target day), ERCOT's history, and where the wind and solar farms are (EIA-860M).</li>
              <li>Each forecast is <b>locked</b>: stored once and never edited. It's graded against what happened and against ERCOT's day-ahead forecast published at the same time, on the same hours.</li>
              <li>Scores: MAPE for demand; MAE in MW, and as a share of installed capacity, for solar and wind. Ranges show where 80% of outcomes should fall.</li>
            </ul>
            <p className="fine">Data: ERCOT (load, fuel mix, prices, forecasts), NOAA HRRR and NWS (weather), EIA (plant locations). Not affiliated with ERCOT.</p>
          </section>
        </footer>
      </main>
    </>
  )
}
