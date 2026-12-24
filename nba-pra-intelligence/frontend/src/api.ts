import { useCallback, useEffect, useRef, useState } from 'react'

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message) }
}

async function read<T>(r: Response): Promise<T> {
  const body: unknown = await r.json().catch(() => null)
  if (r.ok) return body as T
  const d = (body as { detail?: unknown } | null)?.detail
  const text = typeof d === 'string' ? d
    : Array.isArray(d) ? d.map((x: { loc?: unknown[]; msg?: string }) => `${x.loc?.at(-1) ?? ''}: ${x.msg ?? ''}`).join('. ')
    : `The server answered with error ${r.status}.`
  if (r.status === 401) window.dispatchEvent(new Event('signin'))
  throw new ApiError(r.status, text)
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  let r: Response
  try { r = await fetch(`/api${path}`, init) } catch { throw new ApiError(0, 'The app server is not answering. Check that it is still running.') }
  return read<T>(r)
}

export const get = <T,>(path: string) => call<T>(path)
export const post = <T,>(path: string, body: unknown = {}) =>
  call<T>(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
export const upload = <T,>(path: string, file: File) => {
  const f = new FormData()
  f.append('file', file)
  return call<T>(path, { method: 'POST', body: f })
}

/** Fetch that keeps the previous result on screen while the next one loads. */
export function useGet<T>(path: string | null) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<ApiError | null>(null)
  const [loading, setLoading] = useState(path != null)
  const seq = useRef(0)
  const reload = useCallback(async () => {
    if (!path) return
    const n = ++seq.current
    setLoading(true)
    try {
      const d = await get<T>(path)
      if (n === seq.current) { setData(d); setError(null) }
    } catch (e) {
      if (n === seq.current) { setError(e as ApiError); setData(null) }
    } finally {
      if (n === seq.current) setLoading(false)
    }
  }, [path])
  useEffect(() => { void reload() }, [reload])
  return { data, error, loading, reload, setData }
}
