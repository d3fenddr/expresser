import { useState, useEffect } from 'react'
import { ChevronLeft, PanelRightClose } from 'lucide-react'
import { api, kickoff, matchTime, percent, utc } from './api'
import type { Fixture, Pick } from './shared'
import { Form, Stat, MatchComparison, LeagueRows, RecentMeetings, type Comparison } from './MatchComparison'
import { Crest, Flag, canAdd, statusName, score, decimalOdd, type MatchActions } from './MatchCard'
import { groupedScores } from './distribution'
import { clubName } from './clubNames'
import { PopularMarkets, type PopularMarketsData } from './PopularMarkets'
type ValuePick = Pick & { price: number; break_even: number; expected: number; provider: string }
type Transition = { from: number; to: number; inferred: boolean }
type ForecastInfo = {
  quality: string
  calibration?: string
  home_weight?: number
  away_weight?: number
  competition_matches?: number
  market_distance?: number
  odds_status?: string
  reference_bin?: { n: number; p: number; observed: number; ci?: number[] | null } | null
  home_transition?: Transition | null
  away_transition?: Transition | null
  line?: { checked_at?: string; weight: number; provider: string; independent: { P1: number; X: number; P2: number } }
}
export type Report = {
  score_matrix?: number[][]
  prediction_at?: string
  reconstructed?: boolean
  display_mode?: 'market' | 'market_informed' | 'results_only'
  modes?: { results_only: number[]; market?: number[] | null; market_informed?: number[] | null }
  fixture: Fixture
  markets: Pick[]
  popular_markets?: PopularMarketsData | null
  value_pick?: ValuePick | null
  comparison?: Comparison
  model_version?: string
  warning?: string
  source_asof?: string
  features?: { model?: ForecastInfo; expected_goals?: { home?: number; away?: number }; missing?: string[] }
}
type Base = { timezone: string }
function useReport(id: number | null) {
  const [data, setData] = useState<Report>()
  const [error, setError] = useState('')
  const [version, retry] = useState(0)
  useEffect(() => {
    if (!id) return
    const controller = new AbortController()
    setError('')
    api<Report>('/fixtures/' + id + '/analysis', { signal: controller.signal })
      .then((v) => {
        if (!controller.signal.aborted) setData(v)
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(e.message)
      })
    return () => controller.abort()
  }, [id, version])
  return {
    data: data?.fixture.id === id ? data : undefined,
    placeholder: error ? (
      <div role="alert">
        {error} <button onClick={() => retry((x) => x + 1)}>Retry</button>
      </div>
    ) : (
      <p role="status">Loading analysis…</p>
    ),
  }
}
function Scoreboard({ fixture: f, timezone }: { fixture: Fixture; timezone: string }) {
  const time = kickoff(f.kickoff_utc, f.schedule_precision, timezone)
  const status = score(f) || time
  const team = (name?: string) => (
    <div className="team">
      <Crest name={name} size={52} />
      <strong>{clubName(name)}</strong>
    </div>
  )
  return (
    <div className="scoreboard">
      <div className="competition">
        <Flag code={f.country} competition={f.competition_code} />
        {f.competition_name}
      </div>
      <div className="contest">
        {team(f.home_team)}
        <div className="kick">
          {status ? <strong>{status}</strong> : <small>Time TBC</small>}
          <small>{statusName(f)}</small>
          {f.result_detail?.period && ['extra_time', 'penalties'].includes(f.result_detail.period) &&
            f.home_goals != null && f.away_goals != null && <small>90 min · {f.home_goals} : {f.away_goals}</small>}
          {f.result_detail?.penalties && <small>Shootout · {f.result_detail.penalties.join(' : ')}</small>}
        </div>
        {team(f.away_team)}
      </div>
      <small>
        {!score(f) && time && f.kickoff_utc
          ? new Date(f.kickoff_utc).toLocaleDateString('en-GB', { dateStyle: 'medium', timeZone: timezone })
          : matchTime(f.kickoff_utc, f.match_date, f.schedule_precision, timezone)}
      </small>
    </div>
  )
}
function ForecastNote({ data }: { data: Report }) {
  const model = data.features?.model
  if (!model) return null
  const { line, home_transition, away_transition } = model
  if (!line && !home_transition && !away_transition) return null
  const teams = [data.fixture.home_team, data.fixture.away_team]
  return (
    <div className="hint">
      {[home_transition, away_transition].map((move, i) => move && (
        <div key={i}>
          {clubName(teams[i])} · {move.inferred ? 'likely move' : 'move'} from division {move.from} to {move.to}
        </div>
      ))}
      {line && (
        <>
          <div>Weight of {line.provider} margin-adjusted 1X2 prices {percent(line.weight)}</div>
          <div>Results only · Home {percent(line.independent.P1)} · Draw {percent(line.independent.X)} · Away {percent(line.independent.P2)}</div>
        </>
      )}
    </div>
  )
}
function Scores({ data }: { data: Report }) {
  const scores = groupedScores(data.score_matrix)
  if (!scores.length) return null
  const max = Math.max(...scores.flat())
  const label = (i: number) => i === scores.length - 1 ? i + '+' : i
  return (
    <section className="card heatmap">
      <h3>Score probabilities</h3>
      <p className="hint">Home goals down · Away goals across · Values in %</p>
      <table aria-label="Full-time score probabilities as percentages">
        <thead><tr><th scope="col">H / A</th>{scores.map((_, a) => <th scope="col" key={a}>{label(a)}</th>)}</tr></thead>
        <tbody>{scores.map((row, h) =>
          <tr key={h}>
            <th scope="row">{label(h)}</th>
            {row.map((p, a) =>
              <td key={a} title={label(h) + '–' + label(a) + ' · ' + (p * 100).toFixed(3) + '%'}
                style={{
                  backgroundColor: 'color-mix(in srgb, var(--accent) ' + (8 + 92 * p / max) + '%, var(--surface))',
                  color: p / max > .48 ? 'var(--on-accent)' : 'var(--ink)',
                }}>
                {p > 0 && p < .0005 ? '<0.1' : (p * 100).toFixed(1)}
              </td>)}
          </tr>)}</tbody>
      </table>
      <p className="hint">The last row and column include higher scores. Cell labels are rounded.</p>
    </section>
  )
}

