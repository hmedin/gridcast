import { useCallback, useState } from 'react'

/** State kept in the page's query string, so a view (target, range, layer...) can be
 * shared as a link. Unknown or invalid values fall back to ``initial``. Uses
 * replaceState, so toggling doesn't flood the back button. */
export function useUrlState<T extends string | number>(
  key: string,
  initial: T,
  allowed?: readonly T[],
): [T, (v: T) => void] {
  const [value, setValue] = useState<T>(() => {
    const raw = new URLSearchParams(window.location.search).get(key)
    if (raw == null) return initial
    const parsed = (typeof initial === 'number' ? Number(raw) : raw) as T
    if (typeof parsed === 'number' && Number.isNaN(parsed)) return initial
    return !allowed || allowed.includes(parsed) ? parsed : initial
  })
  const set = useCallback(
    (v: T) => {
      setValue(v)
      const params = new URLSearchParams(window.location.search)
      if (v === initial) params.delete(key)
      else params.set(key, String(v))
      const q = params.toString()
      window.history.replaceState(null, '', `${window.location.pathname}${q ? `?${q}` : ''}${window.location.hash}`)
    },
    [key, initial],
  )
  return [value, set]
}
