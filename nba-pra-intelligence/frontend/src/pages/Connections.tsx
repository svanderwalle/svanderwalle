import { useRef, useState } from 'react'
import { post, upload, useGet } from '../api'
import { Notice } from '../components/ui'
import { BOOK, midDay, num, odds, stamp } from '../format'
import type { Meta, Quality, QuoteRow } from '../types'

const STEP: Record<string, string> = { stats: 'Download NBA stats', schedule_check: 'Cross-check the schedule', quality: 'Reconcile box scores', injuries: 'Download the injury report', roster: 'Check rosters', forecast: 'Forecast and simulate', coverage: 'Check every team has four players', publish: 'Publish forecasts', markets: 'Get prices', tickets: 'Build and review tickets', clock: 'Set the cutoff time', clock_prices: 'Set the price cutoff' }

function CompareRow({ q, done }: { q: QuoteRow; done: () => void }) {
  const [v, setV] = useState('')
  const send = async (x: number | null) => { await post(`/quotes/${q.quote_id}/compare`, { observed_american: x }); done() }
  return <tr><th scope="row">{q.name} {q.threshold}+</th><td>{odds(q.odds_american)}</td><td>{stamp(q.source_as_of)}</td><td className="inline-form"><input aria-label={`Price in the app for ${q.name} ${q.threshold}+`} type="number" value={v} onChange={(e) => setV(e.target.value)} /><button disabled={Math.abs(Number(v)) < 100} onClick={() => send(Number(v))}>Save</button><button className="text" onClick={() => send(null)}>Not offered</button></td></tr>
}

