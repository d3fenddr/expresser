import { useEffect, useState } from 'react'
import { api, items, utc } from './api'
import { Card, Empty } from './shared'
import { Performance } from './Performance'
import './models.css'

type Version = {
  id?: number
  name: string
  version?: string
  artifact_hash?: string
  status: string
  promoted?: boolean
}

type Evaluation = {
  id: number
  created_at?: string
  competition_name?: string
  competition?: string
  model_version?: string
  test_from?: string
  test_to?: string
  sample_size?: number
  sample_count?: number
  test_count?: number
  train_count?: number
  val_count?: number
  brier_score?: number
  baseline_brier?: number
  log_loss?: number
  baseline_log_loss?: number
  ece?: number
  status: string
  decision_reason?: string
  promotion_blocked_reason?: string
  warning?: string
}

type Breakdown = {
  ticket_count?: number
  legs_count?: number
  count?: number
  won?: number
  pushed?: number
  lost?: number
  win_rate?: number
  observed_win_rate?: number
  mean_predicted?: number
  mean_independence_prob?: number
  independence_gap?: number
  calibration_error?: number
  ci_95?: number[]
}

type Simulation = {
  mode?: 'strict' | 'reconstruction'
  simulation_period?: { from?: string; to?: string; step_days?: number }
  summary?: {
    unique_matches?: number
    unique_selections?: number
    unique_tickets?: number
    overlap_count?: number
    push_rate?: number
    total_tickets_simulated: number
    total_legs_simulated: number
    overall_leg_win_rate: number
    overall_leg_no_loss_rate: number
    leg_ci_95?: number[]
  }
  strategy_performance?: Record<string, Breakdown>
  ticket_size_performance?: Record<string, Breakdown>
  probability_buckets?: Record<string, Breakdown>
  market_breakdown?: Record<string, Breakdown>
  league_breakdown?: Record<string, Breakdown>
}

const labels: Record<string, string> = {
  archived: 'Archived',
  candidate: 'Candidate',
  promoted: 'Passed',
  rejected: 'Rejected',
  exploratory: 'Insufficient data',
  conservative: 'Conservative',
  balanced: 'Balanced',
  extended: 'Extended',
  '1X2': 'Match result (1X2)',
  double_chance: 'Double chance',
  goal_totals: 'Match totals',
  team_totals: 'Team totals',
  asian_handicap: 'Asian handicaps',
  'de.1': 'Germany',
  'en.1': 'England',
  'es.1': 'Spain',
  'it.1': 'Italy',
  'fr.1': 'France',
}

const number = (value?: number, precision = 0) =>
  typeof value === 'number' && Number.isFinite(value)
    ? value.toLocaleString('en-GB', { minimumFractionDigits: precision, maximumFractionDigits: precision })
    : '—'

function rate(value?: number, unit = '%') {
  return typeof value === 'number' && Number.isFinite(value) ? `${number(value * 100, 2)} ${unit}` : '—'
}

function interval(bounds?: number[]) {
  return bounds?.length === 2 ? `${rate(bounds[0])} – ${rate(bounds[1])}` : '—'
}

function period(from: string | undefined, to: string | undefined, timezone: string) {
  if (!from || !to) return 'Dates unavailable'
  const format = new Intl.DateTimeFormat('en-GB', { timeZone: timezone })
  const day = (s: string) => {
    if (/^\d{4}-\d\d-\d\d$/.test(s)) return s.split('-').reverse().join('.')
    return Number.isFinite(Date.parse(s)) ? format.format(new Date(s)) : '—'
  }
  return `${day(from)} – ${day(to)}`
}

