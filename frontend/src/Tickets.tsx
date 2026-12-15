import { useEffect, useState, type FormEvent } from 'react'
import { ChevronRight, Layers, Minus, Plus, X } from 'lucide-react'
import { api, dateInZone, percent, shiftDay, utc } from './api'
import { Crest, decimalOdd } from './MatchCard'
import { clubName } from './clubNames'
import type { Competition, Country, Ticket } from './shared'
import { Archive } from './Archive'
import { TicketFilters, defaultTicketFilters, hasFilterLists, type TicketFilterState } from './TicketFilters'
import './tickets.css'

const priceFormat = new Intl.NumberFormat('en-GB', { minimumFractionDigits: 2, maximumFractionDigits: 4 })
const CURRENT = import.meta.env.VITE_DEMO_MODE === 'true' ? 'expresser-demo-current-slip' : 'expresser-current-slip'
const RANGE = 'expresser-ticket-day'
type Props = { timezone: string; onCompare: (id: number) => void }

function initialDays(today: string) {
  try {
    const { from, to } = JSON.parse(sessionStorage.getItem(RANGE) || '{}')
    if (from && to && from <= to && to >= today)
      return { from: from < today ? today : from, to }
  } catch { /* Start with today's matches. */ }
  return { from: today, to: import.meta.env.VITE_DEMO_MODE === 'true' ? shiftDay(today, 6) : today }
}

function TicketBody({ ticket, timezone, onCompare }: Props & { ticket: Ticket }) {
  const bookmakers = [...new Set(ticket.legs.map((leg) => leg.bookmaker).filter(Boolean))]
  const requested = Number(ticket.filters?.max_legs)
  return (
    <>
      {!!ticket.shortfall && (
        <p role="alert" className="notice warn">Incomplete draft · {ticket.shortfall} more selections needed. No filters were relaxed.</p>
      )}
      <div className="slip-totals">
        <div><span>{bookmakers.length > 1 ? 'Combined odds ≈' : 'Combined odds'}</span><strong>{ticket.total_odds ? decimalOdd(ticket.total_odds) : '—'}</strong></div>
        <div title="Estimate assuming independent outcomes"><span>All win</span><strong>{percent(ticket.probability_independence)}</strong></div>
        <div><span>Matches</span><strong>{ticket.legs.length}{requested > ticket.legs.length && <small> of {requested}</small>}</strong></div>
      </div>
      <div className="slip-time">
        Joint estimates assume independent matches. Dependence may change these probabilities.
        {ticket.probability_push_no_loss_independence != null && <div>Push without loss {percent(ticket.probability_push_no_loss_independence)} · No loss {percent(ticket.probability_no_loss_independence)}</div>}
        {(ticket.exploratory || ticket.legs.some(leg => leg.reliability !== 'calibrated')) && <p>Includes exploratory estimates without independent calibration.</p>}
      </div>
      {ticket.legs.map((leg) => (
        <button key={leg.fixture_id} className="slip-leg" onClick={() => onCompare(leg.fixture_id)}>
          <span className="leg-meta">{utc(leg.kickoff_utc, timezone)} · {leg.competition_name}</span>
          <span className="leg-clubs">
            {[leg.home_team, leg.away_team].map((name, i) => (
              <span key={i}><Crest name={name || ''} size={20} />{clubName(name || '')}</span>
            ))}
          </span>
          <span className="leg-pick"><b>{leg.market}</b><span>{percent(leg.p_full_win)}</span></span>
          <span className="leg-price"><strong>{leg.price ? priceFormat.format(leg.price) : '—'}</strong><small>{leg.bookmaker}</small></span>
          <ChevronRight size={16} />
          <span className="leg-meta">
            {leg.mode?.replaceAll('_', ' ')} · Estimated {utc(leg.predicted_at, timezone)}
            {leg.p_push != null && leg.p_push > 0 && <> · Push {percent(leg.p_push)}</>}
            <br />{leg.odds_observed_at ? 'Quoted ' + utc(leg.odds_observed_at, timezone) : 'No quote timestamp'}
            {leg.odds_status && <> · {leg.odds_status}</>}
          </span>
        </button>
      ))}
      <div className="slip-time">
        Saved snapshot · {utc(ticket.created_at, timezone)}
        {bookmakers.length > 1 && <div>Multiple bookmakers · combined odds are indicative</div>}
      </div>
    </>
  )
}

