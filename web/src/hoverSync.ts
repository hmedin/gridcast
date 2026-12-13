import { useSyncExternalStore } from 'react'

/** The hour being hovered on any time chart, shared so every other chart can mark it. */
let hovered: { t: number; source: string } | null = null
const listeners = new Set<() => void>()

export function setHovered(next: { t: number; source: string } | null) {
  if (next?.t === hovered?.t && next?.source === hovered?.source) return
  hovered = next
  listeners.forEach((l) => l())
}

export function useHovered() {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l)
      return () => listeners.delete(l)
    },
    () => hovered,
  )
}
