import { useEffect, useState } from 'react'

/** Chart colours from the validated palette. Light and dark are each chosen, not flipped. */
export interface ChartTheme {
  surface: string
  ink: string
  ink2: string
  grid: string
  axis: string
  series: [string, string, string] // actual/ercot, ercot/gridcast...: fixed slot per entity
  emphasis: string
  muted: string
}

export const LIGHT: ChartTheme = {
  surface: '#ffffff',
  ink: '#191919',
  ink2: '#666666',
  grid: '#e7e7e7',
  axis: '#c2c2c2',
  series: ['#257de0', '#f47230', '#00b894'],
  emphasis: '#1757ac',
  muted: '#9dc8f7',
}
export const DARK: ChartTheme = {
  surface: '#191919',
  ink: '#efefef',
  ink2: '#9c9c9c',
  grid: '#303030',
  axis: '#474747',
  series: ['#338ced', '#e76624', '#00a888'],
  emphasis: '#84b9f3',
  muted: '#1b64be',
}

const query = '(prefers-color-scheme: dark)'

export function useChartTheme(): ChartTheme {
  const [dark, setDark] = useState(() => window.matchMedia(query).matches)
  useEffect(() => {
    const m = window.matchMedia(query)
    const on = (e: MediaQueryListEvent) => setDark(e.matches)
    m.addEventListener('change', on)
    return () => m.removeEventListener('change', on)
  }, [])
  return dark ? DARK : LIGHT
}

/** Each entity keeps its slot everywhere, whatever else is on the chart. */
export const SLOT = { actual: 0, ercot: 1, gridcast: 2 } as const
