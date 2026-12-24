import { useMemo, useState } from 'react'
import { useGet } from '../api'
import { MiniBars, Ruler, RulerScale } from '../charts/Ruler'
import { Notice, Status } from '../components/ui'
import { BOOK, longDay, num, odds, pct, signed, stamp, time, tinyPct, VERDICT } from '../format'
import type { Game, Meta, PlayerCard, ProfileId, Slate, TeamSide } from '../types'

type Open = (player: number, game: string) => void
interface Filters { text: string; game: string; status: string; ticket: string; confidence: string; role: boolean; issues: boolean; line: string; chance: string; minPrice: string; maxPrice: string }
const NONE: Filters = { text: '', game: '', status: '', ticket: '', confidence: '', role: false, issues: false, line: '', chance: '', minPrice: '', maxPrice: '' }
const PROFILES: ProfileId[] = ['conservative', 'higher_risk']

function matches(p: PlayerCard, team: TeamSide, f: Filters): boolean {
  const t = f.text.trim().toLowerCase()
  if (t && !p.name.toLowerCase().includes(t) && !team.name.toLowerCase().includes(t) && !team.abbr.toLowerCase().includes(t)) return false
  if (f.status === 'active' && !['active', 'available', 'probable'].includes(p.status)) return false
  if (f.status === 'uncertain' && !['questionable', 'doubtful', 'unknown'].includes(p.status)) return false
  if (f.status === 'out' && p.status !== 'out') return false
  if (f.ticket === 'any' && !PROFILES.some((k) => p.verdicts[k]?.state === 'selected')) return false
  if ((f.ticket === 'conservative' || f.ticket === 'higher_risk') && p.verdicts[f.ticket]?.state !== 'selected') return false
  if (f.confidence && p.confidence !== f.confidence) return false
  if (f.role && Math.abs(p.minutes_vs_recent ?? 0) < 2.5) return false
  if (f.issues && p.blocks.length === 0 && p.priced) return false
  if (f.line || f.chance || f.minPrice || f.maxPrice) {
    const lo = f.minPrice ? Number(f.minPrice) : -Infinity, hi = f.maxPrice ? Number(f.maxPrice) : Infinity
    return p.lines.some((l) => (!f.line || l.k === Number(f.line)) && (!f.chance || l.p * 100 >= Number(f.chance)) && l.american >= lo && l.american <= hi)
  }
  return true
}

/** One short answer: is this player on a ticket, and if not, what stopped them. */
function Answer({ p }: { p: PlayerCard }) {
  const on = PROFILES.filter((k) => p.verdicts[k]?.state === 'selected')
  if (on.length) return <span className="answer on">{on.map((k) => <span key={k}>{k === 'conservative' ? 'Parlay 1' : 'Parlay 2'} at {p.verdicts[k]!.threshold}+</span>)}</span>
  const v = p.verdicts.higher_risk ?? p.verdicts.conservative
  if (!v) return <span className="answer">{p.blocks[0]?.text ?? 'Outside the top four'}</span>
  return <span className="answer" title={v.reasons.map((r) => r.text).join('. ')}>{v.state === 'qualified_not_chosen' ? VERDICT[v.state] : p.blocks[0]?.text ?? v.reasons[0]?.text ?? VERDICT[v.state]}</span>
}

function Row({ p, game, open }: { p: PlayerCard; game: string; open: Open }) {
  const chosen = p.verdicts.conservative?.state === 'selected' ? p.verdicts.conservative : p.verdicts.higher_risk?.state === 'selected' ? p.verdicts.higher_risk : null
  const line = chosen?.threshold ?? p.line_at_70
  const dm = p.minutes_vs_recent
  return (
    <li>
      <button className={`player ${p.status === 'out' ? 'is-out' : ''}`} onClick={() => open(p.player_id, game)}>
        <span className="who"><span className="name">{p.name}</span><Status status={p.status} /></span>
        <span className="n proj" title="Projected PRA"><b>{num(p.pra)}</b>{p.if_active && <small>if active</small>}</span>
        <Ruler p={p} line={chosen?.threshold ?? null} />
        <MiniBars games={p.l10} line={line} />
        <span className="n mins" title="Projected minutes, and the change from recent games">{num(p.minutes, 0)} min{dm != null && !p.if_active && Math.abs(dm) >= 2.5 && <small className="shift">{signed(dm, 0)}</small>}</span>
        <Answer p={p} />
      </button>
    </li>
  )
}

