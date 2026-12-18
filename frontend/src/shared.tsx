import type { ReactNode } from 'react'
import type { RecordValue } from './api'

export type Competition = {
  id: number
  code: string
  league_window?: { first: string; last: string; upcoming: boolean } | null
  cup_window?: { first: string; last: string; upcoming: boolean } | null
  name: string
  country?: string
  type?: string
  data_status?: string
  eligible?: boolean
  provider?: string
}
export type Country = { code: string; name: string; confederation: string; data_status: string }
export type Pick = {
  key?: string
  market_key?: string
  label?: string
  p_full_win?: number
  p_push?: number
  reliability?: string
  quality?: string
}
export type Odds = { source: string; provider: string; checked_at: string; prices: Record<string, number> }
export type Fixture = {
  id: number
  competition_code?: string
  country?: string
  provider?: string
  home_goals?: number | null
  away_goals?: number | null
  result_detail?: { period: string; display_score?: [number, number]; penalties?: [number, number] } | null
  result_pending?: boolean
  competition_id: number
  kickoff_utc?: string
  match_date?: string
  schedule_precision?: string
  home_team?: string
  away_team?: string
  competition_name?: string
  competition_type?: string
  status?: string
  data_status?: string
  data_quality?: string
  favorite?: {
    key: 'P1' | 'P2' | '1X' | 'X2'
    probability: number
    source: 'model' | 'odds' | 'hybrid'
    price: number | null
  }
  best_pick?: Pick
  odds?: Odds | null
  odds_status?: string
  explanation?: string
  form_last5?: { home?: string[]; away?: string[] }
  last_refreshed?: string
}
export type Leg = {
  fixture_id: number
  price?: number | null
  predicted_at?: string
  odds_observed_at?: string
  odds_status?: string
  mode?: string
  bookmaker?: string | null
  kickoff_utc?: string
  competition_name?: string
  market_key: string
  manual_override?: boolean
  label?: string
  market?: string
  home_team?: string
  away_team?: string
  p_full_win?: number
  p_push?: number
  reliability?: string
  fixture?: Fixture
  outcome?: string
}
export type Ticket = {
  id: number
  name: string
  legs: Leg[]
  complete?: boolean
  shortfall?: number
  mixed_bookmakers?: boolean
  odds_status?: string
  probability_no_loss_independence?: number
  probability_push_no_loss_independence?: number
  total_odds?: number | null
  probability_independence?: number
  status?: string
  archived?: boolean
  exploratory?: boolean
  filters?: RecordValue
  created_at?: string
  revision?: number
  warnings?: string[]
}
export type Provider = {
  name?: string
  id?: string
  status?: string
  last_success_at?: string
  remaining?: number
  used?: number
  reason?: string
  coverage?: string
}
export type Page = 'overview' | 'matches' | 'favorites' | 'analysis' | 'tickets' | 'models' | 'settings'

export const exploratory = (ticket: Ticket) =>
  ticket.exploratory === true ||
  ticket.filters?.include_exploratory === true ||
  ticket.legs?.some((leg) => leg.reliability === 'unvalidated')

export function Card({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="card">
      <h3>{title}</h3>
      {children}
    </section>
  )
}

export function Empty({ text = 'Data unavailable. Refresh sources and check coverage.' }: { text?: string }) {
  return <p className="muted">{text}</p>
}

export type Preferences = { timezone: string; min_probability: number; max_probability: number }

export function readRecent(): number[] {
  try {
    const ids = JSON.parse(sessionStorage.getItem('expresser-recent') || '[]')
    return Array.isArray(ids) ? ids.filter(Number.isSafeInteger).slice(0, 3) : []
  } catch {
    return []
  }
}
