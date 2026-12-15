import { useEffect, useState, useSyncExternalStore } from 'react'

/** Chart colours from the validated palette. Light and dark are each chosen, not flipped. */
export interface ChartTheme {
  dark: boolean
  panel: string
  ink: string
  ink2: string
  grid: string
  axis: string
  ercot: string // slot 2, dashed
  gridcast: string // slot 3
  bar: string // slot 1
  barMuted: string // lighter/darker step of slot 1, for non-highlighted bars
  barStrong: string // emphasis step of slot 1
  alt: string // slot 4 (yellow): a second series beside slot 1 that isn't gridcast or ERCOT
  fuel: Record<string, string>
  // Diverging pair from the palette: blue <-> red with a neutral grey midpoint.
  divNeg: string
  divMid: string
  divPos: string
}

// Stacking order bottom -> top; adjacent coloured pairs validated for colour-blind
// separation in both modes (coal, nuclear, wind, gas, solar, storage). Gas and wind
// avoid ERCOT's orange and gridcast's aqua; "other + hydro" (~0.1 GW) is neutral grey.
export const FUELS = ['coal_and_lignite', 'nuclear', 'wind', 'natural_gas', 'solar', 'power_storage', 'other'] as const
export const FUEL_LABEL: Record<string, string> = {
  coal_and_lignite: 'Coal',
  nuclear: 'Nuclear',
  natural_gas: 'Gas',
  other: 'Other + hydro',
  wind: 'Wind',
  solar: 'Solar',
  power_storage: 'Batteries',
}

export const LIGHT: ChartTheme = {
  dark: false,
  panel: '#ffffff',
  ink: '#191919',
  ink2: '#5f6368',
  grid: '#eceef1',
  axis: '#c9cdd2',
  ercot: '#f47230',
  gridcast: '#00b894',
  bar: '#257de0',
  barMuted: '#b6d5f8',
  barStrong: '#1757ac',
  alt: '#f2a600',
  fuel: {
    coal_and_lignite: '#ec4647',
    nuclear: '#6a4ce2',
    natural_gas: '#257de0',
    other: '#9aa0a6',
    wind: '#008a17',
    solar: '#f2a600',
    power_storage: '#ee7fac',
  },
  divNeg: '#257de0',
  divMid: '#efefef',
  divPos: '#ec4647',
}
export const DARK: ChartTheme = {
  dark: true,
  panel: '#14171c',
  ink: '#eef0f2',
  ink2: '#a3a9b1',
  grid: '#232830',
  axis: '#3a414b',
  ercot: '#e76624',
  gridcast: '#00a888',
  bar: '#338ced',
  barMuted: '#1b4a7e',
  barStrong: '#84b9f3',
  alt: '#d28e05',
  fuel: {
    coal_and_lignite: '#eb6263',
    nuclear: '#9887ef',
    natural_gas: '#338ced',
    other: '#6b7280',
    wind: '#0aac23',
    solar: '#d28e05',
    power_storage: '#e24d8b',
  },
  divNeg: '#338ced',
  divMid: '#383838',
  divPos: '#eb6263',
}

function useMedia(query: string): boolean {
  const [match, setMatch] = useState(() => window.matchMedia(query).matches)
  useEffect(() => {
    const m = window.matchMedia(query)
    const on = (e: MediaQueryListEvent) => setMatch(e.matches)
    m.addEventListener('change', on)
    return () => m.removeEventListener('change', on)
  }, [query])
  return match
}

/* ---------- light / dark / auto ---------- */

export type ThemeMode = 'auto' | 'light' | 'dark'
const KEY = 'gridcast-theme'
const readMode = (): ThemeMode => {
  const v = typeof localStorage !== 'undefined' ? localStorage.getItem(KEY) : null
  return v === 'light' || v === 'dark' ? v : 'auto'
}
let mode: ThemeMode = readMode()
const modeListeners = new Set<() => void>()
const apply = () => {
  if (mode === 'auto') document.documentElement.removeAttribute('data-theme')
  else document.documentElement.setAttribute('data-theme', mode)
}
apply() // before first paint, so there's no flash of the wrong theme

export function setThemeMode(m: ThemeMode) {
  mode = m
  if (m === 'auto') localStorage.removeItem(KEY)
  else localStorage.setItem(KEY, m)
  apply()
  modeListeners.forEach((l) => l())
}

export function useThemeMode(): ThemeMode {
  return useSyncExternalStore(
    (l) => {
      modeListeners.add(l)
      return () => modeListeners.delete(l)
    },
    () => mode,
  )
}

export const useChartTheme = (): ChartTheme => {
  const m = useThemeMode()
  const systemDark = useMedia('(prefers-color-scheme: dark)')
  return m === 'dark' || (m === 'auto' && systemDark) ? DARK : LIGHT
}
export const useIsMobile = (): boolean => useMedia('(max-width: 720px)')