export function Connections({ meta, version, changed }: { meta: Meta; version: number; changed: () => void }) {
  const { data: d, error, reload } = useGet<Quality>(`/data/quality?v=${version}`)
  const [busy, setBusy] = useState('')
  const [note, setNote] = useState<{ tone: 'info' | 'warn' | 'bad'; title: string; lines: string[] } | null>(null)
  const file = useRef<HTMLInputElement>(null)
  if (error) return <Notice tone="bad">{error.message}</Notice>
  if (!d) return <p>Loading...</p>
  const demo = meta.mode === 'demo'
  const run = async (key: string, f: () => Promise<void>) => { setBusy(key); setNote(null); try { await f() } catch (e) { setNote({ tone: 'bad', title: (e as Error).message, lines: [] }) } finally { setBusy(''); void reload() } }
  const after = () => { void reload(); changed() }
  return (
    <>
      <h1>Data connections</h1>
      <p className="lede">{demo ? 'Demo mode never contacts a provider. Set APP_MODE=live in .env to use real data.' : 'What each free source really returned the last time it was asked.'}</p>
      {note && <Notice tone={note.tone} title={note.title}>{note.lines.length > 0 && <ul>{note.lines.map((l) => <li key={l}>{l}</li>)}</ul>}</Notice>}
      <ul className="providers">
        {d.providers.map((p) => (
          <li key={p.provider}>
            <div><h2>{p.label}</h2><p className={['ok', 'no_offers'].includes(p.status) ? 'good-text' : ['disabled', 'missing_key', 'never_run'].includes(p.status) ? 'soft' : 'bad-text'}>{['ok', 'no_offers'].includes(p.status) ? '✓ ' : ['disabled', 'missing_key', 'never_run'].includes(p.status) ? '' : '✕ '}{p.status_text}{p.last_error && <small> {p.last_error}</small>}</p></div>
            <p className="soft">Provides {p.capabilities.join(', ')}. {p.limitations}{p.key_required && !p.configured && !demo && ' Add its free key to .env, then restart.'}</p>
            <p className="small soft">{p.last_success ? `Last worked ${stamp(p.last_success)}` : 'Has not worked yet'}{p.source_as_of && `, data as of ${stamp(p.source_as_of)}`}</p>
            {p.provider !== 'manual' && !demo && <button disabled={!!busy} onClick={() => run(p.provider, async () => { const r = await post<{ text: string; status: string }>(`/providers/${p.provider}/test`); setNote({ tone: r.status === 'ok' ? 'info' : 'warn', title: `${p.label}: ${r.text}`, lines: [] }) })}>{busy === p.provider ? 'Testing...' : 'Test connection'}</button>}
            {p.provider === 'manual' && (
              <div className="inline-form"><input ref={file} type="file" accept=".csv,text/csv" aria-label="Price CSV" /><button disabled={!!busy} onClick={() => { const f = file.current?.files?.[0]; if (f) void run('import', async () => { const r = await upload<{ stored: number; errors: { line: number; error: string }[] }>('/quotes/import', f); setNote({ tone: r.errors.length ? 'warn' : 'info', title: `${r.stored} prices imported. Confirm each one below before it can qualify.`, lines: r.errors.map((e) => `Line ${e.line}: ${e.error}`) }); changed() }) }}>Import price CSV</button></div>
            )}
          </li>
        ))}
      </ul>

      {d.unconfirmed.length > 0 && <section><h2>Confirm imported prices</h2><p className="soft">Check each against the app. Unconfirmed prices never reach a ticket.</p><div className="scroll" tabIndex={0} role="region" aria-label="Imported prices"><table><tbody>{d.unconfirmed.map((q) => <tr key={q.quote_id}><th scope="row">{q.name} {q.threshold}+</th><td>{odds(q.odds_american)}</td><td>{BOOK[q.book_id] ?? q.book_id}</td><td>{stamp(q.source_as_of)}</td><td><button onClick={async () => { await post(`/quotes/${q.quote_id}/confirm`); after() }}>Confirm</button></td></tr>)}</tbody></table></div></section>}

      {!demo && <section><h2>Check feed prices against the app</h2>
        <p>{d.coverage_check.verified ? `Verified: ${d.coverage_check.matched} of ${d.coverage_check.checked} compared prices matched.` : `Feed prices cannot qualify until ${d.coverage_check.needed} have been compared with theScore Bet in Michigan and all of them match. So far ${d.coverage_check.matched} of ${d.coverage_check.checked} matched.`}</p>
        {d.to_compare.length > 0 && <div className="scroll" tabIndex={0} role="region" aria-label="Prices to compare"><table><thead><tr><th scope="col">Line</th><th scope="col">Feed</th><th scope="col">Feed time</th><th scope="col">Price you see in the app</th></tr></thead><tbody>{d.to_compare.map((q) => <CompareRow key={q.quote_id} q={q} done={after} />)}</tbody></table></div>}</section>}

      <div className="split">
        <section><h2>Odds credits</h2><dl className="facts"><div><dt>Used this period</dt><dd>{d.quota.used} of {d.quota.cap}</dd></div><div><dt>Can still be spent</dt><dd>{d.quota.spendable}</dd></div><div><dt>Held back</dt><dd>{d.quota.reserve}</dd></div><div><dt>Provider says left</dt><dd>{d.quota.provider_remaining ?? 'Not asked yet'}</dd></div></dl></section>
        <section><h2>What is stored</h2><dl className="facts"><div><dt>Games</dt><dd>{d.freshness.games.toLocaleString()}</dd></div><div><dt>Player-games</dt><dd>{d.freshness.player_games.toLocaleString()}</dd></div><div><dt>Newest box score</dt><dd>{d.freshness.box_scores ? midDay(d.freshness.box_scores) : 'None'}</dd></div><div><dt>Newest injury report</dt><dd>{stamp(d.freshness.injuries)}</dd></div><div><dt>Newest player price</dt><dd>{stamp(d.freshness.prices)}</dd></div></dl></section>
      </div>
      {d.last_run && <section><h2>Last refresh</h2><p className="soft">{d.last_run.slate_date}, {stamp(d.last_run.as_of)}</p><div className="scroll" tabIndex={0} role="region" aria-label="Last refresh steps"><table><tbody>{d.last_run.tasks.filter((t) => !t.task_id.startsWith('clock')).map((t) => <tr key={t.task_id}><th scope="row">{STEP[t.task_id] ?? t.task_id}</th><td className={t.status === 'FAILED' || t.status === 'BLOCKED' ? 'bad-text' : t.status === 'PASSED' ? 'good-text' : 'soft'}>{t.status.charAt(0) + t.status.slice(1).toLowerCase()}</td><td className="soft why">{t.status !== 'PASSED' && t.message}</td></tr>)}</tbody></table></div></section>}
      {d.drift.n > 0 && <section><h2>Forecast drift, last {d.drift.days} days</h2><p>Over {d.drift.n} top-four player-games the average PRA miss was {num(d.drift.pra_mae, 2)} (validation expected {num(d.drift.expected_pra_mae, 2)}), and players finished {num(Math.abs(d.drift.pra_bias ?? 0), 2)} {(d.drift.pra_bias ?? 0) < 0 ? 'below' : 'above'} forecast on average. Minutes missed by {num(d.drift.minutes_mae, 2)} (expected {num(d.drift.expected_minutes_mae, 2)}).</p></section>}
      {(d.events.length > 0 || d.identity_queue.length > 0) && <section><h2>Needs attention</h2><ul className="plain">{d.identity_queue.map((i) => <li key={i.id}>Could not match the name "{i.raw_value}" from {i.provider}</li>)}{d.events.map((e, i) => <li key={i}>{e.detail}</li>)}</ul></section>}
    </>
  )
}