type BuilderProps = Props & { competitions: Competition[]; countries: Country[]; showError: (error: unknown) => void }

export function Tickets({ timezone, onCompare, competitions, countries, showError }: BuilderProps) {
  const today = dateInZone(timezone)
  const [days, setDays] = useState(() => initialDays(today))
  const [advanced, setAdvanced] = useState(false)
  const [filters, setFilters] = useState(() => defaultTicketFilters(days.from, days.to, timezone))
  const [archive, setArchive] = useState(false)
  const [count, setCount] = useState('5')
  const [chance, setChance] = useState('60')
  const [ceiling, setCeiling] = useState('92')
  const [min, setMin] = useState('1.15')
  const [max, setMax] = useState('3')
  const [priced, setPriced] = useState(true)
  const [ticket, setTicket] = useState<Ticket>()
  const [loading, setLoading] = useState(!!localStorage.getItem(CURRENT))
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  useEffect(() => {
    const incoming = sessionStorage.getItem(RANGE)
    sessionStorage.removeItem(RANGE)
    const current = Number(localStorage.getItem(CURRENT))
    if (!current) {
      setLoading(false)
      return
    }
    let active = true
    api<Ticket>('/tickets/' + current)
      .then((value) => {
        if (!active) return
        setTicket(value)
        const f = value.filters
        if (!f) return
        if (hasFilterLists(f as TicketFilterState)) {
          setFilters({ ...(f as TicketFilterState), timezone })
          setAdvanced(true)
        }
        setCount(String(f.max_legs))
        setChance(String(Math.round(Number(f.min_probability) * 100)))
        setCeiling(String(Math.round(Number(f.max_probability ?? 0.92) * 100)))
        setPriced(f.min_odds != null || f.max_odds != null)
        setMin(String(f.min_odds ?? 1.15))
        setMax(String(f.max_odds ?? 3))
        if (!incoming && String(f.end_date) >= today)
          setDays({ from: String(f.start_date) < today ? today : String(f.start_date), to: String(f.end_date) })
      })
      .catch(() => { if (active) setMessage('Could not load this accumulator.') })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [today])

  async function generate(e: FormEvent) {
    e.preventDefault()
    if (busy || loading) return
    if (!advanced && Number(chance) > Number(ceiling)) {
      setMessage('Minimum win probability exceeds the maximum.')
      return
    }
    if (priced && Number(min) > Number(max)) {
      setMessage('Check the odds range.')
      return
    }
    setBusy(true)
    setMessage('')
    try {
      const result = await api<{ tickets: Ticket[]; reason?: string }>('/tickets/generate', {
        method: 'POST',
        body: JSON.stringify({
          ...(advanced ? { ...filters, max_probability: filters.max_probability ?? 1 } : {
            start_date: days.from, end_date: days.to, include_exploratory: true,
            min_legs: Number(count), max_legs: Number(count), min_probability: Number(chance) / 100,
            max_probability: Number(ceiling) / 100,
          }),
          timezone,
          min_odds: priced ? Number(min) : null, max_odds: priced ? Number(max) : null,
        }),
      })
      const next = result.tickets[0]
      if (next) {
        localStorage.setItem(CURRENT, String(next.id))
        setTicket(next)
      } else {
        setMessage(result.reason || 'No selections with available odds meet the criteria. Try another date or threshold.')
      }
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Could not build an accumulator.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="slip-page">
      <div className="page-title">
        <h2>Accumulator</h2>
        <button onClick={() => setArchive(!archive)}>{archive ? 'Back to builder' : 'Saved predictions'}</button>
      </div>
      {archive ? <Archive mode="advanced" timezone={timezone} showError={showError} /> : (
      <div className="slip-layout">
        <form className="panel slip-form" onSubmit={generate}>
          <h3>Selection criteria</h3>
          <fieldset disabled={busy || loading}>
            {advanced ? (
              <TicketFilters advanced filters={{ ...filters, timezone }} onChange={setFilters} competitions={competitions} countries={countries} />
            ) : <>
            <div className="slip-dates">
              {[[0,'Today'], [1,'Tomorrow'], [6,'Next 7 days']].map(([offset, label]) => {
                const from = offset === 1 ? shiftDay(today, 1) : today
                const to = shiftDay(today, Number(offset))
                return <button key={label} type="button" aria-pressed={days.from === from && days.to === to}
                  onClick={() => setDays({ from, to })}>{label}</button>
              })}
            </div>
            <div className="slip-pair">
              <label>From<input type="date" required min={today} value={days.from}
                onChange={(e) => setDays({ from: e.target.value, to: e.target.value > days.to ? e.target.value : days.to })} /></label>
              <label>To<input type="date" required min={days.from} max={days.from ? shiftDay(days.from, 59) : undefined}
                value={days.to} onChange={(e) => setDays({ ...days, to: e.target.value })} /></label>
            </div>
            <div className="slip-step">
              <label htmlFor="leg-count">Matches</label>
              <button type="button" aria-label="Fewer matches" disabled={Number(count) <= 1} onClick={() => setCount(String(Number(count) - 1))}><Minus size={16} /></button>
              <input id="leg-count" type="number" min="1" max="20" required value={count} onChange={(e) => setCount(e.target.value)} />
              <button type="button" aria-label="More matches" disabled={Number(count) >= 20} onClick={() => setCount(String(Number(count) + 1))}><Plus size={16} /></button>
            </div>
            <label className="slip-chance">Minimum win probability, %
              <input type="number" required min="0" max="100" value={chance} onChange={(e) => setChance(e.target.value)} />
            </label>
            <label className="slip-chance">Maximum win probability, %
              <input type="number" required min="0" max="100" value={ceiling} onChange={(e) => setCeiling(e.target.value)} />
            </label>
            <small>Includes exploratory estimates. Extreme probabilities have limited evidence. One selection per match.</small>
            </>}
            <label className="quote-filter">
              <input type="checkbox" checked={priced} onChange={e => setPriced(e.target.checked)} />
              {import.meta.env.VITE_DEMO_MODE === 'true' ? 'Require sample odds' : 'Require current odds'}
            </label>
            {priced ? <div className="slip-pair">
              <label>Minimum odds<input type="number" required min="1" max="1000" step="0.01" value={min} onChange={(e) => setMin(e.target.value)} /></label>
              <label>Maximum odds<input type="number" required min="1.01" max="1000" step="0.01" value={max} onChange={(e) => setMax(e.target.value)} /></label>
            </div> : <small>Selections without prices are eligible. Combined odds require a quote for every selection.</small>}
            <button type="button" onClick={() => {
              if (!advanced) setFilters({
                ...defaultTicketFilters(days.from, days.to, timezone),
                min_legs: Number(count), max_legs: Number(count),
                min_probability: Number(chance) / 100,
                max_probability: Number(ceiling) / 100,
                reliable_data_only: false, include_exploratory: true,
              })
              setAdvanced(!advanced)
            }}>{advanced ? 'Use simple criteria' : 'Advanced filters and presets'}</button>
            <button type="submit" className="primary" aria-busy={busy}>{busy ? 'Searching…' : 'Build accumulator'}</button>
          </fieldset>
          {message && <p role="alert">{message}</p>}
        </form>
        <section className="panel slip" aria-live="polite">
          <div className="section-head">
            <h3>Current accumulator</h3>
            {ticket && <button className="link" disabled={busy} onClick={() => {
              localStorage.removeItem(CURRENT)
              setTicket(undefined)
              setMessage('')
            }}><X size={15} />Clear</button>}
          </div>
          {ticket ? <TicketBody {...{ ticket, timezone, onCompare }} /> : (
            <div className="slip-empty">
              <Layers size={36} strokeWidth={1.5} />
              <strong>{loading ? 'Loading…' : busy ? 'Looking for matches…' : 'No selections yet'}</strong>
              {!loading && !busy && <span>Choose your criteria and select “Build accumulator”.</span>}
            </div>
          )}
        </section>
      </div>)}
    </div>
  )
}
