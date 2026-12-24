export type ProfileId = 'conservative' | 'higher_risk'
export type Reason = { code: string; text: string }
export type Verdict = { state: string; threshold: number | null; reasons: Reason[] }
export type Hit = { hits: number; n: number; rate: number | null; ci_low: number | null; ci_high: number | null }
export type Quantiles = Record<'10' | '25' | '50' | '75' | '90', number>

export interface Meta {
  mode: 'demo' | 'live'; now: string; today: string; timezone: string
  model: { version: string; gate_passed: number; dataset: string; created_at: string } | null
  profiles: Record<ProfileId, { label: string; floor: number; floors: number[]; preferred: number; target: number }>
  sportsbook: string; quote_max_age_minutes: number; scheduler_running: boolean; unconfirmed_quotes: number
}

export interface PlayerCard {
  player_id: number; name: string; pos: string; status: string; status_reason: string | null
  rank_all: number | null; rank_eligible: number | null; minutes: number | null; minutes_vs_recent: number | null
  pra: number | null; quantiles: Quantiles | null; if_active: boolean; confidence: string
  l10: { pra: number; date: string; opp: string }[]; l10_mean: number | null; season_mean: number | null
  line_at_70: number | null; lines: { k: number; p: number; american: number }[]; priced: boolean
  blocks: Reason[]; verdicts: Partial<Record<ProfileId, Verdict>>
}
export interface TeamSide {
  team_id: number; abbr: string; name: string
  report: { submitted: boolean; reported_at: string | null; unread_rows: number } | null
  top: PlayerCard[]; rest: PlayerCard[]; counts: { considered: number; forecast: number; out: number }
}
export interface Lines {
  book: string; as_of: string; home_spread?: number; total?: number; home_points?: number; away_points?: number
  home_moneyline?: number; away_moneyline?: number; home_win?: number
}
export interface Game {
  game_id: string; tip_utc: string | null; status: string; arena: string | null; neutral: boolean; started: boolean
  lines: Lines | null
  environment: { expected_home_margin: number; margin_source: string; p_blowout: number; pace: number } | null
  home: TeamSide; away: TeamSide
}
export interface Slate {
  date: string; now: string; blocked?: string[]
  run: { run_id: string; as_of: string; model_version: string; availability_changed: boolean } | null
  games: Game[]
  summary: {
    games: number; players_considered: number; players_forecast: number; unresolved: number; out: number
    teams_without_report: number; top_four_priced: number; top_four: number
    tickets: Partial<Record<ProfileId, { count: number; target: number; state: string; p_joint: number | null }>>
  }
}

export interface Leg {
  player_id: number; game_id: string; threshold: number; p: number; p_low: number; p_high: number
  american: number | null; implied: number | null; fair_american: number | null; ev: number | null; confidence: string
  reasons: Reason[]; name: string; team: string; opp: string; home: boolean; tip_utc: string | null; status: string
  minutes: number; minutes_range: [number, number] | null; pra: number; quantiles: Quantiles
  minutes_vs_recent: number | null; l10: Hit; l20: Hit; h2h: Hit; l10_mean: number | null; l20_mean: number | null
  result?: { result: string; actual_pra: number | null } | null
}
export interface Ticket {
  parlay_id: string; profile: ProfileId; floor: number; as_of: string; state: string; target: number; count: number
  slate_date: string; legs: Leg[]; preview: Leg[]; review: string[]
  summary: {
    p_joint: number | null; p_joint_low?: number; p_joint_high?: number; p_independent?: number; p_any_miss?: number
    p_joint_sim_se?: number; illustrative_decimal?: number | null; games?: number; largest_game?: number
    pairs?: { a: string; b: string; phi: number }[]
    bundle?: { american: number; decimal: number; break_even: number; ev_if_all_play: number }
  }
  excluded: { player_id: number; name: string; team: string; game_id: string; pra: number | null; state: string; threshold: number | null; reasons: Reason[] }[]
  pool: { lines: number; priced: number; qualified_lines: number; qualified_players: number }
  settlement_verified: boolean
  lineage: { run_id: string; model_version: string; forecast_as_of: string; config_hash: string }
  flags: { prices_expired: boolean; oldest_price_minutes: number | null; started_games: string[]; availability_changed: boolean }
}

