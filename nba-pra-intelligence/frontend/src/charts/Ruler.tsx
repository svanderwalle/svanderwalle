import { num } from '../format'
import type { PlayerCard } from '../types'
import { C } from './base'

export const RULER_MAX = 60
const at = (v: number) => `${(Math.min(Math.max(v, 0), RULER_MAX) / RULER_MAX) * 100}%`

/** One shared 0 to 60 scale for the whole slate, so any two players compare by position alone. */
export function Ruler({ p, line }: { p: PlayerCard; line: number | null }) {
  const q = p.quantiles
  const text = q ? `Forecast ${num(p.pra)} PRA, middle 80% from ${q['10']} to ${q['90']}${line ? `, on ticket at ${line}+` : ''}` : p.if_active ? `${num(p.pra)} PRA if active` : 'No forecast'
  return (
    <span className="ruler" role="img" aria-label={text} title={text}>
      {q && <span className="range" style={{ left: at(q['10']), right: `calc(100% - ${at(q['90'])})` }} />}
      {p.pra != null && <span className={q ? 'mid' : 'mid ghost'} style={{ left: at(p.pra) }} />}
      {line != null && <span className="cut" style={{ left: at(line) }} />}
    </span>
  )
}

export function RulerScale() {
  return <span className="ruler scale" aria-hidden="true">{[0, 20, 40, 60].map((t) => <span key={t} style={{ left: at(t) }}>{t}</span>)}</span>
}

/** Last ten totals; filled bars reached the line. */
export function MiniBars({ games, line }: { games: { pra: number; date: string; opp: string }[]; line: number | null }) {
  const max = Math.max(1, line ?? 0, ...games.map((g) => g.pra)), H = 28, W = 78
  const hits = line == null ? 0 : games.filter((g) => g.pra >= line).length
  const text = games.length === 0 ? 'No recent games' : `Last ${games.length}: ${games.map((g) => g.pra).join(', ')}${line == null ? '' : `. Reached ${line}+ in ${hits}`}`
  return (
    <svg className="mini" width={W} height={H} role="img" aria-label={text}>
      <title>{text}</title>
      {games.map((g, i) => <rect key={g.date} x={i * 8} width={6} y={H - (g.pra / max) * H} height={(g.pra / max) * H} rx={1.5} fill={line != null && g.pra >= line ? C.accent : C.dim} />)}
      {line != null && games.length > 0 && <line x1={0} x2={W} y1={H - (line / max) * H} y2={H - (line / max) * H} stroke={C.ink} strokeDasharray="3 2" opacity={0.7} />}
    </svg>
  )
}
