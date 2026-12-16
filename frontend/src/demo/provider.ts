import { browserTimezone, dateInZone, shiftDay } from '../api'
import type { Fixture, Preferences } from '../shared'
import { analysis, competitions, countries, demoVersion, favorite, fixtureById, fixturesBetween, sampleMarkets } from './fixtures'
import { archiveTicket, generateTicket, readTicket, savedTickets } from './tickets'
import { benchmark } from './performance'

const prefsKey = 'expresser-demo-settings'

function settings(): Preferences {
  try {
    const value = JSON.parse(localStorage.getItem(prefsKey) ?? 'null')
    if (typeof value?.timezone === 'string') {
      dateInZone(value.timezone)
      return value
    }
  } catch { /* Use device defaults when local preferences are invalid. */ }
  return { timezone: browserTimezone(), min_probability: .6, max_probability: .92 }
}

function page<T>(rows: T[], params: URLSearchParams) {
  const limit = Math.max(1, Math.min(200, Number(params.get('limit')) || 100))
  const offset = Math.max(0, Number(params.get('offset')) || 0)
  return { items: rows.slice(offset, offset + limit), limit, offset, total_capped: rows.length }
}

function history(rows: Fixture[], params: URLSearchParams) {
  const competition = params.get('competition_id')
  const key = params.get('market_key')
  const outcome = params.get('outcome')
  return rows.filter(f => f.status === 'final' && (!competition || Number(competition) === f.competition_id))
    .reverse().flatMap(f => {
      const picks = sampleMarkets(f.id).slice(0, 4).sort((a, b) => b.p_full_win - a.p_full_win)
      const pick = key ? picks.find(p => p.key === key) : picks[0]
      if (!pick) return []
      const home = f.home_goals!, away = f.away_goals!
      const won = pick.key === 'P1' ? home > away : pick.key === 'P2' ? away > home
        : pick.key === '1X' ? home >= away : away >= home
      const result = won ? 'won' : 'lost'
      if (outcome && outcome !== result) return []
      return [{
        ...f, fixture_name: f.home_team + ' vs ' + f.away_team, final_score: { home, away },
        market_label: pick.label, p_full_win: pick.p_full_win, reliability: pick.reliability,
        outcome: result, model_version: demoVersion, created_at: f.last_refreshed,
        alternatives: picks.filter(p => p.key !== pick.key),
      }]
    })
}

export function demoRequest(url: string, init?: RequestInit): unknown {
  init?.signal?.throwIfAborted()
  const [path, query] = url.split('?')
  const params = new URLSearchParams(query)
  const method = init?.method ?? 'GET'
  const body = () => JSON.parse(typeof init?.body === 'string' ? init.body : '{}')
  if (method === 'PATCH' && path === '/settings') {
    const { timezone } = body()
    if (typeof timezone !== 'string' || !timezone.trim()) throw new Error('Select a time zone.')
    dateInZone(timezone)
    const value = { ...settings(), timezone }
    localStorage.setItem(prefsKey, JSON.stringify(value))
    return value
  }
  const now = Date.now()
  if (method === 'POST' && path === '/tickets/generate') return generateTicket(body(), now)
  const ticketId = path.match(/^\/tickets\/(\d+)(\/archive)?$/)
  if (method === 'PATCH' && ticketId?.[2]) return archiveTicket(Number(ticketId[1]), body().archived === true)
  if (method !== 'GET') throw new Error('This action is unavailable in Demo Mode.')

  const timezone = params.get('timezone_name') ?? settings().timezone
  const today = dateInZone(timezone, new Date(now))
  switch (path) {
    case '/settings': return settings()
    case '/model-status': return { active_model: demoVersion, market_mode: 'synthetic',
      latest_coverage_check: null, prospective_candidate: 'unavailable' }
    case '/countries': return countries
    case '/competitions': {
      const first = today, last = shiftDay(today, 6), upcoming = true
      return competitions.map(c => ({
        ...c, ...(c.country ? { league_window: { first, last, upcoming } } : { cup_window: { first, last, upcoming } }),
      }))
    }
    case '/benchmark': return benchmark(today)
    case '/overview': {
      const rows = fixturesBetween(shiftDay(today, -14), shiftDay(today, 6), timezone, now)
      const scheduled = rows.filter(row => row.status === 'scheduled').length
      return { competitions: competitions.length, scheduled, finished: rows.length - scheduled,
        eligible: scheduled, predictions: scheduled, as_of: new Date(now).toISOString(), model_version: demoVersion }
    }
    case '/fixtures': {
      const rows = fixturesBetween(params.get('local_from') ?? today, params.get('local_to') ?? today, timezone, now)
        .filter(f => params.get('active') === 'false' || f.status === 'scheduled')
      if (params.get('favorites_only') !== 'true') return page(rows, params)
      const minWin = Number(params.get('min_win_percent') ?? 80) / 100
      return page(rows.flatMap(f => {
        const pick = favorite(f, minWin, params.get('double_chance_only') === 'true')
        return pick ? [{ ...f, favorite: pick }] : []
      }), params)
    }
    case '/tickets': return page(savedTickets().filter(ticket =>
      !params.get('archived') || String(ticket.archived) === params.get('archived')), params)
    case '/predictions/history': {
      const from = params.get('date_from') || shiftDay(today, -14)
      const to = params.get('date_to') || today
      return page(history(fixturesBetween(from, to, timezone, now), params), params)
    }
  }
  if (ticketId && !ticketId[2]) {
    const ticket = readTicket(Number(ticketId[1]))
    if (!ticket) throw new Error('Saved demo accumulator is unavailable.')
    return ticket
  }
  const match = path.match(/^\/fixtures\/(\d+)(\/analysis)?$/)
  if (match) {
    const fixture = fixtureById(Number(match[1]), now)
    if (!fixture) throw new Error('Sample fixture is unavailable.')
    return match[2] ? analysis(fixture) : fixture
  }
  throw new Error('This data is unavailable in Demo Mode.')
}
