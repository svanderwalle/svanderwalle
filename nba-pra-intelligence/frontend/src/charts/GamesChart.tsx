import { useState } from 'react'
import { num, shortDay } from '../format'
import type { PlayedGame } from '../types'
import { C, Legend, ticks, Tooltip, topBar, useWidth, type Tip } from './base'

const PARTS = [['pts', C.pts, 'Points'], ['reb', C.reb, 'Rebounds'], ['ast', C.ast, 'Assists']] as const

/** Stacked points, rebounds and assists for actual games, against the chosen milestone. */
export function GamesChart({ games, threshold, average, label }: { games: PlayedGame[]; threshold: number; average?: number | null; label: string }) {
  const [ref, w] = useWidth()
  const [tip, setTip] = useState<Tip | null>(null)
  const H = 236, L = 28, T = 20, B = 48
  const max = Math.max(threshold + 5, ...games.map((g) => g.pra)) * 1.08
  const y = (v: number) => T + (H - T - B) * (1 - v / max)
  const slot = games.length ? (w - L - 78) / games.length : 0
  const bw = Math.min(24, Math.max(slot - 3, 3))
  const every = slot < 25 ? (slot < 13 ? 3 : 2) : 1
  const show = (g: PlayedGame, i: number) => setTip({
    x: L + slot * (i + 0.5), y: y(g.pra) - 8,
    body: <><strong>{g.pra} PRA</strong> {g.pra >= threshold ? 'reached' : 'missed'} {threshold}+<br />{g.home ? 'v' : 'at'} {g.opp}, {shortDay(g.game_date)}<br />
      {PARTS.map(([k, c, n]) => <span className="tiprow" key={k}><i style={{ background: c }} />{g[k]} {n.toLowerCase()}</span>)}{num(g.minutes, 0)} minutes{g.overtime ? ', overtime' : ''}</>,
  })
  return (
    <figure className="chart" ref={ref as React.RefObject<HTMLElement | null>}>
      <Legend items={[...PARTS.map(([, color, l]) => ({ color, label: l })), { color: C.accent, label: 'Reached the line', kind: 'box' as const }, { color: C.dim, label: 'Missed', kind: 'ring' as const }]} />
      {w > 0 && (
        <svg width={w} height={H} role="group" aria-label={label} onPointerLeave={() => setTip(null)}>
          {ticks(max).map((t) => <g key={t}><line x1={L} x2={w - 74} y1={y(t)} y2={y(t)} stroke={C.grid} /><text x={L - 6} y={y(t) + 4} textAnchor="end">{t}</text></g>)}
          {games.map((g, i) => {
            const x = L + slot * (i + 0.5) - bw / 2
            const hit = g.pra >= threshold
            let base = 0
            const segs = PARTS.filter(([k]) => g[k] > 0)
            return (
              <g key={g.game_id} tabIndex={0} role="img" className="bar" onPointerEnter={() => show(g, i)} onFocus={() => show(g, i)} onBlur={() => setTip(null)}
                aria-label={`${shortDay(g.game_date)} ${g.home ? 'versus' : 'at'} ${g.opp}: ${g.pra} PRA, ${g.pts} points, ${g.reb} rebounds, ${g.ast} assists in ${num(g.minutes, 0)} minutes. ${hit ? 'Reached' : 'Missed'} ${threshold}.`}>
                <rect x={L + slot * i} y={T} width={slot} height={H - T} fill="transparent" />
                {segs.map(([k, c], j) => {
                  const top = y(base + g[k]), h = Math.max(y(base) - top - (j ? 2 : 0), 0.5)
                  base += g[k]
                  return <path key={k} d={topBar(x, top, bw, h, j === segs.length - 1 ? 4 : 0)} fill={c} />
                })}
                {(every === 1 || games.length <= 20) && slot >= 13 && <text x={x + bw / 2} y={y(g.pra) - 5} textAnchor="middle" className={hit ? 'strong' : ''}>{g.pra}</text>}
                <circle cx={x + bw / 2} cy={H - B + 10} r={3.5} fill={hit ? C.accent : 'none'} stroke={hit ? C.accent : C.dim} strokeWidth={1.5} />
                {i % every === 0 && <><text x={x + bw / 2} y={H - 18} textAnchor="middle">{g.opp}</text><text x={x + bw / 2} y={H - 5} textAnchor="middle" className="faint">{shortDay(g.game_date)}</text></>}
              </g>
            )
          })}
          <line x1={L} x2={w - 74} y1={y(threshold)} y2={y(threshold)} stroke={C.ink} strokeWidth={1.5} strokeDasharray="6 4" pointerEvents="none" />
          <text x={w - 70} y={y(threshold) + 4} className="strong">Line {threshold}+</text>
          {average != null && Math.abs(y(average) - y(threshold)) > 13 && <><line x1={L} x2={w - 74} y1={y(average)} y2={y(average)} stroke={C.soft} strokeWidth={1.5} strokeDasharray="2 4" pointerEvents="none" /><text x={w - 70} y={y(average) + 4}>Avg {num(average)}</text></>}
        </svg>
      )}
      <Tooltip tip={tip} width={w} />
    </figure>
  )
}
