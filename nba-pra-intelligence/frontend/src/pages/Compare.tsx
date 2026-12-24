import { useGet } from '../api'
import { Notice } from '../components/ui'
import { pct, tinyPct } from '../format'
import type { Meta, Ticket } from '../types'
import { LegTable } from './TicketPage'

export function Compare({ meta, date, version, open }: { meta: Meta; date: string; version: number; open: (p: number, g: string) => void }) {
  const a = useGet<Ticket | null>(`/research/parlays/latest?date=${date}&profile=conservative&v=${version}`)
  const b = useGet<Ticket | null>(`/research/parlays/latest?date=${date}&profile=higher_risk&v=${version}`)
  const err = a.error ?? b.error
  if (err) return <Notice tone="warn" title="Nothing to compare">{err.message}</Notice>
  if (a.loading || b.loading) return <p>Loading...</p>
  if (!a.data || !b.data) return <><h1>Compare tickets</h1><Notice tone="warn" title="No tickets yet">Refresh this day's slate on the Dashboard first.</Notice></>
  const key = (l: { player_id: number; threshold: number }) => `${l.player_id}-${l.threshold}`
  const same = new Set(a.data.legs.map(key).filter((k) => b.data!.legs.some((l) => key(l) === k)))
  const players = a.data.legs.filter((l) => b.data!.legs.some((m) => m.player_id === l.player_id && m.threshold !== l.threshold))
  return (
    <>
      <h1>Compare tickets</h1>
      <p>{same.size} leg{same.size === 1 ? ' is' : 's are'} identical on both tickets, and {players.length} player{players.length === 1 ? ' appears' : 's appear'} on both at different lines{players.length > 0 && `: ${players.map((l) => l.name).join(', ')}`}. If a shared player misses, both tickets lose.</p>
      {[a.data, b.data].map((t) => (
        <section key={t.profile}><h2>{meta.profiles[t.profile].label}</h2><p className="soft">{t.count} of {t.target} legs, each at {pct(t.floor, 0)} or better. {t.summary.p_joint != null && `${tinyPct(t.summary.p_joint)} chance all hit.`}</p>
          {t.count > 0 ? <LegTable legs={t.legs} open={open} shared={same} /> : <Notice>Nothing qualified.</Notice>}</section>
      ))}
    </>
  )
}
