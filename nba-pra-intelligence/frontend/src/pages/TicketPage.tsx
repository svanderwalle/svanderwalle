import { useEffect, useState } from 'react'
import { get, post, type ApiError } from '../api'
import { Notice, Reasons, Status } from '../components/ui'
import { num, odds, pct, signed, signedPct, span, stamp, time, tinyPct, VERDICT } from '../format'
import type { Hit, Leg, Meta, ProfileId, Ticket } from '../types'

const hit = (h: Hit) => (h.n ? `${h.hits}/${h.n}` : 'none')

export function LegTable({ legs, open, preview, shared }: { legs: Leg[]; open: (p: number, g: string) => void; preview?: boolean; shared?: Set<string> }) {
  const groups = [...new Set(legs.map((l) => l.game_id))]
  return (
    <div className="scroll" tabIndex={0} role="region" aria-label={preview ? 'Research preview' : 'Ticket legs'}>
      <table className="legs">
        <thead><tr><th scope="col">Player and line</th><th scope="col">Price</th><th scope="col">Chance</th><th scope="col">Likely range</th><th scope="col">Breakeven</th><th scope="col">Value</th><th scope="col">Confidence</th><th scope="col">Last 10</th><th scope="col">Last 20</th><th scope="col">v opp</th><th scope="col">Minutes</th><th scope="col">PRA</th>{preview && <th scope="col">Not qualified because</th>}</tr></thead>
        {groups.map((g) => {
          const rows = legs.filter((l) => l.game_id === g), a = rows[0]!
          return (
            <tbody key={g}>
              <tr className="group"><th colSpan={preview ? 13 : 12} scope="colgroup">{a.home ? `${a.opp} at ${a.team}` : `${a.team} at ${a.opp}`}, {time(a.tip_utc)}</th></tr>
              {rows.map((l) => (
                <tr key={l.player_id}>
                  <th scope="row"><button className="text name" onClick={() => open(l.player_id, l.game_id)}>{l.name}</button> <b className="k">{l.threshold}+</b> <small>{l.team}</small> <Status status={l.status} />{shared?.has(`${l.player_id}-${l.threshold}`) && <small> on both tickets</small>}
                    {l.result && <small className={l.result.result === 'hit' ? 'good-text' : 'bad-text'}> {l.result.result === 'hit' ? `✓ hit with ${l.result.actual_pra}` : l.result.result === 'miss' ? `✕ missed with ${l.result.actual_pra}` : 'did not play'}</small>}</th>
                  <td>{odds(l.american)}</td><td><b>{pct(l.p)}</b></td><td>{span(l.p_low, l.p_high)}</td><td>{pct(l.implied)}</td><td>{signedPct(l.ev, 1)}</td><td className="cap">{l.confidence}</td>
                  <td title={`Average ${num(l.l10_mean)}`}>{hit(l.l10)}</td><td title={`Average ${num(l.l20_mean)}`}>{hit(l.l20)}</td><td>{hit(l.h2h)}</td>
                  <td>{num(l.minutes, 0)}{l.minutes_vs_recent != null && Math.abs(l.minutes_vs_recent) >= 2.5 && <small> ({signed(l.minutes_vs_recent, 0)})</small>}</td><td>{num(l.pra)} <small>({l.quantiles['10']} to {l.quantiles['90']})</small></td>
                  {preview && <td className="why"><Reasons items={l.reasons} /></td>}
                </tr>
              ))}
            </tbody>
          )
        })}
      </table>
    </div>
  )
}

