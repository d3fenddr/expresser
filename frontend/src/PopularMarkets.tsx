import type { SyntheticEvent } from 'react'
import { ChevronDown } from 'lucide-react'
import { percent } from './api'
import { clubName } from './clubNames'
import { Crest } from './MatchCard'
import type { Fixture } from './shared'
import './popularMarkets.css'

type Total = { line: number; over: number; under: number }
type Handicap = { line: number; home: number; push: number; away: number }
export type PopularMarketsData = {
  result: Record<'P1' | 'X' | 'P2', number>
  double_chance: Record<'1X' | '12' | 'X2', number>
  both_score: { yes: number; no: number }
  match_totals: Total[]
  home_totals: Total[]
  away_totals: Total[]
  handicaps: Handicap[]
}

function Outcomes({ title, items }: { title: string; items: [string, number][] }) {
  return (
    <div className="outcome-group">
      <span>{title}</span>
      <dl>
        {items.map(([name, probability]) => (
          <div key={name}>
            <dt>{name}</dt>
            <dd>
              {percent(probability)}
              <span className="probability-track" aria-hidden="true">
                <i style={{ width: probability * 100 + '%' }} />
              </span>
            </dd>
          </div>
        ))}
      </dl>
    </div>
  )
}

function Totals({ rows, team }: { rows: Total[]; team?: string }) {
  return (
    <table>
      {team && (
        <caption>
          <Crest name={team} size={20} /> {clubName(team)}
        </caption>
      )}
      <thead>
        <tr><th>Goals</th><th>Over</th><th>Under</th></tr>
      </thead>
      <tbody>
        {rows.map(({ line, over, under }) => (
          <tr key={line}>
            <th scope="row">{line}</th><td>{percent(over)}</td><td>{percent(under)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

function signed(line: number) {
  return line > 0 ? '+' + line : String(line)
}

function Handicaps({ rows, fixture }: { rows: Handicap[]; fixture: Fixture }) {
  return (
    <table className="handicap-lines">
      <thead>
        <tr>
          <th>Home · {clubName(fixture.home_team)}</th>
          <th>Push</th>
          <th>Away · {clubName(fixture.away_team)}</th>
        </tr>
      </thead>
      <tbody>
        {rows.map(({ line, home, away, push }) => (
          <tr key={line}>
            <td><span>{signed(line)}</span> <b>{percent(home)}</b></td>
            <td>{Number.isInteger(line) ? percent(push) : '—'}</td>
            <td><span>{signed(-line)}</span> <b>{percent(away)}</b></td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

function revealLines(event: SyntheticEvent<HTMLDetailsElement>) {
  const section = event.currentTarget
  if (section.open) section.scrollIntoView({ block: 'nearest' })
}

type Props = { data: PopularMarketsData; fixture: Fixture; limited: boolean; withLine?: boolean; marketOnly?: boolean }

export function PopularMarkets({ data, fixture, limited, withLine, marketOnly }: Props) {
  const { result, double_chance: chance, both_score: both } = data
  return (
    <section className="popular-markets" aria-label="Market probabilities">
      <h4>Market probabilities</h4>
      <small>{marketOnly ? 'Market-only 1X2 · Limited history' : withLine ? 'Market-informed · Includes 1X2 prices' : 'Results-only estimates'}</small>
      {limited && !marketOnly && <small className="limited-history">Limited team history</small>}
      <div className="popular-body">
        <div className="outcomes">
          <Outcomes title="Match result" items={[['Home', result.P1], ['Draw', result.X], ['Away', result.P2]]} />
          <Outcomes title="Double chance" items={[['1X', chance['1X']], ['12', chance['12']], ['X2', chance.X2]]} />
          <Outcomes title="Both teams to score" items={[['Yes', both.yes], ['No', both.no]]} />
        </div>
        <div className="popular-lines">
          <details onToggle={revealLines}>
            <summary>Match totals <ChevronDown aria-hidden="true" /></summary>
            <Totals rows={data.match_totals} />
          </details>
          <details onToggle={revealLines}>
            <summary>Team totals <ChevronDown aria-hidden="true" /></summary>
            <Totals rows={data.home_totals} team={fixture.home_team} />
            <Totals rows={data.away_totals} team={fixture.away_team} />
          </details>
          <details onToggle={revealLines}>
            <summary>Asian handicaps <ChevronDown aria-hidden="true" /></summary>
            <Handicaps rows={data.handicaps} fixture={fixture} />
          </details>
        </div>
      </div>
    </section>
  )
}
