import { useState } from 'react'
import { pct } from '../format'
import type { Quantiles } from '../types'
import { C, Legend, Tooltip, useWidth, type Tip } from './base'

/** Forecast chance of every exact PRA total, split at the chosen milestone. */
export function Distribution({ pmf, threshold, quantiles }: { pmf: number[]; threshold: number; quantiles: Quantiles }) {
  const [ref, w] = useWidth()
  const [tip, setTip] = useState<Tip | null>(null)
  let c = 0
  const cum = pmf.map((x) => (c += x))
  const lo = Math.max(0, cum.findIndex((x) => x > 0.004) - 1), hi = Math.max(threshold + 3, cum.findIndex((x) => x > 0.996) + 1)
  const v = pmf.slice(lo, hi + 1)
  const H = 190, T = 30, B = 24, slot = w / v.length, max = Math.max(...v)
  const x = (k: number) => (k - lo + 0.5) * slot
  const above = pmf.slice(threshold).reduce((a, b) => a + b, 0)
  return (
    <figure className="chart" ref={ref as React.RefObject<HTMLElement | null>}>
      <Legend items={[{ color: C.accent, label: `${threshold} or more: ${pct(above)}` }, { color: C.dim, label: `Below ${threshold}: ${(100 - parseFloat(pct(above))).toFixed(1)}%` }]} />
      {w > 0 && (
        <svg width={w} height={H} role="img" aria-label={`Forecast PRA. Middle 80% from ${quantiles['10']} to ${quantiles['90']}, median ${quantiles['50']}. Chance of ${threshold} or more ${pct(above)}.`}
          onPointerMove={(e) => {
            const k = Math.min(hi, Math.max(lo, Math.floor((e.clientX - e.currentTarget.getBoundingClientRect().left) / slot) + lo))
            setTip({ x: x(k), y: T, body: <><strong>{k} PRA</strong><br />Exactly {k}: {pct(pmf[k] ?? 0)}<br />{k} or more: {pct(1 - (cum[k - 1] ?? 0))}</> })
          }} onPointerLeave={() => setTip(null)}>
          {v.map((p, i) => <rect key={i} x={i * slot + 0.75} width={Math.max(slot - 1.5, 1)} y={T + (H - T - B) * (1 - p / max)} height={(H - T - B) * (p / max)} fill={lo + i >= threshold ? C.accent : C.dim} rx={1.5} />)}
          <line x1={0} x2={w} y1={H - B} y2={H - B} stroke={C.grid} />
          {(['10', '50', '90'] as const).map((q) => <g key={q}><line x1={x(quantiles[q])} x2={x(quantiles[q])} y1={T - 8} y2={H - B} stroke={C.ink} strokeWidth={1} opacity={0.55} /><text x={x(quantiles[q])} y={T - 13} textAnchor="middle" className="strong">{q === '50' ? 'median ' : q === '10' ? 'low ' : 'high '}{quantiles[q]}</text></g>)}
          {Array.from({ length: Math.floor(hi / 10) + 1 }, (_, i) => i * 10).filter((t) => t >= lo).map((t) => <text key={t} x={Math.max(x(t), 8)} y={H - 8} textAnchor="middle">{t}</text>)}
        </svg>
      )}
      <Tooltip tip={tip} width={w} />
    </figure>
  )
}