export function TicketPage({ profile, meta, date, version, open, go }: { profile: ProfileId; meta: Meta; date: string; version: number; open: (p: number, g: string) => void; go: (p: string) => void }) {
  const cfg = meta.profiles[profile]
  const [floor, setFloor] = useState(cfg.floor)
  const [t, setT] = useState<Ticket | null>(null)
  const [error, setError] = useState<ApiError | null>(null)
  const [busy, setBusy] = useState(true)
  const [bundle, setBundle] = useState('')
  const [every, setEvery] = useState(false)

  const build = async (body: Record<string, unknown> = {}) => {
    setBusy(true)
    try { setT(await post<Ticket>('/research/parlays', { date, profile, floor, ...body })); setError(null) } catch (e) { setError(e as ApiError) } finally { setBusy(false) }
  }
  useEffect(() => {
    let live = true
    setBusy(true)
    get<Ticket | null>(`/research/parlays/latest?date=${date}&profile=${profile}&floor=${floor}`)
      .then((x) => { if (!live) return; if (!x && floor !== cfg.floor) return build(); setT(x); setError(null) })
      .catch((e: ApiError) => { if (live) { setError(e); setT(null) } })
      .finally(() => { if (live) setBusy(false) })
    return () => { live = false }
  }, [date, profile, floor, version])

  const s = t?.summary, short = t ? t.target - t.count : 0
  const names = t ? t.excluded.slice(0, every ? undefined : 12) : []
  return (
    <div className={busy && t ? 'refetching' : ''}>
      <div className="title-row">
        <div>
          <h1>{cfg.label}</h1>
          <p className="soft">{t ? `Built ${stamp(t.as_of)} from the ${stamp(t.lineage.forecast_as_of)} forecast` : busy ? 'Loading...' : ''}</p>
        </div>
        <div className="actions">
          {cfg.floors.length > 1 && <fieldset className="choice"><legend>Minimum chance per leg</legend>{cfg.floors.map((x) => <label key={x}><input type="radio" name="floor" checked={floor === x} onChange={() => setFloor(x)} />{Math.round(x * 100)}%</label>)}</fieldset>}
          <button className="primary" disabled={busy} onClick={() => build()}>Rebuild with latest prices</button>
          <button onClick={() => go('/compare')}>Compare tickets</button>
        </div>
      </div>
      {error && <Notice tone={error.status === 409 ? 'warn' : 'bad'} title="No ticket to show">{error.message}</Notice>}
      {!t && !error && !busy && <Notice tone="warn" title="No ticket yet">Refresh this day's slate on the Dashboard first. Tickets are built from its forecast.</Notice>}
      {t && s && (
        <>
          {t.state === 'blocked' && <Notice tone="bad" title="The final review rejected this ticket"><ul>{t.review.map((r) => <li key={r}>{r}</li>)}</ul></Notice>}
          {t.flags.started_games.length > 0 && <Notice tone="warn" title="Some of these games have started">This ticket is a record of a pregame view, not a current one.</Notice>}
          {t.flags.availability_changed && <Notice tone="warn" title="An injury status changed after this was built">Refresh the slate before relying on it.</Notice>}
          {t.flags.prices_expired && t.flags.started_games.length === 0 && <Notice tone="warn" title="Prices are out of date">The oldest price is {Math.round(t.flags.oldest_price_minutes ?? 0)} minutes old and the limit is {meta.quote_max_age_minutes}. Get new prices, then rebuild.</Notice>}

          <section className="ticket-head">
            <div className="hero">
              {s.p_joint != null ? <><b>{tinyPct(s.p_joint)}</b><span>chance that every leg hits</span><span className="soft">Plausibly {tinyPct(s.p_joint_low)} to {tinyPct(s.p_joint_high)}. At least one leg misses {pct(s.p_any_miss)} of the time.</span></>
                : <><b>No ticket</b><span>Nothing passed every check</span></>}
            </div>
            <dl className="facts">
              <div><dt>Legs</dt><dd>{t.count} of {t.target}</dd></div>
              <div><dt>Minimum chance per leg</dt><dd>{pct(t.floor, 0)}</dd></div>
              {s.p_independent != null && t.count > 1 && <div><dt>If legs were unrelated</dt><dd>{tinyPct(s.p_independent)}</dd></div>}
              {s.games != null && <div><dt>Games used</dt><dd>{s.games}, at most {s.largest_game} from one</dd></div>}
              <div><dt>Chance of no losing leg, counting voids</dt><dd>Unknown until house rules are verified</dd></div>
            </dl>
            {t.count > 0 && (
              <form className="bundle" onSubmit={(e) => { e.preventDefault(); void build({ bundle_american: Number(bundle) }) }}>
                <label>Price the book shows for the whole ticket<input type="number" placeholder="+2500" value={bundle} onChange={(e) => setBundle(e.target.value)} required /></label>
                <button disabled={busy || Math.abs(Number(bundle)) < 100}>Check value</button>
                {s.bundle ? <p>{odds(s.bundle.american)} needs {tinyPct(s.bundle.break_even)} to break even. If every player plays, the estimated return is <b>{signedPct(s.bundle.ev_if_all_play, 1)}</b> per unit.</p>
                  : s.illustrative_decimal && <p className="soft">Multiplying the single prices gives {odds((s.illustrative_decimal >= 2 ? s.illustrative_decimal - 1 : -1 / (s.illustrative_decimal - 1)) * 100)}. That is an illustration, not a payout the book has offered.</p>}
              </form>
            )}
          </section>

          {short > 0 && t.count > 0 && <Notice title={`${short} leg${short > 1 ? 's' : ''} short of ${t.target}, on purpose`}>{t.pool.qualified_players} player{t.pool.qualified_players === 1 ? '' : 's'} passed every check out of {t.pool.priced} priced lines. A shorter ticket is the safeguard working.</Notice>}
          {t.count > 0 && <LegTable legs={t.legs} open={open} />}
          {t.count > 0 && <p className="exports">Download research: {(['csv', 'json', 'md'] as const).map((f) => <a key={f} href={`/api/research/parlays/${t.parlay_id}/export?format=${f}`} download>{f === 'md' ? 'Markdown' : f.toUpperCase()}</a>)}</p>}

          {(s.pairs?.length ?? 0) > 0 && (
            <section><h2>Legs that move together</h2><p className="soft">Correlation between legs in the same game. Positive pairs tend to hit or miss together.</p>
              <ul className="pairs">{s.pairs!.map((x) => <li key={x.a + x.b}>{x.a} and {x.b}: <b>{signed(x.phi, 2)}</b></li>)}</ul></section>
          )}

          <section>
            <h2>Top players not on this ticket</h2>
            <div className="scroll" tabIndex={0} role="region" aria-label="Top players not on this ticket"><table className="stack"><thead><tr><th scope="col">Player</th><th scope="col">Projected PRA</th><th scope="col">Outcome</th><th scope="col">Closest line</th><th scope="col">Reason</th></tr></thead>
              <tbody>{names.map((x) => <tr key={x.player_id}><th scope="row"><button className="text name" onClick={() => open(x.player_id, x.game_id)}>{x.name}</button> <small>{x.team}</small></th><td data-l="PRA">{num(x.pra)}</td><td>{VERDICT[x.state]}</td><td data-l="closest line">{x.threshold ? `${x.threshold}+` : 'none'}</td><td className="why"><Reasons items={x.reasons} /></td></tr>)}</tbody></table></div>
            {t.excluded.length > 12 && <button className="text" onClick={() => setEvery(!every)}>{every ? 'Show fewer' : `Show all ${t.excluded.length}`}</button>}
          </section>

          {t.preview.length > 0 && <section><h2>Research preview</h2><p className="soft">The highest line each remaining player clears at {pct(t.floor, 0)}, and what stops it from qualifying. These are not selections.</p><LegTable legs={t.preview} open={open} preview /></section>}
          <p className="soft small">Run {t.lineage.run_id}, model {t.lineage.model_version}, ticket {t.parlay_id}</p>
        </>
      )}
    </div>
  )
}
