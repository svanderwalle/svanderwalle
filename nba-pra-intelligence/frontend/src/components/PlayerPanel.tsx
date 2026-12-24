import { useEffect, useState } from 'react'
import { post, useGet, type ApiError } from '../api'
import { Distribution } from '../charts/Distribution'
import { GamesChart } from '../charts/GamesChart'
import { MinutesChart } from '../charts/MinutesChart'
import { BOOK, localInput, longDay, midDay, num, odds, pct, signed, signedPct, span as chanceSpan, stamp, STATUS, time } from '../format'
import type { Hit, LadderRow, Meta, PlayedGame, PlayerResearch } from '../types'
import { Notice, Panel, Reasons, Status } from './ui'

const hit = (h: Hit) => (h.n ? `${h.hits}/${h.n}` : 'none')
const SCENARIO: Record<string, string> = { listed: 'As listed', questionable_sit: 'If questionable players sit', doubtful_play: 'If doubtful players play' }

function GameTable({ games }: { games: PlayedGame[] }) {
  return <details><summary>Show as table</summary><div className="scroll" tabIndex={0} role="region" aria-label="Games"><table><thead><tr><th scope="col">Date</th><th scope="col">Opponent</th><th scope="col">Min</th><th scope="col">Pts</th><th scope="col">Reb</th><th scope="col">Ast</th><th scope="col">PRA</th></tr></thead><tbody>{[...games].reverse().map((g) => <tr key={g.game_id}><th scope="row">{midDay(g.game_date)}</th><td>{g.home ? 'v' : 'at'} {g.opp}</td><td>{num(g.minutes, 0)}</td><td>{g.pts}</td><td>{g.reb}</td><td>{g.ast}</td><td><b>{g.pra}</b></td></tr>)}</tbody></table></div></details>
}

function AddPrice({ p, k, meta, changed }: { p: PlayerResearch; k: number; meta: Meta; changed: () => void }) {
  const now = () => localInput(meta.mode === 'demo' ? meta.now : new Date().toISOString())
  const [line, setLine] = useState(String(k))
  const [price, setPrice] = useState('')
  const [when, setWhen] = useState(now)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  useEffect(() => setLine(String(k)), [k])
  return (
    <form className="inline-form wide" onSubmit={async (e) => {
      e.preventDefault()
      try {
        const r = await post<{ stored: boolean; eligible_milestone: boolean }>('/quotes/manual', { game_id: p.game_id, player_id: p.player_id, line: Number(line), operator: 'gte', odds_american: Number(price), observed_at: new Date(when).toISOString(), sportsbook: meta.sportsbook, confirmed: true })
        setMsg({ ok: true, text: !r.stored ? 'That price was already stored.' : r.eligible_milestone ? 'Price saved. Rebuild a ticket to use it.' : 'Price saved, but only 5-point milestones can qualify.' })
        changed()
      } catch (x) { setMsg({ ok: false, text: (x as ApiError).message }) }
    }}>
      <label>Milestone<input type="number" min="5" max="100" step="1" value={line} onChange={(e) => setLine(e.target.value)} required /></label>
      <label>Price<input type="number" placeholder="-150" value={price} onChange={(e) => setPrice(e.target.value)} required /></label>
      <label>Seen at<input type="datetime-local" value={when} onChange={(e) => setWhen(e.target.value)} required /></label>
      <button disabled={Math.abs(Number(price)) < 100}>Save price</button>
      {msg && <p className={msg.ok ? 'good-text' : 'bad-text'} role="status">{msg.text}</p>}
    </form>
  )
}

function SetStatus({ p, meta, changed }: { p: PlayerResearch; meta: Meta; changed: () => void }) {
  const [v, setV] = useState('available')
  const [note, setNote] = useState('')
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  return (
    <form className="inline-form wide" onSubmit={async (e) => {
      e.preventDefault()
      try { await post('/availability/manual', { game_id: p.game_id, player_id: p.player_id, designation: v, observed_at: meta.mode === 'demo' ? meta.now : new Date().toISOString(), source_note: note }); setMsg({ ok: true, text: 'Status saved. Refresh the slate to use it.' }); changed() } catch (x) { setMsg({ ok: false, text: (x as ApiError).message }) }
    }}>
      <label>Status<select value={v} onChange={(e) => setV(e.target.value)}>{['available', 'probable', 'questionable', 'doubtful', 'out'].map((s) => <option key={s} value={s}>{STATUS[s]}</option>)}</select></label>
      <label className="grow">Where you saw it<input value={note} minLength={3} maxLength={300} onChange={(e) => setNote(e.target.value)} placeholder="Team starting lineup post, 6:31 PM" required /></label>
      <button>Save status</button>
      {msg && <p className={msg.ok ? 'good-text' : 'bad-text'} role="status">{msg.text}</p>}
    </form>
  )
}

