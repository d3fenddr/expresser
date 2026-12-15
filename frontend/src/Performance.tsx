import { useEffect, useState } from 'react'
import { ArrowUpRight, CalendarDays, Database, Target, ChartSpline } from 'lucide-react'
import { api, percent, utc } from './api'

type Segment = { name: string; n: number; log_loss: number; brier: number; accuracy: number }
type Model = Segment & { ece: number; rps: number; seconds?: number; ci?: [number, number] }
type Bin = { n: number; p: number; observed: number; ci?: [number, number] | null }
export type Benchmark = {
  start: string
  end: string
  selected: string
  n: number
  models: Model[]
  bins: Bin[]
  leagues: Segment[]
  months: Segment[]
  coverage: Segment[]
}
type Overview = {
  competitions: number
  scheduled: number
  finished: number
  predictions: number
  eligible: number
  as_of: string | null
  model_version: string
}

function useReport<T>(path: string | null, version = 0) {
  const [data, setData] = useState<T>()
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    if (!path) return
    const controller = new AbortController()
    setError('')
    api<T>(path, { signal: controller.signal })
      .then(v => { if (!controller.signal.aborted) setData(v) })
      .catch(e => { if (!controller.signal.aborted) setError(e.message) })
    return () => controller.abort()
  }, [path, version, retry])
  return { data, error, retry: () => setRetry(r => r + 1) }
}

const number = (value?: number, places = 0) =>
  value != null && Number.isFinite(value)
    ? value.toLocaleString('en-GB', { minimumFractionDigits: places, maximumFractionDigits: places })
    : '—'

const chartName = (report: Benchmark) =>
  report.start.slice(0, 10) + ' – ' + report.end.slice(0, 10) + ' UTC · ' + number(report.n) + ' matches'

export function Dashboard({ timezone, version }: { timezone: string; version: number }) {
  const { data, error, retry } = useReport<Overview>('/overview', version)
  const { data: benchmark } = useReport<Benchmark>('/benchmark')
  const current = benchmark?.models?.find(m => m.name === benchmark.selected)
  if (error) return <p className="notice warn">{error} <button onClick={retry}>Retry</button></p>
  const coverage = data?.eligible ? data.predictions / data.eligible : null
  return (
    <section className="summary-band" aria-label="Data overview">
      <div>
        <span><Database /> Results</span>
        <strong>{number(data?.finished)}</strong>
        <small>{number(data?.competitions)} {import.meta.env.VITE_DEMO_MODE === 'true' ? 'sample competitions' : 'connected competitions'}</small>
      </div>
      <div>
        <span><CalendarDays /> Scheduled</span>
        <strong>{number(data?.scheduled)}</strong>
        <small>{data?.as_of ? (import.meta.env.VITE_DEMO_MODE === 'true' ? 'As of ' : 'Updated ') +
          utc(data.as_of, timezone) : 'Last update unavailable'}</small>
      </div>
      <div title="Share of scheduled matches with exact kickoff and sufficient history in the next seven days">
        <span><Target /> Forecast coverage</span>
        <strong>{coverage == null ? '—' : percent(coverage)}</strong>
        <small>{number(data?.predictions)} of {number(data?.eligible)} · Next 7 days</small>
        {coverage != null && <meter aria-label="7-day prediction coverage" value={coverage} max={1} />}
      </div>
      <a href="#models">
        <span><ChartSpline /> {import.meta.env.VITE_DEMO_MODE === 'true' ? 'Example log loss' : 'Historical log loss'} <ArrowUpRight /></span>
        <strong>{number(current?.log_loss, 4)}</strong>
        <small title={benchmark && current ? chartName(benchmark) : undefined}>
          {current ? current.name + ' · ' + number(current.n) + ' matches' : data?.model_version || 'No benchmark'}
        </small>
      </a>
    </section>
  )
}

function Reliability({ bins }: { bins: Bin[] }) {
  const rows = bins.filter(b => b.n > 0)
  const top = Math.max(...rows.map(b => b.n), 1)
  if (!rows.length) return <p>No reliability data.</p>
  return (
    <section className="card reliability">
      <h3>Calibration</h3>
      <p className="hint">Observed outcome rate vs predicted probability</p>
      <svg viewBox="0 0 370 186" role="img" aria-label="Observed rates by probability bin, with perfect calibration shown as a dashed diagonal">
        {[0, .25, .5, .75, 1].map(v =>
          <g key={v}>
            <path d={'M38 ' + (158 - 144 * v) + 'h310 M' + (38 + 310 * v) + ' 14v144'} stroke="var(--line)" />
            <text x="29" y={162 - 144 * v} textAnchor="end">{100 * v}%</text>
            <text x={38 + 310 * v} y="178" textAnchor="middle">{100 * v}%</text>
          </g>
        )}
        <path d="M38 158L348 14" stroke="var(--muted)" strokeDasharray="4 4" />
        <polyline points={rows.map(b => [38 + b.p * 310, 158 - b.observed * 144].join(',')).join(' ')}
          fill="none" stroke="var(--accent)" strokeWidth="2" />
        {rows.map((b, i) => b.ci && <line key={'ci-' + i} x1={38 + b.p * 310} x2={38 + b.p * 310}
          y1={158 - b.ci[0] * 144} y2={158 - b.ci[1] * 144} stroke="var(--accent)" opacity=".65" strokeWidth="2" />)}
        {rows.map((b, i) => <circle key={i} cx={38 + b.p * 310} cy={158 - b.observed * 144}
          r="4" stroke="var(--surface)" strokeWidth="1.5" fill="var(--accent)">
          <title>{percent(b.p)} predicted · {percent(b.observed)} observed · {number(b.n)} outcomes</title>
        </circle>)}
      </svg>
      <p className="hint">{import.meta.env.VITE_DEMO_MODE === 'true'
        ? 'The diagonal marks perfect calibration. The points illustrate how to read the chart.'
        : 'The diagonal marks perfect calibration. Bars show 95% intervals from resampled weeks. Each match contributes three outcomes.'}</p>
      <details>
        <summary>Probability distribution and bin counts</summary>
        <table>
          <thead><tr><th>Predicted</th><th>Observed</th><th>95% interval</th><th>Outcomes</th></tr></thead>
          <tbody>{rows.map((b, i) =>
            <tr key={i}><td>{percent(b.p)}</td><td>{percent(b.observed)}</td>
              <td>{b.ci ? b.ci.map(v => percent(v)).join(' – ') : '—'}</td>
              <td>{number(b.n)}<span className="bin-bar" style={{ width: 100 * b.n / top + '%' }} /></td></tr>)}</tbody>
        </table>
      </details>
    </section>
  )
}