function ForecastModes({ data, timezone }: { data: Report; timezone: string }) {
  const model = data.features?.model
  const modes = data.modes
  if (!model || !modes) return null
  const rows = [
    ['Results only', modes.results_only],
    ['Market baseline', modes.market],
    ['Market-informed', modes.market_informed],
  ] as const
  return (
    <section className="card modes">
      <h3>1X2 comparison</h3>
      <p className="hint">{data.model_version} · {utc(data.prediction_at, timezone)}</p>
      <table>
        <thead><tr><th>Estimate</th><th>Home</th><th>Draw</th><th>Away</th></tr></thead>
        <tbody>{rows.map(([name, probabilities]) =>
          <tr key={name}><th scope="row">{name}</th>
            {probabilities?.length === 3
              ? probabilities.map((p, i) => <td key={i}>{percent(p)}</td>)
              : <td colSpan={3} className="muted">Unavailable</td>}
          </tr>)}</tbody>
      </table>
      <p className="hint">
        {modes.market
          ? <>Margin-adjusted prices · {model.line?.provider || data.fixture.odds?.provider} · {utc(model.line?.checked_at || data.fixture.odds?.checked_at, timezone)}</>
          : model.odds_status === 'disabled' ? 'Market data is disabled on this server.'
          : model.odds_status === 'incomplete' ? 'Incomplete or inconsistent 1X2 prices.'
          : model.odds_status === 'unusable' ? 'The previous quote is stale or unavailable for this kickoff.'
          : 'No recorded 1X2 quote.'}
        {model.line?.weight === 1 && ' Market probabilities supply the entire 1X2 estimate.'}
      </p>
      <div className="reliability-note">
        <strong>{model.quality === 'limited' ? 'Limited history' : model.calibration === 'calibrated' ? 'Calibrated' : 'Exploratory estimate'}</strong>
        <p>{model.competition_matches ?? '—'} competition matches · Effective history after time decay
          {' '}{model.home_weight?.toFixed(1) ?? '—'} home / {model.away_weight?.toFixed(1) ?? '—'} away</p>
        {model.market_distance != null && <p>Largest difference between results and market estimates · {(model.market_distance * 100).toFixed(1)} percentage points</p>}
        {model.reference_bin && <p>For the leading results-only outcome, comparable 1X2 forecasts averaged {percent(model.reference_bin.p)} and occurred {percent(model.reference_bin.observed)} of the time
          {' '}({model.reference_bin.n.toLocaleString('en-GB')} outcomes across 15 leagues, July–December 2026).
          {model.reference_bin.ci
            ? ' The historical rate has a 95% interval of ' + model.reference_bin.ci.map(v => percent(v)).join(' – ') + '.'
            : ' Too few independent weeks or events for a reliable interval.'}</p>}
        {data.warning && <p>{data.warning}</p>}
      </div>
    </section>
  )
}

