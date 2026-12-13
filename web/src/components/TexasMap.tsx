import { useEffect, useMemo, useState } from 'react'
import { useUrlState } from '../urlState'
import { useApi, type MapFarm, type TexasMap as TM } from '../api'
import { fmtGW, fmtNum, fmtPrice } from '../format'
import { useChartTheme } from '../theme'
import { TEXAS } from '../texasOutline'
import { Loadable, Panel, Toggle } from './ui'

type Layer = 'wind' | 'solar' | 'temp' | 'prices'
const LAYERS: readonly Layer[] = ['wind', 'solar', 'temp', 'prices']
const LAYER_LABEL: Record<Layer, string> = { wind: 'Wind', solar: 'Solar', temp: 'Temperature', prices: 'Prices now' }

// Sequential ramps, one hue each, light -> dark (blue from the palette; orange is the
// second sequential context, stepped from the palette's slot-2 orange).
const BLUE = ['#cce3fd', '#9dc8f7', '#6aabf1', '#338ced', '#2370cd', '#1757ac', '#0e3d7e']
const ORANGE = ['#fde4d4', '#fbc3a1', '#f89c68', '#f47230', '#d95a1b', '#ad4612', '#7c320d']

const hex = (h: string) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16))
function ramp(stops: string[], f: number): string {
  const x = Math.min(1, Math.max(0, f)) * (stops.length - 1)
  const i = Math.min(stops.length - 2, Math.floor(x))
  const a = hex(stops[i])
  const b = hex(stops[i + 1])
  const k = x - i
  return `rgb(${a.map((v, j) => Math.round(v + (b[j] - v) * k)).join(',')})`
}
function diverge(neg: string, mid: string, pos: string, f: number): string {
  // f in [-1, 1]; grey at 0
  return f < 0 ? ramp([mid, neg], -f) : ramp([mid, pos], f)
}

// Equirectangular projection scaled for Texas's latitude: honest enough at state scale.
const LAT0 = 31.2
const KX = Math.cos((LAT0 * Math.PI) / 180)
const ring = TEXAS[0]
const minX = Math.min(...ring.map((p) => p[0] * KX))
const maxX = Math.max(...ring.map((p) => p[0] * KX))
const minY = Math.min(...ring.map((p) => -p[1]))
const maxY = Math.max(...ring.map((p) => -p[1]))
const S = 100
const W = (maxX - minX) * S
const H = (maxY - minY) * S
const px = (lon: number, lat: number): [number, number] => [(lon * KX - minX) * S, (-lat - minY) * S]
const OUTLINE = TEXAS.map((r) => 'M' + r.map(([lo, la]) => px(lo, la).map((v) => v.toFixed(1)).join(',')).join('L') + 'Z').join('')

const CITIES: [string, number, number][] = [
  ['Houston', 29.76, -95.37], ['Dallas', 32.78, -96.8], ['San Antonio', 29.42, -98.49], ['Austin', 30.27, -97.74],
  ['El Paso', 31.76, -106.49], ['Midland', 31.99, -102.08], ['Amarillo', 35.22, -101.83], ['Corpus Christi', 27.8, -97.4],
]

const WIND_MAX = 14 // m/s, top of the colour scale (turbines near full output)
const GHI_MAX = 900 // W/m2

