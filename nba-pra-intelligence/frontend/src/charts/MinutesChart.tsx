import { useState } from 'react'
import { num, shortDay } from '../format'
import type { PlayerResearch } from '../types'
import { C, Legend, ticks, Tooltip, topBar, useWidth, type Tip } from './base'

/** Actual minutes for the last 20 games, then tonight's projection as a range. Missed games show as breaks. */
export function MinutesChart({ p }: { p: PlayerResearch }) {
  const [ref, w] = useWidth()
  const [tip, setTip] = useState<Tip | null>(null)
  const g = p.last20, avg = p.windows.l20.minutes_mean
  const H = 190, L = 28, R = 74, T = 14, B = 34, max = Math.max(48, ...g.map((x) => x.minutes))
  const y = (v: number) => T + (H - T - B) * (1 - v / max)
  const slot = (w - L - R) / (g.length + 2)
  const bw = Math.min(22, Math.max(slot - 3, 3))
  const every = Math.max(1, Math.ceil(30 / slot))
  const missed = (i: number) => p.absences.filter((a) => a.game_date > (g[i - 1]?.game_date ?? '9') && a.game_date < (g[i]?.game_date ?? '9999')).length
  const cx = L + slot * (g.length + 1.1)
  return (
    <figure className="chart" ref={ref as React.RefObject<HTMLElement | null>}>
      <Legend items={[{ color: C.dim, label: 'Actual minutes' }, { color: C.accent, label: 'Projection, middle 80%', kind: 'line' }, ...(p.absences.length ? [{ color: C.warn, label: 'Games missed', kind: 'line' as const }] : [])]} />
      {w > 0 && (
        <svg width={w} height={H} role="group" aria-label="Minutes in the last 20 games and tonight's projection" onPointerLeave={() => setTip(null)}>
          {ticks(max).map((t) => <g key={t}><line x1={L} x2={w - R} y1={y(t)} y2={y(t)} stroke={C.grid} /><text x={L - 6} y={y(t) + 4} textAnchor="end">{t}</text></g>)}
          {g.map((x, i) => {
            const show = () => setTip({ x: L + slot * (i + 0.5), y: y(x.minutes) - 8, body: <><strong>{num(x.minutes, 0)} minutes</strong><br />{x.home ? 'v' : 'at'} {x.opp}, {shortDay(x.game_date)}<br />{x.pra} PRA{x.overtime ? ', overtime' : ''}</> })
            const n = i > 0 ? missed(i) : 0
            return (
              <g key={x.game_id} tabIndex={0} role="img" className="bar" onPointerEnter={show} onFocus={show} onBlur={() => setTip(null)} aria-label={`${shortDay(x.game_date)}: ${num(x.minutes, 0)} minutes`}>
                <rect x={L + slot * i} y={T} width={slot} height={H - T - B} fill="transparent" />
                <path d={topBar(L + slot * (i + 0.5) - bw / 2, y(x.minutes), bw, y(0) - y(x.minutes))} fill={C.dim} />
                {n > 0 && <><line x1={L + slot * i} x2={L + slot * i} y1={T + 8} y2={y(0)} stroke={C.warn} strokeWidth={1.5} /><text x={L + slot * i} y={T + 4} textAnchor="middle">{n}</text></>}
                {i % every === 0 && <text x={L + slot * (i + 0.5)} y={H - 16} textAnchor="middle" className="faint">{shortDay(x.game_date)}</text>}
              </g>
            )
          })}
          {avg != null && <><line x1={L} x2={w - R} y1={y(avg)} y2={y(avg)} stroke={C.soft} strokeWidth={1.5} strokeDasharray="6 4" pointerEvents="none" /><text x={w - R + 4} y={y(avg) + (Math.abs(y(avg) - y(p.minutes)) < 14 && avg <= p.minutes ? 14 : 4)}>Avg {num(avg)}</text></>}
          {p.minutes_range && <line x1={cx} x2={cx} y1={y(p.minutes_range[1])} y2={y(p.minutes_range[0])} stroke={C.accent} strokeWidth={3} strokeLinecap="round" />}
          <circle cx={cx} cy={y(p.minutes)} r={5} fill={C.accent} stroke={C.surface} strokeWidth={2} />
          <text x={w - R + 4} y={y(p.minutes) + (avg != null && Math.abs(y(avg) - y(p.minutes)) < 14 && avg > p.minutes ? 14 : avg != null && Math.abs(y(avg) - y(p.minutes)) < 14 ? -4 : 4)} className="strong">Proj {num(p.minutes)}</text>
          <text x={cx} y={H - 16} textAnchor="middle" className="strong">Next</text>
        </svg>
      )}
      <Tooltip tip={tip} width={w} />
    </figure>
  )
}
