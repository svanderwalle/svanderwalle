import { useEffect, useRef, useState, type ReactNode } from 'react'

export const C = {
  pts: '#3987e5', reb: '#d95926', ast: '#199e70', accent: '#4cc3d9', dim: '#52627a', grid: '#26334a',
  ink: '#e8edf4', soft: '#a3b1c4', surface: '#141d2b', warn: '#e0a43a',
}

/** Measured width, so chart text stays the same size on every screen. */
export function useWidth(): [React.RefObject<HTMLDivElement | null>, number] {
  const ref = useRef<HTMLDivElement>(null)
  const [w, setW] = useState(0)
  useEffect(() => {
    if (!ref.current) return
    const ro = new ResizeObserver((e) => setW(Math.floor(e[0]!.contentRect.width)))
    ro.observe(ref.current)
    return () => ro.disconnect()
  }, [])
  return [ref, w]
}

export function ticks(max: number, count = 4): number[] {
  const step = [1, 2, 5, 10, 20, 25, 50, 100].find((s) => max / s <= count) ?? 100
  return Array.from({ length: Math.floor(max / step) + 1 }, (_, i) => i * step)
}

/** Rectangle with rounded top corners only. */
export function topBar(x: number, y: number, w: number, h: number, r = 4) {
  const q = Math.min(r, w / 2, h)
  return `M${x},${y + h}V${y + q}Q${x},${y} ${x + q},${y}H${x + w - q}Q${x + w},${y} ${x + w},${y + q}V${y + h}Z`
}

export interface Tip { x: number; y: number; body: ReactNode }

export function Tooltip({ tip, width }: { tip: Tip | null; width: number }) {
  if (!tip) return null
  const left = Math.min(Math.max(tip.x, 84), Math.max(width - 84, 84))
  return <div className="tip" role="status" style={{ left, top: tip.y }}>{tip.body}</div>
}

export function Legend({ items }: { items: { color: string; label: string; kind?: 'box' | 'line' | 'ring' }[] }) {
  return (
    <ul className="legend">
      {items.map((i) => <li key={i.label}><span className={`key ${i.kind ?? 'box'}`} style={{ '--k': i.color } as React.CSSProperties} />{i.label}</li>)}
    </ul>
  )
}