function Impact({ p }: { p: PlayerResearch }) {
  const i = p.impact, out: string[] = []
  if (i.minutes_vs_recent != null && !p.if_active) out.push(`Projected for ${num(p.minutes)} minutes, ${signed(i.minutes_vs_recent)} against recent games.`)
  if (i.vacated_minutes >= 5) out.push(`Absent teammates leave about ${num(i.vacated_minutes, 0)} minutes, ${num(i.vacated_same_position, 0)} of them at the same position.`)
  if (i.returning_minutes >= 5) out.push(`Returning teammates take back about ${num(i.returning_minutes, 0)} minutes.`)
  const o = i.opponent_effect
  const eff = ([['points', o.pts], ['rebounds', o.reb], ['assists', o.ast]] as const).filter(([, v]) => Math.abs(v) >= 0.02)
  out.push(eff.length ? `${p.opp} has allowed players at this position ${eff.map(([n, v]) => `${signedPct(v)} ${n}`).join(', ')} against their norms.` : `${p.opp} has allowed this position about what it normally produces.`)
  if (Math.abs(i.pace_effect) >= 0.01) out.push(`Expected pace is ${signedPct(i.pace_effect)} against the league.`)
  if (i.back_to_back) out.push('Second game in two nights.')
  if (i.four_in_six) out.push('Fourth game in six nights.')
  if (i.previous_overtime) out.push('The last game went to overtime.')
  if ((i.days_since_last_game ?? 0) > 10) out.push(`First game in ${i.days_since_last_game} days.`)
  return <ul className="plain">{out.map((x) => <li key={x}>{x}</li>)}</ul>
}

