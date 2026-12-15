import { dateInZone } from '../api'
import type { Leg, Ticket } from '../shared'
import type { TicketFilterState } from '../TicketFilters'
import { demoSource, fixturesBetween, sampleMarkets } from './fixtures'

type Criteria = Partial<TicketFilterState> & { min_odds?: number | null; max_odds?: number | null }
const prefix = 'expresser-demo-ticket:'

export function readTicket(id: number): Ticket | undefined {
  try {
    const value = JSON.parse(localStorage.getItem(prefix + id) ?? 'null')
    if (value?.id === id && Array.isArray(value.legs) && typeof value.name === 'string') return value
  } catch { /* Invalid saved draft. */ }
}

export function savedTickets() {
  return Object.keys(localStorage).flatMap(key => {
    if (!key.startsWith(prefix)) return []
    const ticket = readTicket(Number(key.slice(prefix.length)))
    return ticket ? [ticket] : []
  }).sort((a, b) => (b.created_at ?? '').localeCompare(a.created_at ?? ''))
}

export function archiveTicket(id: number, archived: boolean) {
  const ticket = readTicket(id)
  if (!ticket) throw new Error('Saved demo accumulator is unavailable.')
  const next = { ...ticket, archived }
  localStorage.setItem(prefix + id, JSON.stringify(next))
  return next
}

export function generateTicket(criteria: Criteria, now: number) {
  const { start_date, end_date, timezone, min_legs = 1, max_legs = 5, min_probability = 0,
    max_probability = 1, min_odds, max_odds, include_competitions, exclude_competitions, include_countries,
    allowed_market_families, allowed_market_keys, max_per_day = 20, max_per_competition = 20 } = criteria
  if (!start_date || !end_date || !timezone) throw new Error('Select an accumulator date range.')
  if (!Number.isInteger(min_legs) || !Number.isInteger(max_legs) || min_legs < 1 || max_legs < min_legs || max_legs > 20)
    throw new Error('Select between 1 and 20 matches and check the minimum and maximum.')
  if (max_probability != null && min_probability > max_probability) throw new Error('Check the probability range.')
  if (min_odds != null && max_odds != null && min_odds > max_odds) throw new Error('Check the odds range.')
  if (criteria.reliable_data_only || !criteria.include_exploratory)
    return { tickets: [], reason: 'Allow exploratory estimates to build with the synthetic demo data.' }

  const candidates = fixturesBetween(start_date, end_date, timezone, now).flatMap(fixture => {
    if (fixture.status !== 'scheduled' ||
        exclude_competitions?.includes(fixture.competition_id) ||
        (include_competitions?.length && !include_competitions.includes(fixture.competition_id)) ||
        (include_countries?.length && !include_countries.includes(fixture.country ?? '')) ||
        (criteria.include_international === false && !fixture.country) ||
        (criteria.domestic_top_only && fixture.competition_type !== 'domestic_top')) return []
    const picks = sampleMarkets(fixture.id).filter(pick => {
      const family = pick.key.split(':')[0]
      const price = fixture.odds?.prices[pick.key]
      const minimum = criteria.line_min_probability?.[pick.key] ?? criteria.family_min_probability?.[family] ?? min_probability
      return (!allowed_market_families || allowed_market_families.includes(family)) &&
        (!allowed_market_keys || allowed_market_keys.includes(pick.key)) &&
        pick.p_full_win > 0 && pick.p_full_win < 1 &&
        pick.p_full_win >= minimum && pick.p_full_win <= (max_probability ?? 1) &&
        ((min_odds == null && max_odds == null) || (price != null && price >= (min_odds ?? 1) && price <= (max_odds ?? 1000)))
    })
    const pick = picks.sort((a, b) => b.p_full_win - a.p_full_win)[0]
    return pick ? [{ fixture, pick }] : []
  }).sort((a, b) => b.pick.p_full_win - a.pick.p_full_win)

  const days = new Map<string, number>(), competitions = new Map<number, number>()
  const legs: Leg[] = []
  for (const { fixture, pick } of candidates) {
    const day = dateInZone(timezone, new Date(fixture.kickoff_utc!))
    const dayCount = days.get(day) ?? 0, competitionCount = competitions.get(fixture.competition_id) ?? 0
    if (dayCount >= max_per_day || competitionCount >= max_per_competition) continue
    days.set(day, dayCount + 1)
    competitions.set(fixture.competition_id, competitionCount + 1)
    legs.push({
      fixture_id: fixture.id, kickoff_utc: fixture.kickoff_utc, competition_name: fixture.competition_name,
      home_team: fixture.home_team, away_team: fixture.away_team,
      market_key: pick.key, market: pick.label, p_full_win: pick.p_full_win, p_push: pick.p_push,
      reliability: pick.reliability, price: fixture.odds?.prices[pick.key] ?? null, bookmaker: fixture.odds?.provider,
      predicted_at: fixture.last_refreshed, odds_observed_at: fixture.odds?.checked_at, mode: 'synthetic',
    })
    if (legs.length >= max_legs) break
  }
  if (!legs.length) return { tickets: [], reason: 'No sample selections match the criteria. Try the next seven days or change the filters.' }
  const allWin = legs.reduce((p, leg) => p * leg.p_full_win!, 1)
  const noLoss = legs.reduce((p, leg) => p * (leg.p_full_win! + leg.p_push!), 1)
  const shortfall = Math.max(0, min_legs - legs.length)
  const random = crypto.getRandomValues(new Uint32Array(2))
  const id = random[0] * 65536 + (random[1] >>> 16)
  const ticket: Ticket = {
    id, name: 'Demo accumulator', legs, created_at: new Date(now).toISOString(), status: 'unsettled',
    archived: false, exploratory: true, complete: !shortfall, shortfall, filters: { ...criteria, max_legs },
    total_odds: legs.every(leg => leg.price != null) ? legs.reduce((price, leg) => price * leg.price!, 1) : null,
    probability_independence: allWin, probability_no_loss_independence: noLoss,
    probability_push_no_loss_independence: noLoss - allWin,
    warnings: ['Synthetic selections and prices for demonstration.'],
  }
  localStorage.setItem(prefix + id, JSON.stringify(ticket))
  return { tickets: [ticket] }
}

export function demoTicketFile(id: number, format: 'csv' | 'json') {
  const ticket = readTicket(id)
  if (!ticket) throw new Error('Saved demo accumulator is unavailable.')
  if (format === 'json') {
    return new Blob([JSON.stringify({ data_source: demoSource, ...ticket }, null, 2)], { type: 'application/json' })
  }
  const rows = [['Data source', 'Kickoff UTC', 'Home', 'Away', 'Selection', 'Sample probability', 'Sample price'],
    ...ticket.legs.map(leg => [demoSource, leg.kickoff_utc, leg.home_team, leg.away_team, leg.market, leg.p_full_win, leg.price])]
  return new Blob([rows.map(row => row.map(value => '"' + String(value ?? '').replaceAll('"', '""') + '"').join(',')).join('\r\n')],
    { type: 'text/csv;charset=utf-8' })
}