export interface PlayedGame {
  game_id: string; game_date: string; opp: string; home: number; pts: number; reb: number; ast: number; pra: number
  minutes: number; starter: number | null; overtime: number | null; team_id: number
}
export interface Windowed {
  n: number; mean: number | null; sd: number | null; median: number | null; p10: number | null; p25: number | null
  p75: number | null; min: number | null; max: number | null; minutes_mean: number | null; minutes_sd: number | null; per_minute: number | null
}
export interface LadderRow {
  threshold: number; p: number; p_low: number; p_high: number; confidence: string; american: number | null
  implied: number | null; ev: number | null; ev_low: number | null; ev_high: number | null; fair_american: number | null
  quote_source: string | null; quote_as_of: string | null; l10: Hit; l20: Hit; season: Hit; h2h: Hit
  misses: Record<'l10' | 'l20' | 'season', { n: number; misses: number; severe_misses: number }>
  profiles: Record<ProfileId, Reason[]>
}
export interface PlayerResearch {
  player_id: number; game_id: string; team_id: number; opp_team_id: number; name: string; pos_group: string; team: string; opp: string; home: number
  tip_utc: string | null; game_date: string; season: string; as_of: string; model_version: string; gate_passed: boolean
  status: string; status_reason: string | null; status_at: string | null; status_source: string | null
  minutes: number; minutes_range: [number, number] | null; components: [number, number, number]; pra: number; if_active: boolean
  quantiles: Quantiles | null; pmf: number[] | null; scenarios: Record<string, number>; blocks: Reason[]
  confidence: string; confidence_notes: string[]; rank_all: number | null; rank_eligible: number | null
  windows: Record<'season' | 'l5' | 'l10' | 'l20' | 'l40' | 'h2h', Windowed>
  impact: {
    minutes_vs_recent: number | null; vacated_minutes: number; vacated_same_position: number; returning_minutes: number
    opponent_effect: Record<'pts' | 'reb' | 'ast', number>; pace_effect: number; rest_days: number; back_to_back: boolean
    four_in_six: boolean; previous_overtime: boolean; days_since_last_game: number | null; share_of_last_10: number
    minutes_sd: number | null; model_disagreement: number
  }
  last20: PlayedGame[]; absences: { game_date: string; opp: string; reason: string | null }[]; h2h: PlayedGame[]
  table: LadderRow[]; severe_margin: number; lowest: number[]
  listed_players: { player_id: number; name: string; status: string; minutes: number; reason: string | null; same_team: boolean }[]
}

export interface Bucket {
  bucket: string; low: number; high: number; player_games: number; mean_p: number | null; observed: number | null
  ci_low: number | null; ci_high: number | null; supported: boolean
}
type Score = { brier: number; log_loss: number; ece: number }
export interface ModelStatus {
  champion: null | {
    version: string; created_at: string; dataset: string; gate_passed: boolean
    report: {
      variant: string; blocks: { from: string; to: string; role: string }[]; trained_rows: number; test_player_games: number
      scores: Record<string, Score>; final_block_scores: Record<string, Score>; point: Record<string, number>
      buckets: Bucket[]; segments: Record<string, Bucket[]>; gate: { passed: boolean; failures: string[] }
    }
  }
  gates: Record<string, number | boolean>
  versions: { version: string; created_at: string; variant: string; dataset: string; state: string; gate_passed: number }[]
}
export interface QuoteRow {
  quote_id: number; game_id: string; source: string; book_id: string; threshold: number; line: number; line_operator: string
  odds_american: number; source_as_of: string; name: string; player_id: number; note: string | null
}
export interface Quality {
  providers: {
    provider: string; label: string; enabled: boolean; configured: boolean; key_required: boolean; status: string; status_text: string
    capabilities: string[]; limitations: string; last_success: string | null; last_attempt: string | null
    source_as_of: string | null; last_error: string | null
  }[]
  quota: { cap: number; reserve: number; used: number; spendable: number; provider_remaining: number | null; period_started: string }
  freshness: { box_scores: string | null; injuries: string | null; prices: string | null; games: number; player_games: number }
  coverage_check: { checked: number; matched: number; needed: number; verified: boolean }
  last_run: null | { run_id: string; kind: string; slate_date: string; as_of: string; state: string; tasks: { task_id: string; status: string; message: string | null }[] }
  events: { severity: string; code: string; detail: string; created_at: string }[]
  identity_queue: { id: number; provider: string; raw_value: string; created_at: string }[]
  unconfirmed: QuoteRow[]; to_compare: QuoteRow[]
  drift: { days: number; n: number; pra_mae: number | null; pra_bias: number | null; minutes_mae: number | null; expected_pra_mae: number | null; expected_minutes_mae: number | null }
}
export interface History {
  tickets: {
    parlay_id: string; slate_date: string; profile: ProfileId; count: number; p_joint: number | null; hits: number; misses: number
    did_not_play: number; settled: boolean
    legs: { seq: number; name: string; threshold: number; p_hit: number; odds_american: number; result: string | null; actual_pra: number | null }[]
  }[]
  flat: Record<ProfileId, { legs: number; hits: number; net: number; expected: number }>
  reliability: { bucket: string; low: number; high: number; n: number; mean_p: number | null; observed: number | null; ci_low: number | null; ci_high: number | null }[]
  misses: {
    forecast_id: number; name: string; team: string; game_date: string; player_id: number; game_id: string; run_id: string
    pra_mean: number; minutes_mean: number; actual_pra: number; actual_minutes: number; minutes_contribution: number
    production_contribution: number; category: string; detail: { margin: number; overtime: boolean; pts: number; reb: number; ast: number }
  }[]
  categories: { category: string; n: number }[]
}
export interface Job { state: 'idle' | 'running' | 'done' | 'blocked' | 'failed'; error?: string | null; tasks?: Record<string, string>; date?: string }
