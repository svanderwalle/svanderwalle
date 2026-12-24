let zone = 'America/Detroit'
export const setZone = (z: string) => { zone = z }

/** Percent that never rounds up across a floor: 69.99% shows as 69.9%, not 70%. */
export const pct = (p: number | null | undefined, digits = 1) =>
  p == null ? 'n/a' : `${(Math.floor(p * 100 * 10 ** digits + 1e-9) / 10 ** digits).toFixed(digits)}%`

/** For joint chances that can be tiny. */
export const tinyPct = (p: number | null | undefined) =>
  p == null ? 'n/a' : p >= 0.1 ? pct(p, 1) : p >= 0.01 ? pct(p, 2) : p > 0 ? `${(p * 100).toPrecision(2)}%` : '0%'

export const odds = (a: number | null | undefined) => (a == null ? 'none' : a > 0 ? `+${Math.round(a)}` : `${Math.round(a)}`)
export const num = (x: number | null | undefined, d = 1) => (x == null ? 'n/a' : x.toFixed(d))
export const signed = (x: number | null | undefined, d = 1) => (x == null ? 'n/a' : `${x > 0 ? '+' : ''}${x.toFixed(d)}`)
export const signedPct = (x: number | null | undefined, d = 0) => (x == null ? 'n/a' : `${x > 0 ? '+' : ''}${(x * 100).toFixed(d)}%`)

export const time = (iso: string | null | undefined) =>
  iso ? new Intl.DateTimeFormat('en-US', { timeZone: zone, hour: 'numeric', minute: '2-digit' }).format(new Date(iso)) : 'time not set'
export const stamp = (iso: string | null | undefined) =>
  iso ? new Intl.DateTimeFormat('en-US', { timeZone: zone, month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', timeZoneName: 'short' }).format(new Date(iso)) : 'never'
const cal = (d: string, o: Intl.DateTimeFormatOptions) => new Intl.DateTimeFormat('en-US', { timeZone: 'UTC', ...o }).format(new Date(`${d}T12:00:00Z`))
export const longDay = (d: string) => cal(d, { weekday: 'long', month: 'long', day: 'numeric' })
export const shortDay = (d: string) => cal(d, { month: 'numeric', day: 'numeric' })
export const midDay = (d: string) => cal(d, { month: 'short', day: 'numeric', year: 'numeric' })

/** Value for a datetime-local input, in the viewer's own clock. */
export const localInput = (iso: string) => {
  const d = new Date(iso)
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
}

export const STATUS: Record<string, string> = {
  active: 'Active', available: 'Available', probable: 'Probable', questionable: 'Questionable', doubtful: 'Doubtful',
  out: 'Out', unknown: 'No report',
}
export const VERDICT: Record<string, string> = {
  selected: 'On ticket', qualified_not_chosen: 'Qualified, not used', lines_fail: 'No line qualifies',
  no_quote: 'No price', not_eligible: 'Not eligible',
}
export const BOOK: Record<string, string> = { thescore_bet: 'theScore Bet', demo_book: 'Demo book (invented)' }

/** A range of chances. Near 0 or 100 it needs a decimal, or both ends read the same. */
export const span = (lo: number | null | undefined, hi: number | null | undefined) => {
  if (lo == null || hi == null) return 'n/a'
  const d = lo > 0.95 || hi < 0.05 ? 1 : 0
  return `${pct(lo, d)} to ${pct(hi, d)}`
}