const groups = { leagues: 'Competition', months: 'Month', coverage: 'Coverage' } as const
type Group = keyof typeof groups

function Segments({ report }: { report: Benchmark }) {
  const [group, setGroup] = useState<Group>('months')
  const rows = report[group] || []
  return (
    <section className="card segments">
      <h3>Results by group</h3>
      <div className="model-views" role="group" aria-label="Break down results by">
        {(Object.keys(groups) as Group[]).map(g =>
          <button key={g} aria-pressed={g === group} onClick={() => setGroup(g)}>{groups[g]}</button>)}
      </div>
      <div className="table-wrap" role="region" aria-label={groups[group] + ' results'} tabIndex={0}>
        <table>
          <thead><tr><th>{groups[group]}</th><th>Matches</th><th>Log loss</th><th>Brier</th><th>Accuracy</th></tr></thead>
          <tbody>{rows.map(row =>
            <tr key={row.name}>
              <th scope="row">{row.name}</th><td>{number(row.n)}</td>
              <td>{number(row.log_loss, 4)}</td><td>{number(row.brier, 4)}</td>
              <td>{percent(row.accuracy)}</td>
            </tr>)}</tbody>
        </table>
      </div>
      <p className="hint">Accuracy counts the most probable 1X2 outcome. Smaller samples give less stable estimates.</p>
    </section>
  )
}

export function Performance() {
  const { data, error, retry } = useReport<Benchmark>('/benchmark')
  const { data: live } = useReport<{captured: number; settled: number; paired: number}>(
    import.meta.env.VITE_DEMO_MODE === 'true' ? null : '/observations',
  )
  if (error) return <p role="alert">{error} <button onClick={retry}>Retry</button></p>
  if (!data) return <p role="status">Loading benchmark…</p>
  if (!data.n || !data.models?.length) return <p>Historical benchmark unavailable.</p>
  return (
    <div className="performance">
      <div className="study-note">
        <strong>{data.selected}</strong>
        <span>{chartName(data)}</span>
        <span>{import.meta.env.VITE_DEMO_MODE === 'true' ? 'Synthetic example · Illustrative metrics' : 'Retrospective reconstruction · Results only'}</span>
      </div>
      {live && <p className="hint">Pre-kickoff records in this database · {number(live.captured)} captured · {number(live.settled)} settled · {number(live.paired)} with matched prices. These records are separate from the historical benchmark.</p>}
      <div className="chart-grid">
        <Reliability bins={data.bins} />
        <Segments report={data} />
      </div>
      <section className="card">
        <h3>Model comparison</h3>
        <p className="hint">{import.meta.env.VITE_DEMO_MODE === 'true'
          ? 'These example values illustrate the comparison table.'
          : 'Lower losses and calibration errors are better. Intervals use weekly blocks to account for related results.'}</p>
        <div className="table-wrap" tabIndex={0} role="region" aria-label="Model comparison">
          <table>
            <thead><tr><th>Model</th><th>Matches</th><th>Log loss</th><th>95% interval</th><th>Brier</th>
              <th title="Ranked probability score">RPS</th><th title="Expected calibration error">ECE</th>
              <th>Accuracy</th><th>Seconds</th></tr></thead>
            <tbody>{data.models.map(model =>
              <tr key={model.name} className={model.name === data.selected ? 'selected' : undefined}>
                <th scope="row">{model.name}</th>
                <td>{number(model.n)}</td><td>{number(model.log_loss, 4)}</td>
                <td>{model.ci?.length === 2 ? model.ci.map(v => number(v, 4)).join(' – ') : '—'}</td>
                <td>{number(model.brier, 4)}</td><td>{number(model.rps, 4)}</td>
                <td>{percent(model.ece)}</td><td>{percent(model.accuracy)}</td><td>{number(model.seconds, 2)}</td>
              </tr>)}</tbody>
          </table>
        </div>
        <p className="hint">RPS measures error across ordered outcomes. ECE measures average calibration error.
          {import.meta.env.VITE_DEMO_MODE !== 'true' && ' Historical publication times are incomplete, so this replay cannot establish prospective performance.'}</p>
      </section>
    </div>
  )
}
