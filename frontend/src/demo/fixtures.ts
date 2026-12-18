import { localDayRange } from '../api'
import type { Report } from '../Analysis'
import type { Competition, Country, Fixture } from '../shared'
import type { PopularMarketsData } from '../PopularMarkets'

export const demoSource = 'Synthetic demo data'
export const demoVersion = 'Illustrative sample'
export const dayMs = 86_400_000
const dayZero = 719_162 // Number of days from year 1 to the Unix epoch.
const lastDay = Date.parse('9999-12-31T00:00:00Z') / dayMs
const slotsPerDay = 16

export const countries: Country[] = [
  ['ENG', 'England'], ['DE', 'Germany'], ['ES', 'Spain'], ['IT', 'Italy'],
].map(([code, name]) => ({ code, name, confederation: 'UEFA', data_status: 'fresh' }))

const catalog = [
  { code: 'eng.1', name: 'English Premier Division', country: 'ENG',
    clubs: ['Northbridge Albion', 'Wychford Rovers', 'Merefield Town', 'South Quay FC', 'Barrowmere Athletic', 'Ashcombe United'] },
  { code: 'de.1', name: 'German First Division', country: 'DE',
    clubs: ['Rheinhafen 04', 'Lindenstadt SV', 'Bergtal 96', 'Westbrück SC', 'Adler Neuheim', 'Eichenfeld 08'] },
  { code: 'es.1', name: 'Spanish First Division', country: 'ES',
    clubs: ['Atlético Valdora', 'Deportivo Ríoverde', 'Unión Maravela', 'Club Sierra Azul', 'Racing Costa Serena', 'Vega Alta CF'] },
  { code: 'it.1', name: 'Italian First Division', country: 'IT',
    clubs: ['AC Montevento', 'US Porto Lume', 'Sportiva Bellariva', 'FC Vallepiana', 'Aurora Pianoro', 'Virtus Castelfonte'] },
  { code: 'uefa.cl', name: 'European Champions Cup', country: undefined,
    clubs: ['Dunbrae Thistle', 'Sporting Vale do Sol', 'AS Valmont', 'KV Havenstad', 'IF Nordhavn', 'FK Javorgrad'] },
]

export const competitions = catalog.map(({ code, name, country }, i): Competition => ({
  id: i + 1, code, name, country, type: country ? 'domestic_top' : 'international_club',
  provider: demoSource, eligible: true, data_status: 'fresh',
}))

// Authored score frequencies for three illustrative profiles. These carry no fitted parameters.
const dominant = [
  [1, 1, 0, 0, 0, 0], [8, 5, 1, 0, 0, 0], [17, 9, 3, 1, 0, 0],
  [18, 10, 3, 1, 0, 0], [10, 5, 2, 0, 0, 0], [3, 2, 0, 0, 0, 0],
]
const favored = [
  [5, 3, 2, 1, 0, 0], [10, 9, 3, 1, 0, 0], [13, 11, 5, 0, 0, 0],
  [10, 8, 4, 1, 0, 0], [6, 4, 2, 0, 0, 0], [2, 0, 0, 0, 0, 0],
]
const balanced = [
  [7, 9, 5, 2, 1, 0], [11, 12, 8, 3, 1, 0], [8, 9, 6, 2, 1, 0],
  [4, 4, 2, 1, 0, 0], [2, 1, 1, 0, 0, 0], [0, 0, 0, 0, 0, 0],
]
const transpose = (grid: number[][]) => grid.map((row, i) => row.map((_, j) => grid[j][i]))

function profile(counts: number[][]) {
  const total = counts.flat().reduce((sum, n) => sum + n, 0)
  const scores = counts.flatMap((row, h) => row.map((n, a) => ({ h, a, n })))
  const mass = (include: (h: number, a: number) => boolean) =>
    scores.reduce((sum, { h, a, n }) => sum + (include(h, a) ? n : 0), 0) / total
  const result = { P1: mass((h, a) => h > a), X: mass((h, a) => h === a), P2: mass((h, a) => h < a) }
  const totals = (length: number, goals: (h: number, a: number) => number) =>
    Array.from({ length }, (_, i) => ({
      line: i + .5, over: mass((h, a) => goals(h, a) > i), under: mass((h, a) => goals(h, a) <= i),
    }))
  const popular: PopularMarketsData = {
    result,
    double_chance: { '1X': mass((h, a) => h >= a), '12': mass((h, a) => h !== a), X2: mass((h, a) => h <= a) },
    both_score: { yes: mass((h, a) => h > 0 && a > 0), no: mass((h, a) => h === 0 || a === 0) },
    match_totals: totals(6, (h, a) => h + a),
    home_totals: totals(4, (h) => h),
    away_totals: totals(4, (_, a) => a),
    handicaps: Array.from({ length: 11 }, (_, i) => {
      const line = i / 2 - 2.5
      return { line, home: mass((h, a) => h + line > a), push: mass((h, a) => h + line === a), away: mass((h, a) => h + line < a) }
    }),
  }
  return {
    popular,
    matrix: counts.map(row => row.map(n => n / total)),
    expected: {
      home: scores.reduce((sum, { h, n }) => sum + h * n, 0) / total,
      away: scores.reduce((sum, { a, n }) => sum + a * n, 0) / total,
    },
  }
}