export function PlayerPanel({ playerId, gameId, runId, meta, version, changed, onClose }: { playerId: string; gameId: string; runId: string | null; meta: Meta; version: number; changed: () => void; onClose: () => void }) {
  const { data: p, error } = useGet<PlayerResearch>(`/players/${playerId}/research?game_id=${gameId}&v=${version}${runId ? `&run_id=${runId}` : ''}`)
  const [pick, setPick] = useState<number | null>(null)
  const [span, setSpan] = useState<10 | 20>(10)
  if (!p) return <Panel label="Player" onClose={onClose}>{error ? <Notice tone="bad">{error.message}</Notice> : <p>Loading...</p>}</Panel>

  const best = [...p.table].reverse().find((r) => r.american != null && r.p >= 0.7) ?? [...p.table].reverse().find((r) => r.p >= 0.7)
  const k = pick ?? best?.threshold ?? Math.max(5, Math.round(p.pra / 5) * 5)
  const row: LadderRow | undefined = p.table.find((r) => r.threshold === k)
  const games = p.last20.slice(-span), w = p.windows[span === 10 ? 'l10' : 'l20']
  return (
    <Panel label={p.name} onClose={onClose}>
      <h1>{p.name}</h1>
      <p>{p.team} {p.home ? 'v' : 'at'} {p.opp}, {longDay(p.game_date)}, {time(p.tip_utc)} <Status status={p.status} /></p>
      {p.status_reason && <p className="soft">{p.status_reason}{p.status_at && `, reported ${stamp(p.status_at)}`}</p>}
      {p.blocks.length > 0 && <Notice tone="warn" title="Cannot qualify right now"><Reasons items={p.blocks} /></Notice>}

      <dl className="facts big">
        <div><dt>{p.if_active ? 'PRA if active' : 'Projected PRA'}</dt><dd>{num(p.pra)}</dd></div>
        <div><dt>Points, rebounds, assists</dt><dd>{p.components.map((c) => num(c)).join(' + ')}</dd></div>
        <div><dt>Minutes</dt><dd>{num(p.minutes)}{p.minutes_range && <small> ({num(p.minutes_range[0], 0)} to {num(p.minutes_range[1], 0)})</small>}</dd></div>
        <div><dt>Team rank</dt><dd>{p.rank_all ?? 'Unranked'}</dd></div>
        <div><dt>Evidence</dt><dd className="cap">{p.confidence}</dd></div>
      </dl>
      <p className="soft small">Evidence quality is separate from the chance of hitting. {p.confidence_notes.join('. ')}.</p>

      {p.table.length > 0 && (
        <section>
          <h2>Every line</h2>
          <p className="soft">Pick a line to redraw the charts. {row?.american == null ? 'Lines without a price are model previews.' : ''}</p>
          <div className="scroll" tabIndex={0} role="region" aria-label="Every line"><table className="ladder">
            <thead><tr><th scope="col">Line</th><th scope="col">Chance</th><th scope="col">Likely range</th><th scope="col">Price</th><th scope="col">Breakeven</th><th scope="col">Value</th><th scope="col">Last 10</th><th scope="col">Last 20</th><th scope="col">v {p.opp}</th><th scope="col">Parlay 1</th><th scope="col">Parlay 2</th></tr></thead>
            <tbody>{p.table.map((r) => (
              <tr key={r.threshold} className={r.threshold === k ? 'picked' : r.american == null ? 'faded' : ''}>
                <th scope="row"><label><input type="radio" name="line" checked={r.threshold === k} onChange={() => setPick(r.threshold)} />{r.threshold}+</label></th>
                <td><b>{pct(r.p)}</b></td><td>{chanceSpan(r.p_low, r.p_high)}</td><td>{odds(r.american)}</td><td>{pct(r.implied)}</td><td>{signedPct(r.ev, 1)}</td><td>{hit(r.l10)}</td><td>{hit(r.l20)}</td><td>{hit(r.h2h)}</td>
                {(['conservative', 'higher_risk'] as const).map((f) => <td key={f} title={r.profiles[f].map((x) => x.text).join('. ')}>{r.profiles[f].length === 0 ? <span className="good-text">✓ Qualifies</span> : <span className="soft">No</span>}</td>)}
              </tr>))}</tbody></table></div>
          {row && (
            <div className="line-detail">
              {(['conservative', 'higher_risk'] as const).map((f) => row.profiles[f].length > 0 && <div key={f}><h3>Why {k}+ is not on {f === 'conservative' ? 'Parlay 1' : 'Parlay 2'}</h3><Reasons items={row.profiles[f]} /></div>)}
              <p>{row.american != null ? <>{odds(row.american)} breaks even at {pct(row.implied)}. A fair price for {pct(row.p)} is {odds(row.fair_american)}. Estimated value runs from {signedPct(row.ev_low)} to {signedPct(row.ev_high)}. {BOOK[meta.sportsbook] ?? meta.sportsbook}, {row.quote_source === 'manual' ? 'entered by you' : row.quote_source === 'synthetic' ? 'synthetic' : 'from the feed'}, {stamp(row.quote_as_of)}.</> : <>No price stored. A fair price for {pct(row.p)} is {odds(row.fair_american)}.</>}</p>
            </div>
          )}
          {!runId && <details><summary>Add a price you see in the app</summary><AddPrice p={p} k={k} meta={meta} changed={changed} /></details>}
        </section>
      )}

      {p.pmf && p.quantiles && <section><h2>Forecast range</h2><Distribution pmf={p.pmf} threshold={k} quantiles={p.quantiles} />
        {Object.keys(p.scenarios).length > 1 && <ul className="plain">{Object.entries(p.scenarios).map(([s, v]) => <li key={s}>{SCENARIO[s]}: <b>{num(v)}</b> PRA</li>)}</ul>}</section>}

      {p.last20.length > 0 && (
        <>
          <section>
            <div className="chart-head"><h2>Last {games.length} games played</h2><fieldset className="choice"><legend className="sr">Games shown</legend>{([10, 20] as const).map((n) => <label key={n}><input type="radio" name="span" checked={span === n} onChange={() => setSpan(n)} />{n}</label>)}</fieldset></div>
            <GamesChart games={games} threshold={k} average={w.mean} label={`Last ${games.length} games`} />
            {p.absences.length > 0 && <p className="soft small">Missed {p.absences.length} team game{p.absences.length === 1 ? '' : 's'} in this stretch: {p.absences.map((a) => `${a.opp} ${midDay(a.game_date)}`).slice(-6).join('; ')}. Absences are not counted as zeros.</p>}
            <GameTable games={games} />
          </section>
          <section><h2>Against {p.opp}</h2>{p.h2h.length ? <><GamesChart games={p.h2h} threshold={k} label={`Games against ${p.opp}`} />{p.h2h.length < 10 && <p className="warn-text">Only {p.h2h.length} game{p.h2h.length === 1 ? '' : 's'}. Too few to lean on, and rosters may have changed.</p>}<GameTable games={p.h2h} /></> : <p className="soft">No stored games against {p.opp}.</p>}</section>
          <section><h2>Minutes</h2><MinutesChart p={p} /></section>
          {row && <section><h2>How often it goes wrong at {k}+</h2>
            <table><thead><tr><th scope="col">Span</th><th scope="col">Missed</th><th scope="col">Missed by {p.severe_margin} or more</th></tr></thead><tbody>{(['l10', 'l20', 'season'] as const).map((s) => <tr key={s}><th scope="row">{s === 'l10' ? 'Last 10' : s === 'l20' ? 'Last 20' : 'This season'}</th><td>{row.misses[s].misses} of {row.misses[s].n}</td><td>{row.misses[s].severe_misses} of {row.misses[s].n}</td></tr>)}</tbody></table>
            <p className="soft">Season median {num(p.windows.season.median, 0)}, bottom quarter {num(p.windows.season.p25, 0)} or less, bottom tenth {num(p.windows.season.p10, 0)} or less. Lowest of the last 40: {p.lowest.join(', ')}.</p></section>}
        </>
      )}

      <section><h2>Role, matchup and injuries</h2><Impact p={p} />
        {p.listed_players.length > 0 && <><h3>Listed players in this game</h3><ul className="plain">{p.listed_players.map((m) => <li key={m.player_id}>{m.name} ({m.same_team ? 'teammate' : 'opponent'}, {num(m.minutes, 0)} minutes when active) <Status status={m.status} /></li>)}</ul></>}
        {!runId && <details><summary>Enter a status you have seen</summary><SetStatus p={p} meta={meta} changed={changed} /></details>}</section>
      <p className="soft small">Forecast as of {stamp(p.as_of)}, model {p.model_version}{!p.gate_passed && ', not validated'}</p>
    </Panel>
  )
}
