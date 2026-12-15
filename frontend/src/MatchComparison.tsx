import { dateInZone } from './api'
import { Crest } from './MatchCard'
import { clubName } from './clubNames'
import type { Fixture } from './shared'
type Summary = {
  matches: number
  wins: number
  draws: number
  losses: number
  goals_for: number
  goals_against: number
  goals_for_per_match: number
  goals_against_per_match: number
  total_goals_per_match: number
}
type Side = {
  form_last5: string[]
  last10: Summary
  venue_last5: string[]
  venue: Summary
  standing: { position: number | null; points: number; played: number; goal_difference: number; competition: string; season: string } | null
}
type Meeting = {
  kickoff_utc: string | null
  match_date?: string
  home_team: string
  away_team: string
  home_goals: number
  away_goals: number
  competition_name?: string
}
export type Comparison = {
  home: Side
  away: Side
  h2h: { matches: Meeting[]; home_wins: number; draws: number; away_wins: number }
  standings_status: string
  form_order: string
  cutoff_utc?: string
}

// Historical comparison rows do not carry schedule_precision.
function meetingDay(meeting: Meeting, timezone: string) {
  const day =
    meeting.kickoff_utc && !meeting.kickoff_utc.includes('T00:00:00')
      ? dateInZone(timezone, new Date(meeting.kickoff_utc))
      : meeting.match_date
  return day ? new Date(day + 'T12:00').toLocaleDateString('en-GB', { dateStyle: 'medium' }) : 'Date TBC'
}
const results: Record<string, string> = { W: 'Win', L: 'Loss', D: 'Draw' }
export function Form({ rows }: { rows?: string[] }) {
  if (!rows?.length) return <small>No data</small>
  return (
    <span
      className="form-row"
      role="img"
      aria-label={'Oldest to newest ' + rows.map((x) => results[x] || 'Unknown').join(', ')}
    >
      {rows.slice(-5).map((r, i) => (
        <span key={i} className={'result ' + r} title={results[r]}>
          {r === 'W' ? 'W' : r === 'D' ? 'D' : r === 'L' ? 'L' : '?'}
        </span>
      ))}
    </span>
  )
}
export function Stat({ label, home: a, away: b }: { label: string; home?: number | null; away?: number | null }) {
  const fmt = (x?: number | null) => (x == null ? 'N/A' : x.toLocaleString('en-GB', { maximumFractionDigits: 2 }))
  return (
    <div className="stat">
      <div>
        <strong>{fmt(a)}</strong>
        <span>{label}</span>
        <strong>{fmt(b)}</strong>
      </div>
      {a != null && b != null && a + b > 0 && (
        <div className="bars" aria-hidden="true">
          <i style={{ flex: a }} />
          <i style={{ flex: b }} />
        </div>
      )}
    </div>
  )
}
type Props = { fixture: Fixture; data?: Comparison; timezone: string; tab: string }
export function MatchComparison({ fixture: f, data, timezone, tab }: Props) {
  if (!data?.home || !data.away) return <p>Team statistics unavailable.</p>
  const { home, away, h2h } = data
  function stats(key: 'last10' | 'venue', fields: [keyof Summary, string][]) {
    const a = home[key],
      b = away[key]
    return (
      <section>
        <h3>{key === 'last10' ? 'Last 10 matches' : 'Home and away'}</h3>
        <p className="hint">
          Sample size {a?.matches ?? 'N/A'} / {b?.matches ?? 'N/A'}
        </p>
        {fields.map(([k, label]) => (
          <Stat key={k} label={label} home={a?.matches ? a[k] : null} away={b?.matches ? b[k] : null} />
        ))}
      </section>
    )
  }
  const totals: [keyof Summary, string][] = [
    ['wins', 'Wins'],
    ['draws', 'Draws'],
    ['losses', 'Losses'],
    ['goals_for', 'Scored'],
    ['goals_against', 'Conceded'],
  ]
  const avg: [keyof Summary, string][] = [
    ['goals_for_per_match', 'Goals scored per game'],
    ['goals_against_per_match', 'Goals conceded per game'],
    ['total_goals_per_match', 'Total goals per game'],
  ]
  return (
    <div className="comparison">
      {['Overview', 'Team form'].includes(tab) && (
        <section>
          <h3>Team comparison</h3>
          <LeagueRows fixture={f} data={data} />
          <div className="versus">
            {[home, away].map((side, i) => (
              <div key={i}>
                <strong>{clubName(i ? f.away_team : f.home_team)}</strong>
                <span>Recent matches</span>
                <Form rows={side.form_last5} />
                {tab === 'Team form' && (
                  <>
                    <span>{i ? 'Away' : 'Home'}</span>
                    <Form rows={side.venue_last5} />
                  </>
                )}
              </div>
            ))}
          </div>
          <p className="hint">Oldest to newest · W win, D draw, L loss</p>
        </section>
      )}
      {tab === 'Overview' && stats('last10', avg)}
      {tab === 'Statistics' && stats('last10', [...avg, ...totals])}
      {['Statistics', 'Team form'].includes(tab) && stats('venue', totals)}
      {['Overview', 'Head-to-head'].includes(tab) && (
        <section className="meetings">
          <h3>Previous meetings</h3>
          {h2h?.matches?.length ? (
            <>
              <p>
                Home wins {h2h.home_wins ?? 'N/A'}· Draws {h2h.draws ?? 'N/A'}· Away wins{' '}
                {h2h.away_wins ?? 'N/A'}.
              </p>
              {h2h.matches.map((m, i) => (
                <div className="meeting" key={i}>
                  <small>{meetingDay(m, timezone)}</small>
                  <span>
                    <Crest name={m.home_team} size={18} /> {clubName(m.home_team)}
                  </span>
                  <strong>
                    {m.home_goals ?? '?'} : {m.away_goals ?? '?'}
                  </strong>
                  <span>
                    <Crest name={m.away_team} size={18} /> {clubName(m.away_team)}
                  </span>
                </div>
              ))}
            </>
          ) : (
            <p>No confirmed meetings.</p>
          )}
        </section>
      )}
    </div>
  )
}

