import { useEffect, useState } from 'react'
import { ApiError, get, post, useGet } from './api'
import { Notice } from './components/ui'
import { setZone, stamp } from './format'
import { usePlace } from './nav'
import { PlayerPanel } from './components/PlayerPanel'
import { Compare } from './pages/Compare'
import { Connections } from './pages/Connections'
import { Dashboard } from './pages/Dashboard'
import { Evidence } from './pages/Evidence'
import { Results } from './pages/Results'
import { TicketPage } from './pages/TicketPage'
import type { Job, Meta } from './types'

const TABS = [['/', 'Dashboard'], ['/parlay-1', 'Parlay 1: Conservative'], ['/parlay-2', 'Parlay 2: Higher risk']] as const
const MORE = [['/evidence', 'Model evidence'], ['/results', 'Paper results'], ['/connections', 'Data connections']] as const

function SignIn({ onDone }: { onDone: () => void }) {
  const [token, setToken] = useState('')
  const [error, setError] = useState('')
  return (
    <main className="signin">
      <h1>PRA Intelligence</h1>
      <form onSubmit={async (e) => { e.preventDefault(); try { await post('/session', { token }); onDone() } catch (x) { setError((x as ApiError).message) } }}>
        <label>Access token<input type="password" autoComplete="current-password" value={token} onChange={(e) => setToken(e.target.value)} required /></label>
        <button className="primary">Sign in</button>
        {error && <p className="bad-text" role="alert">{error}</p>}
      </form>
    </main>
  )
}

export function App() {
  const { path, q, go } = usePlace()
  const meta = useGet<Meta>('/meta')
  const [signin, setSignin] = useState(false)
  const [version, setVersion] = useState(0) // bumps after anything changes server-side
  const [job, setJob] = useState<Job>({ state: 'idle' })
  const [jobNote, setJobNote] = useState<{ tone: 'info' | 'bad' | 'warn'; text: string } | null>(null)

  useEffect(() => {
    const f = () => setSignin(true)
    addEventListener('signin', f)
    return () => removeEventListener('signin', f)
  }, [])

  const running = job.state === 'running'
  useEffect(() => {
    if (!running) return
    const t = setInterval(async () => {
      try {
        const j = await get<Job>('/refresh')
        if (j.state === 'running') return
        setJob(j)
        setVersion((v) => v + 1)
        void meta.reload()
        setJobNote(j.state === 'done' ? { tone: 'info', text: 'Slate refreshed.' }
          : { tone: 'bad', text: j.error ?? 'The refresh stopped before a forecast could be published. Data connections shows which step failed.' })
      } catch { /* the next tick tries again */ }
    }, 1200)
    return () => clearInterval(t)
  }, [running])

  if (signin) return <SignIn onDone={() => { setSignin(false); void meta.reload(); setVersion((v) => v + 1) }} />
  if (!meta.data) return <main className="signin">{meta.error ? <Notice tone="bad" title="Cannot load the app">{meta.error.message}</Notice> : <p>Loading...</p>}</main>

  const m = meta.data
  setZone(m.timezone)
  const date = q.get('date') ?? m.today
  const changed = () => { setVersion((v) => v + 1); void meta.reload() }
  const refresh = async (spend: boolean) => {
    setJobNote(null)
    try { setJob(await post<Job>('/refresh', { date, spend_odds_credits: spend })) } catch (e) { setJobNote({ tone: 'bad', text: (e as Error).message }) }
  }
  const open = (player: number, game: string, run?: string) => go(path, { player: String(player), game, run: run ?? null })
  const link = ([to, label]: readonly [string, string]) => (
    <a key={to} href={to} aria-current={path === to ? 'page' : undefined} onClick={(e) => { if (e.metaKey || e.ctrlKey) return; e.preventDefault(); go(to, { player: null, game: null, run: null }) }}>{label}</a>
  )
  const common = { meta: m, date, version, open }

  return (
    <>
      {m.mode === 'demo' && <div className="demo" role="note"><strong>Demo.</strong> Every team, player, result and price here is invented. The clock is frozen at {stamp(m.now)}.</div>}
      <header>
        <div className="bar">
          <span className="brand">PRA Intelligence</span>
          <nav className="tabs" aria-label="Main">{TABS.map(link)}</nav>
          <nav className="more" aria-label="Supporting pages">{MORE.map(link)}</nav>
        </div>
      </header>
      <main>
        {jobNote && <Notice tone={jobNote.tone}>{jobNote.text} <button className="text" onClick={() => setJobNote(null)}>Dismiss</button></Notice>}
        {m.unconfirmed_quotes > 0 && path !== '/connections' && <Notice tone="warn">{m.unconfirmed_quotes} imported price{m.unconfirmed_quotes === 1 ? ' is' : 's are'} waiting for you to confirm. <button className="text" onClick={() => go('/connections')}>Review prices</button></Notice>}
        {path === '/parlay-1' ? <TicketPage key="c" profile="conservative" {...common} go={go} />
          : path === '/parlay-2' ? <TicketPage key="h" profile="higher_risk" {...common} go={go} />
          : path === '/compare' ? <Compare {...common} />
          : path === '/evidence' ? <Evidence />
          : path === '/results' ? <Results open={open} meta={m} />
          : path === '/connections' ? <Connections meta={m} version={version} changed={changed} />
          : <Dashboard {...common} go={go} refresh={refresh} running={running} />}
      </main>
      <footer>Research only. This app cannot place bets, and no selection is guaranteed. If betting stops being fun, call 1-800-GAMBLER.</footer>
      {q.get('player') && q.get('game') && (
        <PlayerPanel key={`${q.get('player')}-${q.get('run')}`} playerId={q.get('player')!} gameId={q.get('game')!} runId={q.get('run')} meta={m} version={version} changed={changed}
          onClose={() => go(path, { player: null, game: null, run: null })} />
      )}
    </>
  )
}