export function TexasMap() {
  const t = useChartTheme()
  const { data, loading, error } = useApi<TM>('/api/map')
  const [layer, setLayer] = useUrlState<Layer>('layer', 'wind', LAYERS)
  const [hour, setHour] = useState(15)
  const [playing, setPlaying] = useState(false)
  const [hover, setHover] = useState<string | null>(null)
  const n = data?.hours.length ?? 0

  useEffect(() => {
    if (!playing || !n) return
    const id = window.setInterval(() => setHour((h) => (h + 1) % n), 650)
    return () => window.clearInterval(id)
  }, [playing, n])

  const at = (pt: string, key: 'wind' | 'ghi' | 'temp_f') => data?.weather[pt]?.[key]?.[hour] ?? null
  const fleet = useMemo(() => {
    if (!data) return null
    const sum = (type: 'wind' | 'solar', key: 'wind' | 'ghi') => {
      let w = 0, v = 0, mw = 0
      for (const f of data.farms) {
        if (f.type !== type) continue
        mw += f.mw
        const x = data.weather[f.point]?.[key]?.[hour]
        if (x != null) { w += f.mw; v += f.mw * x }
      }
      return { mean: w ? v / w : null, mw }
    }
    return { wind: sum('wind', 'wind'), solar: sum('solar', 'ghi') }
  }, [data, hour])

  const r = (mw: number) => Math.max(3, Math.sqrt(mw) * 0.62)
  const farmFill = (f: MapFarm) => {
    if (layer === 'wind' && f.type === 'wind') { const v = at(f.point, 'wind'); return v == null ? t.grid : ramp(BLUE, v / WIND_MAX) }
    if (layer === 'solar' && f.type === 'solar') { const v = at(f.point, 'ghi'); return v == null ? t.grid : ramp(ORANGE, v / GHI_MAX) }
    return null
  }
  const hovered = hover ? data?.farms.find((f) => `f${f.id}${f.type}` === hover) ?? null : null
  const hoveredPoint = hover?.startsWith('p:') ? data?.points.find((p) => `p:${p.name}` === hover) ?? null : null
  const hoveredHub = hover?.startsWith('h:') ? data?.hubs.find((h) => `h:${h.code}` === hover) ?? null : null

  let readout = layer === 'prices' ? 'Real-time price at each trading hub, latest 15 minutes. Hover or tap a hub.' : 'Hover or tap a plant or point for its forecast.'
  if (hovered) {
    const v = hovered.type === 'wind' ? at(hovered.point, 'wind') : at(hovered.point, 'ghi')
    readout = `${hovered.name} · ${hovered.type} · ${fmtNum(hovered.mw)} MW · forecast ${v == null ? 'n/a' : hovered.type === 'wind' ? `${fmtNum(v, 1)} m/s wind` : `${fmtNum(v)} W/m² sun`}`
  } else if (hoveredPoint) {
    readout = `${hoveredPoint.name.replace(/_/g, ' ')} · ${fmtNum(at(hoveredPoint.name, 'temp_f'), 0)}°F forecast`
  } else if (hoveredHub) {
    readout = `${hoveredHub.name} hub · ${fmtPrice(hoveredHub.price)}/MWh real-time`
  }

  const hourLabel = data?.labels[hour] ?? ''
  return (
    <Panel id="map" title="The Texas grid, mapped" className="map-panel"
      desc="Wind and solar plants, sized by capacity and lit by tomorrow's weather forecast."
      info={<>
        <p>Plants: every operating wind and solar plant in ERCOT from EIA's monthly generator inventory (EIA-860M), sized by capacity. Each takes the HRRR forecast (NOAA's high-resolution weather model) at its nearest of gridcast's 40 weather points, so plants near one point share a colour.</p>
        <p>Wind is forecast speed at turbine height (80 m); turbines reach full output around {WIND_MAX} m/s. Solar is forecast sunlight at the ground. Temperature colours run blue below 65°F and red above it, the point where heating and cooling demand are lowest.</p>
        <p>Hubs are averages over many grid nodes; each is drawn at a representative city. No transmission lines are drawn: real network topology isn't public in a usable form, and guessing it would mislead.</p>
      </>}>
      <Loadable loading={loading} error={error} empty={!data?.farms.length} height={420}>
        {data && (
          <div className="map-wrap">
            <div className="map-svg">
              <svg viewBox={`-8 -8 ${W + 16} ${H + 16}`} role="img" aria-label={`Map of Texas showing ${layer} for ${hourLabel}`}
                onMouseLeave={() => setHover(null)}>
                <path d={OUTLINE} className="tx-land" />
                {layer !== 'prices' && CITIES.map(([name, la, lo]) => {
                  const [x, y] = px(lo, la)
                  return <g key={name} className="tx-city"><circle cx={x} cy={y} r={3} /><text x={x + 7} y={y + 6}>{name}</text></g>
                })}
                {(layer === 'wind' || layer === 'solar') && [...data.farms]
                  .sort((a, b) => Number(a.type === layer) - Number(b.type === layer) || b.mw - a.mw)
                  .map((f) => {
                    const [x, y] = px(f.lon, f.lat)
                    const fill = farmFill(f)
                    const key = `f${f.id}${f.type}`
                    return (
                      <circle key={key} cx={x} cy={y} r={r(f.mw)} className={fill ? 'tx-farm on' : 'tx-farm off'}
                        style={fill ? { fill } : undefined} onMouseEnter={() => setHover(key)} onClick={() => setHover(key)} />
                    )
                  })}
                {layer === 'temp' && data.points.map((p) => {
                  const v = at(p.name, 'temp_f')
                  const [x, y] = px(p.lon, p.lat)
                  const fill = v == null ? t.grid : diverge(t.divNeg, t.divMid, t.divPos, (v - 65) / 30)
                  return (
                    <g key={p.name} onMouseEnter={() => setHover(`p:${p.name}`)} onClick={() => setHover(`p:${p.name}`)}>
                      <circle cx={x} cy={y} r={19} className="tx-point" style={{ fill }} />
                      <text x={x} y={y + 6} className="tx-point-label">{v == null ? '' : Math.round(v)}</text>
                    </g>
                  )
                })}
                {layer === 'prices' && data.hubs.map((h) => {
                  const [x, y] = px(h.lon, h.lat)
                  return (
                    <g key={h.code} onMouseEnter={() => setHover(`h:${h.code}`)} onClick={() => setHover(`h:${h.code}`)} className="tx-hub">
                      <circle cx={x} cy={y} r={44} />
                      <text x={x} y={y + 2}>{fmtPrice(h.price)}</text>
                      <text x={x} y={y + 22} className="tx-hub-name">{h.name.split(' ')[0].replace('Dallas–Fort', 'North')}</text>
                    </g>
                  )
                })}
              </svg>
            </div>
            <div className="map-side">
              <Toggle value={layer} onChange={(v) => { setLayer(v); setHover(null) }} options={LAYERS} format={(v) => LAYER_LABEL[v]} label="Map layer" />
              {layer !== 'prices' && (
                <div className="scrub">
                  <div className="scrub-top">
                    <button type="button" className="play" onClick={() => setPlaying((p) => !p)} aria-label={playing ? 'Pause' : 'Play through the day'}>
                      {playing ? '❚❚' : '▶'}
                    </button>
                    <span className="scrub-time">Tomorrow, <b>{hourLabel}</b></span>
                  </div>
                  <input type="range" min={0} max={Math.max(0, n - 1)} value={hour} aria-label="Hour of tomorrow"
                    onChange={(e) => { setPlaying(false); setHour(Number(e.target.value)) }} />
                </div>
              )}
              {layer === 'wind' && fleet && (
                <div className="kpis two">
                  <div className="kpi"><div className="k">Fleet wind speed</div><div className="v">{fmtNum(fleet.wind.mean, 1)} m/s</div><div className="s">capacity-weighted</div></div>
                  <div className="kpi"><div className="k">Wind fleet</div><div className="v">{fmtGW(fleet.wind.mw)}</div><div className="s">installed</div></div>
                </div>
              )}
              {layer === 'solar' && fleet && (
                <div className="kpis two">
                  <div className="kpi"><div className="k">Fleet sunlight</div><div className="v">{fmtNum(fleet.solar.mean)} W/m²</div><div className="s">capacity-weighted</div></div>
                  <div className="kpi"><div className="k">Solar fleet</div><div className="v">{fmtGW(fleet.solar.mw)}</div><div className="s">installed</div></div>
                </div>
              )}
              <div className="map-legend">
                {layer === 'wind' && <><span>0</span><span className="ramp" style={{ background: `linear-gradient(90deg, ${BLUE.join(',')})` }} /><span>{WIND_MAX}+ m/s</span></>}
                {layer === 'solar' && <><span>0</span><span className="ramp" style={{ background: `linear-gradient(90deg, ${ORANGE.join(',')})` }} /><span>{GHI_MAX}+ W/m²</span></>}
                {layer === 'temp' && <><span>35°F</span><span className="ramp" style={{ background: `linear-gradient(90deg, ${t.divNeg}, ${t.divMid}, ${t.divPos})` }} /><span>95°F</span></>}
                {(layer === 'wind' || layer === 'solar') && <span className="map-size">circle size = MW</span>}
              </div>
              {layer === 'prices' && data.hubs.length > 0 && (
                <table className="hub-table">
                  <thead><tr><th>Hub</th><th>$/MWh</th><th>vs cheapest</th></tr></thead>
                  <tbody>
                    {[...data.hubs].sort((a, b) => (b.price ?? 0) - (a.price ?? 0)).map((h) => {
                      const low = Math.min(...data.hubs.map((x) => x.price ?? Infinity))
                      return (
                        <tr key={h.code}><td>{h.name}</td><td>{fmtPrice(h.price)}</td>
                          <td>{h.price == null ? '' : `+${fmtPrice(h.price - low)}`}</td></tr>
                      )
                    })}
                  </tbody>
                </table>
              )}
              <p className="map-readout" aria-live="polite">{readout}</p>
            </div>
          </div>
        )}
      </Loadable>
    </Panel>
  )
}