const profiles = [dominant, favored, balanced, transpose(dominant), transpose(favored)].map(profile)
const sample = (id: number) => profiles[id % profiles.length]
const sampleBaseline = ({ P1, X, P2 }: PopularMarketsData['result']) => [P1 * .9 + .04, X * .9 + .03, P2 * .9 + .03]
const market = (key: string, label: string, p: number, p_push = 0) =>
  ({ key, label, p_full_win: p, p_push, reliability: 'unvalidated' })

export function sampleMarkets(id: number) {
  const { result, double_chance, match_totals, home_totals, away_totals, handicaps } = sample(id).popular
  const totals = (rows: PopularMarketsData['match_totals'], key: string, label: string) =>
    rows.flatMap(({ line, over, under }) => [
      market(key + 'over:' + line, label + 'Over ' + line, over),
      market(key + 'under:' + line, label + 'Under ' + line, under),
    ])
  const signed = (line: number) => line > 0 ? '+' + line : String(line)
  return [
    market('P1', 'Home win', result.P1), market('P2', 'Away win', result.P2),
    market('1X', 'Home or draw', double_chance['1X']), market('X2', 'Away or draw', double_chance.X2),
    ...totals(match_totals, 'total_', ''), ...totals(home_totals, 'home_', 'Home '), ...totals(away_totals, 'away_', 'Away '),
    ...handicaps.flatMap(({ line, home, away, push }) => [
      market('home_handicap:' + line, 'Home handicap ' + signed(line), home, push),
      market('away_handicap:' + -line, 'Away handicap ' + signed(-line), away, push),
    ]),
  ]
}

const scores = [[2, 0], [0, 2], [1, 1], [3, 1], [2, 2], [0, 0], [1, 2]]
const forms = [['D', 'W', 'L', 'W', 'W'], ['W', 'L', 'D', 'L', 'D'], ['L', 'W', 'W', 'D', 'W']]
const form = (seed: number) => forms[seed % forms.length]

export function fixtureById(id: number, now: number): Fixture | undefined {
  if (!Number.isSafeInteger(id) || id < 0) return
  const slot = id % slotsPerDay
  const c = competitions[Math.floor(slot / 2)]
  const day = Math.floor(id / slotsPerDay) - dayZero
  if (!c || day > lastDay) return
  const kickoff = day * dayMs + ((slot % 2 ? 18 : 12) * 60 + 20 * Math.floor(slot / 2)) * 60_000
  const kickoff_utc = new Date(kickoff).toISOString()
  const clubs = catalog[c.id - 1].clubs
  const rotation = (day + dayZero + c.id) % (clubs.length - 1)
  const pair = slot % 2 + Math.floor((day + dayZero) / 5) % 2
  const first = clubs[(rotation + pair) % (clubs.length - 1)]
  const second = clubs[pair === 0 ? clubs.length - 1 : (rotation + clubs.length - 1 - pair) % (clubs.length - 1)]
  const [home_team, away_team] = (day + dayZero) % 2 ? [first, second] : [second, first]
  const [home_goals, away_goals] = scores[id % scores.length]
  const final = kickoff <= now
  const last_refreshed = new Date(Math.min(now, kickoff - 2 * 3_600_000)).toISOString()
  const picks = sampleMarkets(id)
  const prices: Record<string, number> = {}
  for (const pick of picks) {
    if (pick.p_full_win < .2) continue
    const price = Number(((1 - pick.p_push) / (1.04 * pick.p_full_win)).toFixed(2))
    if (price > 1) prices[pick.key] = price
  }
  const baseline = sampleBaseline(sample(id).popular.result)
  for (const [i, key] of ['P1', 'X', 'P2'].entries()) prices[key] = Number((1 / (1.04 * baseline[i])).toFixed(2))
  const best = picks.slice(0, 4).sort((a, b) => b.p_full_win - a.p_full_win)[0]
  return {
    id, competition_id: c.id, competition_code: c.code, competition_name: c.name, competition_type: c.type,
    country: c.country, home_team, away_team,
    match_date: kickoff_utc.slice(0, 10), kickoff_utc, schedule_precision: 'exact',
    status: final ? 'final' : 'scheduled', home_goals: final ? home_goals : null, away_goals: final ? away_goals : null,
    provider: demoSource, data_status: 'fresh', data_quality: 'sampled', last_refreshed,
    best_pick: best, form_last5: { home: form(id), away: form(id + 1) },
    odds: final || id % slotsPerDay === 9 ? null : { source: 'demo', provider: 'Sample prices', checked_at: last_refreshed, prices },
    odds_status: final ? 'closed' : id % slotsPerDay === 9 ? 'stale' : 'available',
    explanation: 'Illustrative probabilities for a fictional fixture.',
  }
}

