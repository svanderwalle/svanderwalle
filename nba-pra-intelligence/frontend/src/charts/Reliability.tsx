import { useState } from 'react'
import { pct } from '../format'
import { C, Legend, Tooltip, useWidth, type Tip } from './base'

interface Pt { bucket: string; mean_p: number | null; observed: number | null; ci_low: number | null; ci_high: number | null; n: number; supported?: boolean }

/** Predicted against observed. On the diagonal means the percentages can be taken at face value. */
export function Reliability({ points }: { points: Pt[] }) {
  const [ref, w] = useWidth()
  const [tip, setTip] = useState<Tip | null>(null)
  const S = Math.min(w, 420), L = 40, B = 40, T = 8, lo = 0.4
  const x = (v: number) => L + ((v - lo) / (1 - lo)) * (S - L - 10), y = (v: number) => T + (1 - (v - lo) / (1 - lo)) * (S - T - B)
  const shown = points.filter((p) => p.n > 0 && p.mean_p != null && p.observed != null)
  return (
    <figure className="chart" ref={ref as React.RefObject<HTMLElement | null>}>
      <Legend items={[{ color: C.accent, label: 'Observed rate with 95% range' }, { color: C.soft, label: 'Perfect calibration', kind: 'line' }]} />
      {w > 0 && (
        <svg width={S} height={S} role="group" aria-label="Predicted against observed hit rates" onPointerLeave={() => setTip(null)}>
          {[0.4, 0.6, 0.8, 1].map((t) => <g key={t}><line x1={L} x2={S - 10} y1={y(t)} y2={y(t)} stroke={C.grid} /><text x={L - 6} y={y(t) + 4} textAnchor="end">{t * 100}%</text><text x={x(t)} y={S - B + 16} textAnchor="middle">{t * 100}%</text></g>)}
          <text x={(L + S) / 2} y={S - 6} textAnchor="middle">Forecast chance</text>
          <line x1={x(lo)} y1={y(lo)} x2={x(1)} y2={y(1)} stroke={C.soft} strokeDasharray="6 4" strokeWidth={1.5} />
          {shown.map((p) => {
            const show = () => setTip({ x: x(p.mean_p!), y: y(p.observed!) - 12, body: <><strong>{pct(p.observed)} happened</strong><br />{pct(p.mean_p)} forecast<br />{p.n} player-games</> })
            return (
              <g key={p.bucket} tabIndex={0} role="img" onPointerEnter={show} onFocus={show} onBlur={() => setTip(null)} aria-label={`Forecast ${pct(p.mean_p)}, observed ${pct(p.observed)} over ${p.n} player-games`}>
                <circle cx={x(p.mean_p!)} cy={y(p.observed!)} r={14} fill="transparent" />
                <line x1={x(p.mean_p!)} x2={x(p.mean_p!)} y1={y(Math.max(p.ci_low!, lo))} y2={y(p.ci_high!)} stroke={C.accent} strokeWidth={2} />
                <circle cx={x(p.mean_p!)} cy={y(p.observed!)} r={5} fill={p.supported === false ? C.surface : C.accent} stroke={p.supported === false ? C.accent : C.surface} strokeWidth={2} />
              </g>
            )
          })}
        </svg>
      )}
      <Tooltip tip={tip} width={S} />
    </figure>
  )
}
