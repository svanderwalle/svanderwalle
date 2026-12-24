import { useState } from 'react'
import { useGet } from '../api'
import { Reliability } from '../charts/Reliability'
import { Notice } from '../components/ui'
import { midDay, num, odds, pct, signed, tinyPct } from '../format'
import type { History, Meta } from '../types'

const CAUSE: Record<string, string> = { within_range: 'Inside the forecast range', production: 'Production per minute', minutes_lopsided_game: 'Fewer minutes in a lopsided game', minutes_overtime: 'Extra minutes in overtime', minutes_unexplained: 'Minutes, no documented cause', did_not_play: 'Did not play' }

export function Results({ open, meta }: { open: (p: number, g: string, run?: string) => void; meta: Meta }) {
  const { data: h, error } = useGet<History>('/research/history')
  const [shown, setShown] = useState<string | null>(null)
  if (error) return <Notice tone="bad">{error.message}</Notice>
  if (!h) return <p>Loading...</p>
  const settled = h.tickets.filter((t) => t.settled)
  return (
    <>
      <h1>Paper results</h1>
      <p className="lede">What each ticket would have done. No money was staked. The last ticket built before the first tip of the day is the one that counts.</p>
      {settled.length === 0 ? <Notice title="Nothing settled yet">Results appear the morning after a slate with a ticket.</Notice> : (
        <>
          <dl className="facts">{(Object.keys(h.flat) as (keyof typeof h.flat)[]).map((k) => { const f = h.flat[k]; return f.legs > 0 && <div key={k}><dt>{meta.profiles[k].label}, single legs</dt><dd>{f.hits} of {f.legs} hit, {num(f.expected)} expected. {signed(f.net)} units at one unit a leg.</dd></div> })}</dl>
          <p className="soft small">A few slates cannot show whether the approach makes money.</p>
          <div className="scroll" tabIndex={0} role="region" aria-label="Paper tickets"><table><thead><tr><th scope="col">Slate</th><th scope="col">Ticket</th><th scope="col">Legs</th><th scope="col">Chance all hit</th><th scope="col">Result</th></tr></thead>
            <tbody>{h.tickets.filter((t) => t.count > 0).flatMap((t) => [
              <tr key={t.parlay_id}><th scope="row"><button className="text" aria-expanded={shown === t.parlay_id} onClick={() => setShown(shown === t.parlay_id ? null : t.parlay_id)}>{midDay(t.slate_date)}</button></th><td>{meta.profiles[t.profile].label}</td><td>{t.count}</td><td>{tinyPct(t.p_joint)}</td><td>{!t.settled ? 'Waiting for results' : t.misses ? <span className="bad-text">✕ {t.misses} missed, {t.hits} hit</span> : <span className="good-text">✓ All {t.hits} hit{t.did_not_play > 0 && `, ${t.did_not_play} did not play`}</span>}</td></tr>,
              shown === t.parlay_id && <tr key={t.parlay_id + 'x'}><td colSpan={5}><ul className="plain">{t.legs.map((l) => <li key={l.seq}>{l.result === 'hit' ? '✓' : l.result === 'miss' ? '✕' : ''} {l.name} {l.threshold}+ at {odds(l.odds_american)}, {pct(l.p_hit)} forecast{l.actual_pra != null && `, finished with ${l.actual_pra}`}</li>)}</ul></td></tr>,
            ])}</tbody></table></div>
        </>
      )}
      {h.reliability.some((r) => r.n > 0) && <section><h2>Published forecasts against results</h2><p className="soft">Every top-four player, whether or not they made a ticket.</p><Reliability points={h.reliability} />
        <details><summary>Show as table</summary><table><thead><tr><th scope="col">Range</th><th scope="col">Player-games</th><th scope="col">Forecast</th><th scope="col">Hit</th></tr></thead><tbody>{h.reliability.map((r) => <tr key={r.bucket}><th scope="row">{r.bucket.replace('-', ' to ')}</th><td>{r.n}</td><td>{pct(r.mean_p)}</td><td>{pct(r.observed)}</td></tr>)}</tbody></table></details></section>}
      {h.misses.length > 0 && (
        <section><h2>Biggest surprises</h2>
          <p className="soft">Forecasts that landed outside their 80% range. The split is arithmetic, not proof of cause, and a cause is named only when the box score shows it.</p>
          <ul className="plain columns">{h.categories.map((c) => <li key={c.category}>{CAUSE[c.category] ?? c.category}: <b>{c.n}</b></li>)}</ul>
          <div className="scroll" tabIndex={0} role="region" aria-label="Biggest surprises"><table><thead><tr><th scope="col">Player</th><th scope="col">Date</th><th scope="col">PRA</th><th scope="col">Forecast</th><th scope="col">Minutes</th><th scope="col">Forecast</th><th scope="col">From minutes</th><th scope="col">From production</th><th scope="col">Finding</th></tr></thead>
            <tbody>{h.misses.map((m) => <tr key={m.forecast_id}><th scope="row"><button className="text name" onClick={() => open(m.player_id, m.game_id, m.run_id)}>{m.name}</button> <small>{m.team}</small></th><td>{midDay(m.game_date)}</td><td title={`${m.detail.pts} points, ${m.detail.reb} rebounds, ${m.detail.ast} assists`}>{m.actual_pra}</td><td>{num(m.pra_mean)}</td><td>{num(m.actual_minutes, 0)}</td><td>{num(m.minutes_mean, 0)}</td><td>{signed(m.minutes_contribution)}</td><td>{signed(m.production_contribution)}</td><td>{CAUSE[m.category]}</td></tr>)}</tbody></table></div></section>
      )}
    </>
  )
}