export function fixturesBetween(from: string, to: string, timezone: string, now: number) {
  const bounds = localDayRange(from, to, timezone)
  const start = Date.parse(bounds.from), end = Date.parse(bounds.to)
  if (end - start > 60 * dayMs) throw new Error('Select up to 60 days.')
  const rows: Fixture[] = []
  for (let day = Math.floor(start / dayMs); day <= Math.floor(end / dayMs); day++) {
    for (let slot = 0; slot < competitions.length * 2; slot++) {
      const fixture = fixtureById((day + dayZero) * slotsPerDay + slot, now)
      const kickoff = Date.parse(fixture?.kickoff_utc || '')
      if (fixture && kickoff >= start && kickoff <= end) rows.push(fixture)
    }
  }
  return rows.sort((a, b) => a.kickoff_utc!.localeCompare(b.kickoff_utc!))
}

export function favorite(fixture: Fixture, minWin: number, doubleOnly: boolean): Fixture['favorite'] {
  const { result, double_chance } = sample(fixture.id).popular
  const home = result.P1 >= result.P2
  const win = home ? result.P1 : result.P2
  const double = home ? double_chance['1X'] : double_chance.X2
  const pick = !doubleOnly && win >= minWin ? { key: home ? 'P1' : 'P2', probability: win } as const
    : double >= .9 ? { key: home ? '1X' : 'X2', probability: double } as const : null
  if (pick) return { ...pick, source: 'model', price: fixture.odds?.prices[pick.key] ?? null }
}

function summary(matches: number, wins: number, draws: number, goals_for: number, goals_against: number) {
  return {
    matches, wins, draws, losses: matches - wins - draws, goals_for, goals_against,
    goals_for_per_match: goals_for / matches, goals_against_per_match: goals_against / matches,
    total_goals_per_match: (goals_for + goals_against) / matches,
  }
}

export function analysis(fixture: Fixture): Report {
  const { id, home_team, away_team, competition_name, kickoff_utc } = fixture
  const { popular, matrix, expected } = sample(id)
  const { P1, X, P2 } = popular.result
  const displayed = [P1, X, P2]
  const marketBaseline = sampleBaseline(popular.result)
  const resultsOnly = displayed.map((p, i) => (p - marketBaseline[i] * .25) / .75)
  const side = (seed: number) => ({
    form_last5: form(seed), last10: summary(10, 4 + seed % 3, 2, 12 + seed % 11, 8 + seed % 5),
    venue_last5: form(seed + 1), venue: summary(5, 2 + seed % 2, 1, 6 + seed % 7, 3 + seed % 4),
    standing: fixture.country ? {
      position: 1 + seed % 6, played: 20, points: 39 - (seed % 6) * 3,
      goal_difference: 14 - (seed % 6) * 3, competition: competition_name!, season: 'Sample season',
    } : null,
  })
  const meetings = [[2, 0], [1, 1], [1, 2]].map(([home_goals, away_goals], i) => ({
    home_goals, away_goals, home_team: i === 2 ? away_team! : home_team!, away_team: i === 2 ? home_team! : away_team!,
    competition_name, kickoff_utc: new Date(Date.parse(kickoff_utc!) - (30 + i * 90) * dayMs).toISOString(),
  }))
  return {
    fixture, model_version: demoVersion, prediction_at: fixture.last_refreshed, source_asof: fixture.last_refreshed,
    warning: 'Fictional teams, statistics, and prices. These probabilities are for demonstration.',
    markets: sampleMarkets(id).slice(0, 4).sort((a, b) => b.p_full_win - a.p_full_win),
    score_matrix: matrix, popular_markets: popular, display_mode: 'market_informed',
    modes: {
      results_only: resultsOnly, market: marketBaseline, market_informed: displayed,
    },
    features: {
      expected_goals: expected, missing: ['Live match and provider feeds'],
      model: {
        quality: 'sampled', competition_matches: 120, home_weight: 9.2, away_weight: 8.1,
        line: {
          provider: 'Sample prices', weight: .25, checked_at: fixture.last_refreshed,
          independent: { P1: resultsOnly[0], X: resultsOnly[1], P2: resultsOnly[2] },
        },
      },
    },
    comparison: {
      home: side(id), away: side(id + 1), standings_status: fixture.country ? 'available' : 'unavailable',
      competition_standings: {
        competition: competition_name!, season: 'Sample season', stage: fixture.country ? 'regular_season' : 'league_phase',
        status: 'synthetic', sources: [demoSource],
        rows: catalog[fixture.competition_id - 1].clubs.map((team, i) => ({
          team, team_id: i + 1, position: i + 1, played: 10, wins: 7 - i, draws: 2, losses: 1 + i,
          goals_for: 20 - i * 2, goals_against: 8 + i, points: 23 - i * 3, goal_difference: 12 - i * 3,
          side: team === home_team ? 'home' : team === away_team ? 'away' : null,
        })),
      },
      form_order: 'oldest_first', cutoff_utc: fixture.last_refreshed,
      h2h: { matches: meetings, home_wins: 2, draws: 1, away_wins: 0 },
    },
  }
}