function TestResults({ reports, timezone }: { reports: Evaluation[]; timezone: string }) {
  const [id, setId] = useState<number>()
  const report = reports.find((row) => row.id === id) ?? reports[0]
  if (!report) return <Empty text="No reports yet. Run a Bundesliga evaluation." />
  const size = report.sample_size ?? report.test_count ?? report.sample_count
  // The API uses sentinel numeric values when a three-way split was impossible.
  const noTest = report.model_version === 'poisson-uncalibrated-insufficient-history' || size === 0
  const message = report.warning || report.decision_reason
  return (
    <>
      <div className="evaluation-heading">
        <label>
          Report
          <select value={report.id} onChange={(event) => setId(Number(event.target.value))}>
            {reports.map((row) => (
              <option key={row.id} value={row.id}>
                {row.competition_name || row.competition || 'Unknown competition'}, {utc(row.created_at, timezone)} #
                {row.id}
              </option>
            ))}
          </select>
        </label>
        <strong className={report.status === 'promoted' ? 'model-pass' : ''}>
          {labels[report.status] || report.status}
        </strong>
      </div>
      <p className="hint">
        {period(report.test_from, report.test_to, timezone)}. Sample size {number(size)}.
      </p>
      {noTest ? (
        <Empty text="Too few matches for separate evaluation." />
      ) : (
        <table className="evaluation-table" aria-label="Model errors compared with historical frequencies">
          <thead>
            <tr>
              <th scope="col">Metric</th>
              <th scope="col">Model</th>
              <th scope="col">Baseline</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <th scope="row">
                Brier Score<small>Squared probability error</small>
              </th>
              <td>{number(report.brier_score, 4)}</td>
              <td>{number(report.baseline_brier, 4)}</td>
            </tr>
            <tr>
              <th scope="row">
                Log Loss<small>Penalizes confident errors more heavily</small>
              </th>
              <td>{number(report.log_loss, 4)}</td>
              <td>{number(report.baseline_log_loss, 4)}</td>
            </tr>
            <tr>
              <th scope="row">
                ECE<small>Expected calibration error</small>
              </th>
              <td>{rate(report.ece)}</td>
              <td>{'—'}</td>
            </tr>
          </tbody>
        </table>
      )}
      <p className="hint">
        Lower values indicate smaller errors. The baseline uses historical outcome frequencies. A dash
        indicates missing data.
      </p>
      <details>
        <summary>Sample and decision</summary>
        <p>
          Training matches ({number(report.train_count)}), calibration ({number(report.val_count)}) and test (
          {noTest ? '—' : number(size)}).
        </p>
        {report.model_version && <p>Version {report.model_version}</p>}
        {message && <p>{message}</p>}
        {report.promotion_blocked_reason && <p>{report.promotion_blocked_reason}</p>}
      </details>
    </>
  )
}

const views = {
  ticket_size_performance: 'Ticket size',
  strategy_performance: 'Strategy',
  probability_buckets: 'Probability',
  market_breakdown: 'Market',
  league_breakdown: 'Country',
}

type View = keyof typeof views