function MatchProbabilities({ data }: { data: Report }) {
  if (data.popular_markets) {
    return (
      <>
        <PopularMarkets
          withLine={!!data.features?.model?.line}
          marketOnly={data.display_mode === 'market'}
          data={data.popular_markets}
          fixture={data.fixture}
          limited={data.features?.model?.quality === 'limited'}
        />
        <ForecastNote data={data} />
        {data.reconstructed && <p className="hint">Historical reconstruction · Original publication times may be missing.</p>}
      </>
    )
  }
  return (
    <section className="popular-markets" aria-label="Market probabilities">
      <h4>Market probabilities</h4>
      <p className="hint">
        {data.fixture.status === 'postponed' && 'Match postponed. '}
        {data.fixture.kickoff_utc
          ? 'Pre-match probabilities are unavailable.'
          : 'A confirmed kickoff time is required to estimate probabilities.'}
      </p>
    </section>
  )
}

function ValueEstimate({ data, fixture }: { data: Report; fixture: Fixture }) {
  if (!canAdd(fixture)) return null
  const value = data.value_pick
  if (!value && data.features?.model?.line) return null
  return (
    <section className="value-pick">
      <h4>Higher-risk alternative</h4>
      {value ? (
        <>
          <Market pick={value} fixture={fixture} />
          <p className="hint">
            Odds <strong>{decimalOdd(value.price)}</strong> · {value.provider} · Break-even probability{' '}
            {percent(value.break_even)}
          </p>
          <p className="hint">The estimate depends on the current odds and may change.</p>
        </>
      ) : (
        <p className="hint">
          {fixture.odds
            ? 'No quoted market meets the model’s probability and value thresholds.'
            : 'Current odds are required for a comparison with the model.'}
        </p>
      )}
    </section>
  )
}
function Market({ pick, fixture }: { pick: Pick; fixture: Fixture }) {
  const price = fixture.odds?.prices[pick.key || pick.market_key || '']
  return (
    <div className="market">
      <span>
        <strong>{pick.label || pick.key}</strong>
        {!!pick.p_push && <small>Push {percent(pick.p_push)}</small>}
      </span>
      <b>{percent(pick.p_full_win)}</b>
      {price && <strong>{decimalOdd(price)}</strong>}
    </div>
  )
}
export function Preview({
  fixture: f,
  timezone,
  openFixture,
  close,
}: Base & MatchActions & { fixture: Fixture; close: () => void }) {
  const { data, placeholder } = useReport(f.id)
  const a = data?.comparison?.home,
    b = data?.comparison?.away
  const primary = data?.markets?.[0]
  return (
    <section className="panel preview">
      <div className="section-head">
        <h3>Match overview</h3>
        <button className="icon" aria-label="Collapse overview" title="Collapse overview" onClick={close}>
          <PanelRightClose />
        </button>
      </div>
      <Scoreboard fixture={f} timezone={timezone} />
      <div className="preview-inner">
        {data ? (
          <>
            {f.favorite?.source === 'odds' && (
              <p className="hint">
                Limited team history. The favorite is based on margin-adjusted 1X2 odds.
              </p>
            )}
            <MatchProbabilities data={data} />
            <LeagueRows fixture={f} data={data.comparison} />
            <RecentMeetings data={data.comparison} timezone={timezone} />
            <h4>Team form</h4>
            {[a, b].map((side, i) => (
              <div className="form-line" key={i}>
                <span>{clubName(i ? f.away_team : f.home_team)}</span>
                <Form rows={side?.form_last5} />
              </div>
            ))}
            <p className="hint">Oldest to newest</p>
            <Stat
              label="Goals per game"
              home={a?.last10?.matches ? a.last10.goals_for_per_match : null}
              away={b?.last10?.matches ? b.last10.goals_for_per_match : null}
            />
            <small>
              Sample size {a?.last10?.matches ?? 'N/A'} / {b?.last10?.matches ?? 'N/A'}
            </small>
            {primary && canAdd(f) && (
              <div className="prediction">
                <h4>{primary.reliability === 'calibrated' ? 'Model estimate' : 'Exploratory estimate'}</h4>
                <Market pick={primary} fixture={f} />
              </div>
            )}
            <ValueEstimate data={data} fixture={f} />
          </>
        ) : (
          placeholder
        )}
        {f.data_status === 'stale' && (
          <p className="stale">Stale data · Last update {utc(f.last_refreshed, timezone)}</p>
        )}
        <div className="preview-action">
          <button className="primary" onClick={() => openFixture(f.id)}>
            Match analysis
          </button>
        </div>
      </div>
    </section>
  )
}
const tabs = ['Overview', 'Team form', 'Statistics', 'Head-to-head', 'Model', 'Sources']
export function Analysis({
  fixtureId,
  timezone,
  onBack,
  fromTicket,
}: Base & { fromTicket: boolean; fixtureId: number | null; onBack: () => void }) {
  const { data, placeholder } = useReport(fixtureId)
  const [tab, setTab] = useState(tabs[0])
  const goals = data?.features?.expected_goals
  const f = data?.fixture
  const picks = data?.markets || []
  return (
    <div className="analysis">
      <button className="link" onClick={onBack}>
        <ChevronLeft />{fromTicket ? 'Back to accumulator' : 'Back to matches'}
      </button>
      <h2>Match analysis</h2>
      {!fixtureId ? (
        <p>Choose a fixture on the Matches page.</p>
      ) : !data || !f ? (
        placeholder
      ) : (
        <>
          <section className="panel">
            <Scoreboard fixture={f} timezone={timezone} />
            <div className="tabs" role="group" aria-label="Analysis sections">
              {tabs.map((t) => (
                <button key={t} aria-pressed={tab === t} onClick={() => setTab(t)}>
                  {t}
                </button>
              ))}
            </div>
          </section>
          {f.data_status === 'stale' && (
            <p className="notice warn">Stale data · Last update {utc(f.last_refreshed, timezone)}.</p>
          )}
          {tab === 'Sources' ? (
            <section className="card">
              <h3>Match details</h3>
              <p>Provider {f.provider || 'Unknown'}</p>
              <p>Retrieved {utc(data.source_asof || f.last_refreshed, timezone)}</p>
              <p>History cutoff {utc(data.comparison?.cutoff_utc, timezone)}</p>
              <p>Unavailable {data.features?.missing?.join(', ') || 'data completeness report'}</p>
            </section>
          ) : (
            <>
              {tab === 'Overview' && (
                <div className="card">
                  <MatchProbabilities data={data} />
                </div>
              )}
              {(tab === 'Model' || tab === 'Overview') && (
                <div className="chart-grid analysis-charts">
                  <ForecastModes data={data} timezone={timezone} />
                  <Scores data={data} />
                </div>
              )}
              {tab !== 'Model' && <MatchComparison fixture={f} data={data.comparison} {...{ timezone, tab }} />}
              {(tab === 'Overview' || tab === 'Model') && (
                <section className="card">
                  <h3>{picks[0]?.reliability === 'calibrated' ? 'Model estimates' : 'Exploratory estimates'}</h3>
                  {tab === 'Model' && <ForecastNote data={data} />}
                  {goals && (
                    <>
                      <Stat label="Model goal estimates" home={goals.home} away={goals.away} />
                  <p className="hint">{import.meta.env.VITE_DEMO_MODE === 'true'
                    ? 'Illustrative averages from the sample score distribution.'
                    : 'Estimated from the score distribution. Provider xG is unavailable.'}</p>
                    </>
                  )}
                  {picks.length ? (
                    picks
                      .slice(0, tab === 'Overview' ? 3 : undefined)
                      .map((p) => <Market key={p.key || p.market_key} fixture={f} pick={p} />)
                  ) : (
                    <p>Insufficient evidence for a selection.</p>
                  )}
                  <ValueEstimate data={data} fixture={f} />
                </section>
              )}
            </>
          )}
        </>
      )}
    </div>
  )
}