function Team({ t, side, game, open, f }: { t: TeamSide; side: string; game: string; open: Open; f: Filters }) {
  const [all, setAll] = useState(false)
  const top = t.top.filter((p) => matches(p, t, f))
  const rest = t.rest.filter((p) => matches(p, t, f))
  return (
    <section className="team" aria-label={t.name}>
      <h3>{t.name} <small>{side}</small></h3>
      {t.report && !t.report.submitted && <p className="warn-text">No injury report submitted yet, so nobody here can qualify.</p>}
      <div className="row-head" aria-hidden="true"><span>Top four by projection</span><span>PRA</span><RulerScale /><span>Last 10</span><span>Minutes</span></div>
      {top.length ? <ul className="players">{top.map((p) => <Row key={p.player_id} p={p} game={game} open={open} />)}</ul> : <p className="soft">No top-four players match these filters.</p>}
      {rest.length > 0 && (
        <>
          <button className="text" aria-expanded={all} onClick={() => setAll(!all)}>{all ? 'Hide the rest of the roster' : `Show ${rest.length} more on the roster`}</button>
          {all && <ul className="players">{rest.map((p) => <Row key={p.player_id} p={p} game={game} open={open} />)}</ul>}
        </>
      )}
      <p className="soft small">{t.counts.considered} considered, {t.counts.forecast} forecast, {t.counts.out} out</p>
    </section>
  )
}

function GameBlock({ g, open, f }: { g: Game; open: Open; f: Filters }) {
  const l = g.lines, e = g.environment
  const fav = l?.home_spread == null ? null : l.home_spread === 0 ? 'Even' : l.home_spread < 0 ? `${g.home.abbr} ${l.home_spread}` : `${g.away.abbr} -${l.home_spread}`
  return (
    <article className="game" id={g.game_id}>
      <div className="game-head">
        <h2>{g.away.abbr} at {g.home.abbr}</h2>
        <p className="tip-time">{g.started ? 'Started ' : ''}{time(g.tip_utc)}</p>
        <dl className="facts">
          {fav && <div><dt>Spread</dt><dd>{fav}</dd></div>}
          {l?.total != null && <div><dt>Total</dt><dd>{l.total}</dd></div>}
          {l?.home_points != null && <div><dt>Implied score</dt><dd>{g.away.abbr} {num(l.away_points, 0)}, {g.home.abbr} {num(l.home_points, 0)}</dd></div>}
          {l?.home_moneyline != null && <div><dt>Moneyline</dt><dd>{g.away.abbr} {odds(l.away_moneyline)}, {g.home.abbr} {odds(l.home_moneyline)}</dd></div>}
          {e && <div><dt>Pace</dt><dd>{num(e.pace, 0)}</dd></div>}
          {e && <div><dt>Chance of a 15+ point margin</dt><dd>{pct(e.p_blowout, 0)}</dd></div>}
        </dl>
        {l ? <p className="soft small">{BOOK[l.book] ?? l.book}, {stamp(l.as_of)}</p> : <p className="soft small">No game lines stored. Expected margin comes from team form.</p>}
      </div>
      <div className="teams"><Team t={g.away} side="Away" game={g.game_id} open={open} f={f} /><Team t={g.home} side="Home" game={g.game_id} open={open} f={f} /></div>
    </article>
  )
}