export function LeagueRows({ fixture, data }: { fixture: Fixture; data?: Comparison }) {
  const teams = [fixture.home_team, fixture.away_team]
  const rows = [data?.home.standing, data?.away.standing]
  const domestic = fixture.competition_type === 'international_club'
  return (
    <div className="league-rows">
      <table aria-label="League standings">
        <thead>
          <tr>
            <th>Pos</th><th>Team</th><th title="Played">P</th>
            <th title="Goal difference">GD</th><th>Pts</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>
              <td>{row?.position ?? '—'}</td>
              <th scope="row">{clubName(teams[i])}{domestic && row && <small>{row.competition}</small>}</th>
              <td>{row?.played ?? '—'}</td>
              <td>{row ? (row.goal_difference > 0 ? '+' : '') + row.goal_difference : '—'}</td>
              <td><strong>{row?.points ?? '—'}</strong></td>
            </tr>
          ))}
        </tbody>
      </table>
      <small>{rows.some(Boolean) ? 'Season results · GD is goal difference' : 'Standings unavailable'}</small>
    </div>
  )
}

export function RecentMeetings({ data, timezone }: { data?: Comparison; timezone: string }) {
  const h = data?.h2h
  if (!h?.matches.length) return <p className="compact-h2h hint">No previous meetings</p>
  return (
    <details className="compact-h2h">
      <summary>
        <strong>Head-to-head</strong>
        <span aria-label="Home wins, draws, away wins">
          {h.home_wins} · {h.draws} · {h.away_wins}
        </span>
      </summary>
      {h.matches.map((m, i) => (
        <div key={i}>
          <small>{meetingDay(m, timezone)} · {m.competition_name}</small>
          <span>{clubName(m.home_team)}</span><b>{m.home_goals} : {m.away_goals}</b><span>{clubName(m.away_team)}</span>
        </div>
      ))}
    </details>
  )
}
