import { useCallback, useEffect, useState } from 'react'

export interface Place { path: string; q: URLSearchParams }
const read = (): Place => ({ path: location.pathname, q: new URLSearchParams(location.search) })

export function usePlace() {
  const [place, setPlace] = useState(read)
  useEffect(() => {
    const f = () => setPlace(read())
    addEventListener('popstate', f)
    return () => removeEventListener('popstate', f)
  }, [])
  const go = useCallback((path: string, change: Record<string, string | null> = {}) => {
    const q = new URLSearchParams(location.search)
    for (const [k, v] of Object.entries(change)) if (v == null) q.delete(k); else q.set(k, v)
    const s = q.toString()
    const moved = path !== location.pathname
    history.pushState(null, '', path + (s ? `?${s}` : ''))
    setPlace(read())
    if (moved) scrollTo(0, 0)
  }, [])
  return { ...place, go }
}
