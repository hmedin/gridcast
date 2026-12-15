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
import { LiveRecord } from './components/LiveRecord'
import { Misses } from './components/Misses'
import { PAGE } from './page'

function Footer() {
  return (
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
          <li>Scores: MAPE for demand; MAE in MW, and as a share of installed capacity, for solar and wind.</li>
        </ul>
        <p className="fine">Data: ERCOT (load, fuel mix, prices, forecasts), NOAA HRRR and NWS (weather), EIA (plant locations). Not affiliated with ERCOT.</p>
      </section>
    </footer>
  )
}

function Main() {
  return (
    <>
      <header className="hero">
        <h1>The Texas grid, forecast in public</h1>
        <p className="lede">
          A next-day forecast of Texas demand, solar and wind, built only from public data and scored every day
          against <span className="ercot-word">ERCOT's own</span>. Times are US Central.{' '}
          <a href="/explore">Explore ERCOT and grid data →</a>
        </p>
      </header>
      <Scorecard />
      <LiveRecord />
      <DayAhead />
      <Misses />
      <Outlook />
      <h2 className="section-h" id="context">Grid context</h2>
      <Prices />
      <div className="row">
        <EvHours />
        <Curtailment />
      </div>
    </>
  )
}

function Explore() {
  return (
    <>
      <header className="hero">
        <h1>Explore ERCOT and the Texas grid</h1>
        <p className="lede">
          Live grid data and <span className="ercot-word">ERCOT's own</span> forecasts, to dig into. Times are US Central.{' '}
          <a href="/">← Back to the scorecard</a>
        </p>
      </header>
      <StatusStrip />
      <PriceRisk />
      <TexasMap />
      <RightNow />
      <div className="row">
        <NetLoad />
        <GridTightness />
      </div>
      <ErcotErrors />
      <Batteries />
    </>
  )
}

export default function App() {
  return (
    <>
      <TopBar />
      <main className="page" id="top">
        {PAGE === 'explore' ? <Explore /> : <Main />}
        <Footer />
      </main>
    </>
  )
}