function SimulationResults({ report, timezone }: { report: Simulation; timezone: string }) {
  const [view, setView] = useState<View>('ticket_size_performance')
  const summary = report.summary
  if (!summary) return <Empty text="No simulation saved. Run a historical reconstruction." />
  const dates = report.simulation_period
  const rows = Object.entries(report[view] ?? {}).filter(([, data]) => data.count !== 0)
  const strategy = view === 'strategy_performance'
  const ticket = strategy || view === 'ticket_size_performance'
  const bucket = view === 'probability_buckets'
  return (
    <>
      <p className="hint">
        {period(dates?.from, dates?.to, timezone)}. Step {number(dates?.step_days)} days
      </p>
      {report.mode ? (
        <p className="hint">
          {report.mode === 'strict' ? 'Strict reconstruction' : 'Estimated publication times'} · {number(summary.unique_matches)} unique matches · {number(summary.unique_selections)} unique selections · {number(summary.unique_tickets)} distinct accumulators · {number(summary.overlap_count)} repeated selections · {rate(summary.push_rate)} pushes
        </p>
      ) : <p className="notice warn">Legacy simulation. Repeated selections can distort win rates and confidence intervals. Rerun to remove duplicates.</p>}
      <dl className="simulation-totals">
        <div>
          <dt>Accumulators</dt>
          <dd>{number(summary.total_tickets_simulated)}</dd>
        </div>
        <div>
          <dt>Legs simulated</dt>
          <dd>{number(summary.total_legs_simulated)}</dd>
        </div>
        <div>
          <dt>Selection wins</dt>
          <dd>{rate(summary.overall_leg_win_rate)}</dd>
        </div>
        <div>
          <dt>No loss incl. pushes</dt>
          <dd>{rate(summary.overall_leg_no_loss_rate)}</dd>
        </div>
      </dl>
      <p className="hint">
        95% win rate interval {interval(summary.leg_ci_95)}. One match can appear in
        several accumulators.
      </p>
      <div className="model-views" role="group" aria-label="Simulation breakdown">
        {(Object.keys(views) as View[]).map((key) => (
          <button type="button" key={key} aria-pressed={view === key} onClick={() => setView(key)}>
            {views[key]}
          </button>
        ))}
      </div>
      {rows.length ? (
        <div className="table-wrap" role="region" tabIndex={0} aria-label={views[view]}>
          <table className="simulation-table" aria-label={views[view]}>
            <thead>
              <tr>
                <th scope="col">{views[view]}</th>
                <th scope="col">{ticket ? 'Tickets' : 'Selections'}</th>
                <th scope="col">Observed</th>
                {(ticket || bucket) && (
                  <>
                    <th scope="col">Predicted</th>
                    <th scope="col">{bucket ? 'Error' : 'Gap'}</th>
                  </>
                )}
                {view !== 'ticket_size_performance' && <th scope="col">Wins</th>}
                {(strategy || view === 'market_breakdown') && <th scope="col">Pushes</th>}
                {strategy && <th scope="col">Losses</th>}
                <th scope="col">95% interval</th>
              </tr>
            </thead>
            <tbody>
              {rows.map(([key, data]) => {
                const actual = data.win_rate ?? data.observed_win_rate
                const prediction = data.mean_independence_prob ?? data.mean_predicted
                return (
                  <tr key={key}>
                    <th scope="row">{labels[key] || key.replace(/_legs$/, '')}</th>
                    <td>{number(data.ticket_count ?? data.legs_count ?? data.count)}</td>
                    <td>
                      <strong>{rate(actual)}</strong>
                      {actual != null && prediction != null && (
                        <span className="model-scale" aria-hidden="true">
                          <span style={{ width: rateWidth(actual) }} />
                          <i style={{ left: rateWidth(prediction) }} />
                        </span>
                      )}
                    </td>
                    {(ticket || bucket) && (
                      <>
                        <td>{rate(prediction)}</td>
                        <td>{rate(data.independence_gap ?? data.calibration_error, 'pp')}</td>
                      </>
                    )}
                    {view !== 'ticket_size_performance' && <td>{number(data.won)}</td>}
                    {(strategy || view === 'market_breakdown') && <td>{number(data.pushed)}</td>}
                    {strategy && <td>{number(data.lost)}</td>}
                    <td>{interval(data.ci_95)}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      ) : (
        <Empty text="No observations in this category." />
      )}
      {rows.length > 0 && (ticket || bucket) && (
        <p className="hint">
          Bars show win rates. Markers show average predicted probabilities.
          {ticket
            ? ' The estimate assumes independent outcomes. The gap is the observed rate minus the estimate.'
            : ' Error is the absolute difference within a probability range. Empty bins are hidden.'}
        </p>
      )}
    </>
  )
}

const rateWidth = (value: number) => `${Math.max(0, Math.min(1, value)) * 100}%`

type Props = {
  hasCalibratedModel: boolean
  onModelChange: () => void
  showError: (cause: unknown) => void
  setMessage: (msg: string) => void
  timezone: string
}

const actions = {
  evaluate: '/models/evaluate?competition_code=de.1',
  simulate: '/backtests/accumulators?step_days=7',
  rollback: '/models/rollback',
}

export function Models({ hasCalibratedModel, onModelChange, showError, setMessage, timezone }: Props) {
  const [versions, setVersions] = useState<Version[]>()
  const [reports, setReports] = useState<Evaluation[]>()
  const [simulation, setSimulation] = useState<Simulation>()
  const [busy, setBusy] = useState<keyof typeof actions>()
  const [refresh, setRefresh] = useState(0)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    const handleError = () => {
      if (!signal.aborted) setFailed(true)
    }
    setFailed(false)
    api('/models', { signal })
      .then((data) => setVersions(items<Version>(data)))
      .catch(handleError)
    api('/backtests', { signal })
      .then((data) => setReports(items<Evaluation>(data)))
      .catch(handleError)
    api<Simulation>('/backtests/accumulators/latest', { signal }).then(setSimulation).catch(handleError)
    return () => controller.abort()
  }, [refresh])

  async function run(action: keyof typeof actions) {
    if (
      action === 'rollback' &&
      !window.confirm('Deactivate all models and revert to exploratory predictions?')
    )
      return
    setBusy(action)
    setMessage('')
    try {
      if (action === 'simulate') {
        const result = await api<Simulation>(actions.simulate, { method: 'POST' })
        setSimulation(result)
        setMessage(
          `Simulation complete. Tickets ${number(result.summary?.total_tickets_simulated)}. Selection win rate ${rate(result.summary?.overall_leg_win_rate)}.`,
        )
      } else {
        if (action === 'evaluate') {
          const result = await api<Evaluation>(actions.evaluate, { method: 'POST' })
          setMessage(result.promotion_blocked_reason || result.warning || result.decision_reason || 'Evaluation complete.')
        } else {
          await api(actions.rollback, { method: 'POST' })
          setMessage('Active models deactivated. Predictions are now exploratory.')
        }
        setRefresh((value) => value + 1)
        onModelChange()
      }
    } catch (cause) {
      if (action === 'simulate') {
        const previous = simulation?.summary ? ' Showing the most recent saved report.' : ''
        const reason = cause instanceof Error ? cause.message : ''
        showError(new Error('Simulation failed. ' + reason + previous))
      } else {
        showError(cause)
      }
    } finally {
      setBusy(undefined)
    }
  }

  const loading = (
    <p className="hint" role="status">
      {failed ? 'No data.' : 'Loading report…'}
    </p>
  )
  const calibrated = versions?.some((row) => row.promoted) ?? hasCalibratedModel
  return (
    <>
      <h2>Model performance</h2>
      <Performance />
      <div className="model-workspace">
        {failed && (
          <div role="alert" className="notice error">
            Some reports could not be updated. Showing available data.
            <button type="button" onClick={() => setRefresh((value) => value + 1)}>
              Retry
            </button>
          </div>
        )}
        <div className="model-overview">
          <Card title="Chronological evaluation">
            {reports ? <TestResults key={reports[0]?.id} reports={reports} timezone={timezone} /> : loading}
          </Card>
          <Card title="League calibration">
            {versions && <strong>{calibrated ? 'Active model' : 'No active calibration'}</strong>}
            <p>
              The Bundesliga evaluation uses chronological splits. About 55% of matches go to training, 25% to
              calibration and 20% to testing.
            </p>
            <p className="hint">Only results-based forecasts are evaluated. Market-informed estimates require separate validation.</p>
            <div className="actions">
              <button type="button" className="primary" disabled={!!busy} onClick={() => void run('evaluate')}>
                {busy === 'evaluate' ? 'Evaluating…' : 'Calibrate and evaluate'}
              </button>
              {calibrated && (
                <button type="button" disabled={!!busy} onClick={() => void run('rollback')}>
                  {busy === 'rollback' ? 'Deactivating…' : 'Deactivate all models'}
                </button>
              )}
            </div>
            <details>
              <summary>Version history {versions && `(${versions.length})`}</summary>
              {!versions ? (
                loading
              ) : versions.length ? (
                <ul className="simple-list">
                  {versions.map((row) => (
                    <li key={row.id ?? row.name}>
                      <strong>{row.version || row.name}</strong>
                      <span>{row.promoted ? 'Active' : labels[row.status] || row.status}</span>
                      <small>Version hash {row.artifact_hash || '—'}</small>
                    </li>
                  ))}
                </ul>
              ) : (
                <Empty text="No registered versions." />
              )}
            </details>
          </Card>
        </div>
        <Card title="Historical accumulator simulation">
          <div className="simulation-heading">
            <p>
              This five-league reconstruction assumes when results and fixtures became available. Past outcomes cannot guarantee
              future performance.
            </p>
            <button type="button" disabled={!!busy || (!simulation && !failed)} onClick={() => void run('simulate')}>
              {busy === 'simulate' ? 'Simulating…' : 'Run weekly simulation'}
            </button>
          </div>
          {simulation ? <SimulationResults report={simulation} timezone={timezone} /> : loading}
        </Card>
      </div>
    </>
  )
}
