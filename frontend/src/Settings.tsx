import { useEffect, useRef, useState } from 'react'
import { Sun, Moon, Monitor, Check } from 'lucide-react'
import { api, browserTimezone, dateInZone, items, utc, type RecordValue } from './api'
import type { Competition, Provider, Page, Preferences } from './shared'

const themes = [
  ['light', 'Light', Sun],
  ['dark', 'Dark', Moon],
  ['system', 'System', Monitor],
] as const
export type Theme = (typeof themes)[number][0]
type Appearance = { theme: Theme; setTheme: (t: Theme) => void }
export function ThemeControl({ theme, setTheme }: Appearance) {
  const el = useRef<HTMLDetailsElement>(null)
  const [, label, Icon] = themes.find((t) => t[0] === theme)!
  useEffect(() => {
    function close(e: Event) {
      if (!el.current?.contains(e.target as Node)) el.current?.removeAttribute('open')
    }
    document.addEventListener('pointerdown', close)
    document.addEventListener('focusin', close)
    return () => {
      document.removeEventListener('pointerdown', close)
      document.removeEventListener('focusin', close)
    }
  }, [])
  function hide() {
    el.current?.removeAttribute('open')
    el.current?.querySelector('summary')?.focus()
  }
  return (
    <details
      className="theme-control"
      ref={el}
      onKeyDown={(e) => {
        if (e.key === 'Escape') hide()
      }}
    >
      <summary title={'Theme ' + label} aria-label={'Theme ' + label}>
        <Icon />
      </summary>
      <div>
        {themes.map(([id, name, Symbol]) => (
          <button
            key={id}
            aria-pressed={theme === id}
            onClick={() => {
              setTheme(id)
              hide()
            }}
          >
            <Symbol />
            {name}
            {theme === id && <Check />}
          </button>
        ))}
      </div>
    </details>
  )
}
type Props = Appearance & {
  prefs: Preferences | null
  setPrefs: (p: Preferences) => void
  providers: Provider[]
  competitions: Competition[]
  showError: (e: unknown) => void
  setMessage: (s: string) => void
  navigate: (p: Page) => void
  startRefresh: (id?: number) => void
  automatic: boolean
  setAutomatic: (value: boolean) => void
  busy: boolean
}
const coverageLabels: Record<string, string> = {
  analytics_ready: 'Analytics available',
  results_only: 'Results only',
  fixtures_only: 'Schedule',
  unsupported: 'Unsupported',
  stale: 'Stale',
  partial: 'Partial',
  unavailable: 'Unavailable',
}
type ModelStatus = {
  active_model: string
  market_mode: 'results_only' | 'eligible_quotes' | 'synthetic'
  latest_coverage_check: string | null
  prospective_candidate: 'research_only' | 'unavailable'
}
const marketLabels: Record<ModelStatus['market_mode'], string> = {
  results_only: 'Results only',
  eligible_quotes: 'Eligible quotes when available',
  synthetic: 'Illustrative probabilities',
}
export function Settings({
  prefs,
  setPrefs,
  theme,
  setTheme,
  providers,
  competitions,
  showError,
  setMessage,
  navigate,
  startRefresh,
  automatic,
  setAutomatic,
  busy,
}: Props) {
  const [draft, edit] = useState<Preferences>()
  const [coverage, setCoverage] = useState<RecordValue[]>([])
  const [marketCoverage, setMarketCoverage] = useState<RecordValue[] | null>()
  const [usage, setUsage] = useState<RecordValue[]>([])
  const [modelStatus, setModelStatus] = useState<ModelStatus | false>()
  const [saving, setSaving] = useState(false)
  const [id, setId] = useState('')
  const values = draft || prefs
  const [protectedSession, setProtectedSession] = useState(false)
  useEffect(() => {
    let active = true
    api<ModelStatus>('/model-status')
      .then((value) => { if (active) setModelStatus(value) })
      .catch(() => { if (active) setModelStatus(false) })
    return () => { active = false }
  }, [providers])
  useEffect(() => {
    if (import.meta.env.VITE_DEMO_MODE === 'true') return
    fetch('/api/health')
      .then(r => setProtectedSession(r.headers.get('X-Authentication') === 'required'))
      .catch(() => setProtectedSession(false))
  }, [])
  useEffect(() => {
    if (import.meta.env.VITE_DEMO_MODE === 'true') return
    api('/providers/coverage')
      .then((v) => setCoverage(items(v)))
      .catch(showError)
    api('/providers/market-coverage')
      .then((v) => setMarketCoverage(items(v)))
      .catch(() => setMarketCoverage(null))
    api('/usage')
      .then((v) => setUsage(items(v)))
      .catch(showError)
  }, [showError, providers])
  async function save() {
    if (!values) return
    try {
      if (!values.timezone.trim()) throw new Error('Select a time zone.')
      dateInZone(values.timezone)
      if (values.min_probability > values.max_probability)
        throw new Error('Minimum probability exceeds maximum probability.')
      setSaving(true)
      setPrefs(await api<Preferences>('/settings', { method: 'PATCH', body: JSON.stringify(values) }))
      edit(undefined)
      setMessage('Settings saved')
    } catch (e) {
      showError(e instanceof RangeError ? new Error('Unknown time zone. Select one from the list.') : e)
    } finally {
      setSaving(false)
    }
  }
  const zones = Intl.supportedValuesOf('timeZone')
  return (
    <>
      <div className="page-title">
        <h2>Settings</h2>
        {import.meta.env.VITE_DEMO_MODE !== 'true' && protectedSession && <a href="/auth/login">Sign out</a>}
      </div>
      <div className="settings-grid">
        <div>
          <form
            className="card"
            onSubmit={(e) => {
              e.preventDefault()
              void save()
            }}
          >
            <h3>General</h3>
            {values ? (
              <>
                <label>
                  Browser time zone or chosen region
                  <input
                    required
                    list="zones"
                    value={values.timezone}
                    onChange={(e) => edit({ ...values, timezone: e.target.value })}
                  />
                </label>
                <datalist id="zones">
                  {['UTC', ...zones].map((z) => (
                    <option key={z} value={z} />
                  ))}
                </datalist>
                <button type="button" className="link" onClick={() => edit({ ...values, timezone: browserTimezone() })}>
                  Device time
                </button>
                <p className="hint">
                  The time zone determines kickoff times and day boundaries. Date-only fixtures keep the date supplied by the
                  provider.
                </p>
                <button type="button" className="link" onClick={() => navigate('models')}>
                  Model reports
                </button>
                <div className="actions">
                  <button type="submit" disabled={saving} className="primary">
                    Save
                  </button>
                </div>
              </>
            ) : (
              <p>Loading settings…</p>
            )}
          </form>
          <section className="card">
            <h3>Appearance</h3>
            <div className="theme-options">
              {themes.map(([id, label, Icon]) => (
                <button key={id} aria-pressed={theme === id} onClick={() => setTheme(id)}>
                  <Icon />
                  {label}
                </button>
              ))}
            </div>
            <p className="hint">Theme changes are saved on this device immediately.</p>
          </section>
          <section className="card" aria-labelledby="model-status-heading">
            <h3 id="model-status-heading">Data &amp; model status</h3>
            {modelStatus ? <>
              <div className="source-row"><strong>Active model</strong><span>{modelStatus.active_model}</span></div>
              <div className="source-row"><strong>Market input</strong><span>{marketLabels[modelStatus.market_mode]}</span></div>
              {modelStatus.market_mode === 'synthetic' ? (
                <p className="hint">Fixtures, results and performance figures are illustrative.</p>
              ) : <>
                <div className="source-row"><strong>Latest coverage check</strong>
                  <span>{modelStatus.latest_coverage_check ? utc(modelStatus.latest_coverage_check, prefs?.timezone) : 'Unavailable'}</span>
                </div>
                <p className="hint">Actual start times and event statistics depend on source coverage. The prospective candidate runs in private research.</p>
              </>}
            </> : <p className="hint">{modelStatus === false ? 'Model status unavailable.' : 'Loading model status…'}</p>}
          </section>
        </div>
        {import.meta.env.VITE_DEMO_MODE === 'true' ? (
          <section className="card">
            <h3>Data sources</h3>
            <p>The demo uses a built-in sample schedule and fictional results. Time zone, theme, presets and saved accumulators are stored in this browser.</p>
          </section>
        ) : <div>
          <section className="card">
            <h3>Data sources</h3>
            <label className="check">
              <input type="checkbox" checked={automatic} onChange={(event) => setAutomatic(event.target.checked)} />
              Automatically refresh fixtures
            </label>
            <p className="hint">
              With the calendar open, schedules are checked every 6 hours and ongoing matches about every 15 minutes.
              Use the button below to refresh now.
            </p>
            <div className="filters">
              <label>
                Competition
                <select value={id} onChange={(e) => setId(e.target.value)}>
                  <option value="">All with providers</option>
                  {competitions
                    .filter((c) => c.provider)
                    .map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.name}
                      </option>
                    ))}
                </select>
              </label>
              <button disabled={busy} onClick={() => startRefresh(Number(id))}>
                {busy ? 'Updating…' : 'Refresh data'}
              </button>
            </div>
            {providers.length ? (
              providers.map((p) => (
                <div key={p.name} className="source-row">
                  <strong>{p.name}</strong>
                  <span>{p.status}</span>
                  <small>{p.coverage}</small>
                  {p.last_success_at && <small>Checked {utc(p.last_success_at, prefs?.timezone)}</small>}
                  {p.remaining != null && (
                    <small>
                      Requests {p.used ?? 'N/A'} · Remaining {p.remaining}
                    </small>
                  )}
                </div>
              ))
            ) : (
              <p>Availability unknown.</p>
            )}
          </section>
          <section className="card">
            <h3>Advanced settings</h3>
            <details>
              <summary>Market coverage</summary>
              <p className="hint">Exact, scheduled fixtures in the next seven days, grouped by fixture provider.</p>
              {marketCoverage?.length ? <div className="table-wrap"><table aria-label="Market coverage by competition">
                <thead><tr><th>Competition</th><th>Feed</th><th>Current prices</th><th>Stale</th></tr></thead>
                <tbody>{marketCoverage.map(row => <tr key={`${row.competition}:${row.provider}`}>
                  <td>{String(row.competition)}</td><td>{String(row.provider)}</td>
                  <td>{String(row.available)} / {String(row.fixtures)}</td><td>{String(row.stale)}</td>
                </tr>)}</tbody>
              </table></div> : <p>{marketCoverage === undefined ? 'Loading market coverage…' :
                marketCoverage === null ? 'Market coverage unavailable.' : 'No timed fixtures in this window.'}</p>}
            </details>
            <details>
              <summary>API usage and quotas</summary>
              {usage.length ? (
                usage.map((u, i) => (
                  <p key={i}>
                    {String(u.provider)}: {String(u.calls)} requests on {String(u.day)}
                  </p>
                ))
              ) : (
                <p>No API usage recorded.</p>
              )}
            </details>
            <details>
              <summary>Competition coverage ({competitions.length})</summary>
              <p className="hint">A catalog entry does not guarantee access to statistics.</p>
              {coverage.length ? (
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Competition</th>
                        <th>Season</th>
                        <th>Source</th>
                        <th>Timed schedule</th>
                        <th>Status</th>
                        <th>Checked</th>
                      </tr>
                    </thead>
                    <tbody>
                      {coverage.map((c, i) => (
                        <tr key={i}>
                          <td>{String(c.competition_name ?? c.competition_id)}</td>
                          <td>{String(c.season)}</td>
                          <td>{String(c.provider)}</td>
                          <td>
                            {(c.features as RecordValue)?.total
                              ? String((c.features as RecordValue).exact_count) +
                                ' of ' +
                                String((c.features as RecordValue).total)
                              : '—'}
                          </td>
                          <td>{coverageLabels[String(c.status)] || 'Unconfirmed'}</td>
                          <td>{utc(String(c.checked_at), prefs?.timezone)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p>No coverage data.</p>
              )}
            </details>
          </section>
        </div>}
      </div>
    </>
  )
}