export function Dashboard({ meta, date, version, open, go, refresh, running }: {
  meta: Meta; date: string; version: number; open: Open; go: (p: string, q?: Record<string, string | null>) => void
  refresh: (spend: boolean) => void; running: boolean
}) {
  const { data: s, error, loading } = useGet<Slate>(`/slate?date=${date}&v=${version}`)
  const [f, setF] = useState<Filters>(NONE)
  const set = (k: keyof Filters) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value })
  const filtering = JSON.stringify(f) !== JSON.stringify(NONE)
  const games = useMemo(() => (s?.games ?? []).filter((g) => (!f.game || g.game_id === f.game)
    && (!filtering || [g.home, g.away].some((t) => [...t.top, ...t.rest].some((p) => matches(p, t, f))))), [s, f, filtering])
  const sum = s?.summary

  return (
    <div className={loading && s ? 'refetching' : ''}>
      <div className="title-row">
        <div>
          <h1>{longDay(date)}</h1>
          <p className="soft">{s?.run ? `Forecast as of ${stamp(s.run.as_of)}` : s ? 'No forecast published for this day' : 'Loading...'}{meta.mode === 'live' && !meta.scheduler_running && '. The scheduler is not running, so refresh by hand.'}</p>
        </div>
        <div className="actions">
          <label className="inline">Slate date<input type="date" value={date} onChange={(e) => e.target.value && go('/', { date: e.target.value })} /></label>
          <button className="primary" disabled={running} onClick={() => refresh(false)}>{running ? 'Refreshing...' : 'Refresh slate'}</button>
          {meta.mode === 'live' && <button disabled={running} onClick={() => refresh(true)} title="Uses free monthly credits, one per game, within the budget">Refresh with prices</button>}
        </div>
      </div>
      {error && <Notice tone="bad" title="The slate did not load">{error.message}</Notice>}
      {s?.blocked?.map((b) => <Notice key={b} tone="warn" title="The last refresh stopped">{b}</Notice>)}
      {s?.run?.availability_changed && <Notice tone="warn" title="An injury status changed after this forecast">Refresh the slate before relying on it.</Notice>}
      {meta.model && !meta.model.gate_passed && <Notice tone="warn" title="Research preview only">The current model has not passed its validation checks, so nothing can qualify. Model evidence shows why.</Notice>}
      {!meta.model && <Notice tone="warn" title="No model yet">Run a backfill, then training. The README has both commands.</Notice>}

      {sum && s.run && (
        <section className="summary" aria-label="Slate summary">
          {PROFILES.map((k) => {
            const t = sum.tickets[k]
            return t && (
              <a key={k} href={k === 'conservative' ? '/parlay-1' : '/parlay-2'} className="ticket-link" onClick={(e) => { e.preventDefault(); go(k === 'conservative' ? '/parlay-1' : '/parlay-2') }}>
                <span>{meta.profiles[k].label}</span>
                <b>{t.count} of {t.target} legs</b>
                <span className="soft">{t.p_joint != null ? `${tinyPct(t.p_joint)} chance all hit` : 'Nothing qualified'}</span>
              </a>
            )
          })}
          <p>{sum.games} games. {sum.players_considered} players considered, {sum.players_forecast} forecast.
            {' '}{sum.top_four_priced} of {sum.top_four} top-four players have a price.
            {' '}{sum.out} ruled out, {sum.unresolved} questionable or doubtful{sum.teams_without_report > 0 && `, ${sum.teams_without_report} team${sum.teams_without_report > 1 ? 's' : ''} without a report`}.</p>
        </section>
      )}

      {s && s.games.length === 0 && <Notice title="No games stored for this day">Pick another date, or refresh to download the schedule.</Notice>}
      {s?.run && (
        <form className="filters" onSubmit={(e) => e.preventDefault()} aria-label="Filter players">
          <label>Player or team<input type="search" value={f.text} onChange={set('text')} /></label>
          <label>Game<select value={f.game} onChange={set('game')}><option value="">All games</option>{s.games.map((g) => <option key={g.game_id} value={g.game_id}>{g.away.abbr} at {g.home.abbr}</option>)}</select></label>
          <label>Status<select value={f.status} onChange={set('status')}><option value="">Any</option><option value="active">Active or probable</option><option value="uncertain">Uncertain</option><option value="out">Out</option></select></label>
          <label>Ticket<select value={f.ticket} onChange={set('ticket')}><option value="">Any</option><option value="any">On either ticket</option><option value="conservative">On Parlay 1</option><option value="higher_risk">On Parlay 2</option></select></label>
          <details>
            <summary>More filters</summary>
            <div>
              <label>Confidence<select value={f.confidence} onChange={set('confidence')}><option value="">Any</option><option value="high">High</option><option value="medium">Medium</option><option value="low">Low</option></select></label>
              <label>Priced line<select value={f.line} onChange={set('line')}><option value="">Any</option>{[10, 15, 20, 25, 30, 35, 40, 45, 50].map((k) => <option key={k} value={k}>{k}+</option>)}</select></label>
              <label>Chance at least (%)<input type="number" min="0" max="100" value={f.chance} onChange={set('chance')} /></label>
              <label>Price from<input type="number" placeholder="-300" value={f.minPrice} onChange={set('minPrice')} /></label>
              <label>Price to<input type="number" placeholder="+200" value={f.maxPrice} onChange={set('maxPrice')} /></label>
              <label className="check"><input type="checkbox" checked={f.role} onChange={(e) => setF({ ...f, role: e.target.checked })} />Minutes moved 2.5 or more</label>
              <label className="check"><input type="checkbox" checked={f.issues} onChange={(e) => setF({ ...f, issues: e.target.checked })} />Missing price or data</label>
            </div>
          </details>
          {filtering && <button type="button" className="text" onClick={() => setF(NONE)}>Clear filters</button>}
        </form>
      )}
      {s?.run && <p className="soft small guide">Each bar shows the middle 80% of the forecast on one 0 to 60 PRA scale, with a tick at the average. Last 10 is measured against the ticket line, or else the highest line with a 70% chance.</p>}
      {filtering && games.length === 0 && s && s.games.length > 0 && <Notice>No players match these filters.</Notice>}
      {games.map((g) => <GameBlock key={g.game_id} g={g} open={open} f={f} />)}
    </div>
  )
}
