import { useEffect, useState } from 'react'
import { TeamPair } from './MatchCard'
import { ChevronDown, Download, RotateCcw } from 'lucide-react'
import { api, downloadTicket, matchTime, percent, query, utc } from './api'
import type { Ticket } from './shared'
import { allMarketKeys, marketOptionLabel } from './TicketFilters'

import './archive.css'

type Props = {
  timezone: string
  mode: 'simple' | 'advanced'
  showError: (cause: unknown) => void
}

type Prediction = {
  id: number
  home_team?: string
  away_team?: string
  fixture_name: string
  competition_name?: string
  competition_id: number
  kickoff_utc?: string
  match_date?: string
  schedule_precision?: string
  final_score?: { home: number | null; away: number | null }
  market_label: string
  p_full_win?: number
  outcome: string
  alternatives?: { label: string; p_full_win?: number }[]
  created_at?: string
  model_version?: string
  reliability?: string
}

const outcomes: Record<string, string> = {
  won: 'Won',
  lost: 'Lost',
  pushed: 'Push',
  void: 'Cancelled',
  unsettled: 'Pending result',
}
const pageSize = 200

function Outcome({ value }: { value?: string }) {
  return <span className={`archive-outcome ${value}`}>{outcomes[value || ''] || 'Unsettled'}</span>
}

function PredictionRow({ row, timezone, advanced }: { row: Prediction; timezone: string; advanced: boolean }) {
  const score = row.final_score
  const hasScore = score?.home != null && score.away != null
  const reliability = row.reliability === 'calibrated' ? 'Calibrated' : 'Unvalidated'
  return (
    <details className="archive-row">
      <summary>
        <span className="archive-match">
          <strong>
            {row.home_team && row.away_team ? <TeamPair home={row.home_team} away={row.away_team} /> : row.fixture_name}
            {hasScore && ` (${score.home}:${score.away})`}
          </strong>
          <small>{row.competition_name || 'Unknown competition'}</small>
        </span>
        <span className="archive-time">
          {matchTime(row.kickoff_utc, row.match_date, row.schedule_precision, timezone)}
        </span>
        <span className="archive-pick">
          {row.market_label || 'Unknown selection'} <strong>{percent(row.p_full_win)}</strong>
        </span>
        <Outcome value={row.outcome} />
        <ChevronDown aria-hidden="true" size={16} />
      </summary>
      <div className="archive-detail">
        {!hasScore && <strong>Final score unconfirmed</strong>}
        {!!row.alternatives?.length && (
          <p>
            Also considered at the time{' '}
            {row.alternatives.map((m) => `${m.label} (${percent(m.p_full_win)})`).join(', ')}
          </p>
        )}
        <small>
          Prediction saved {utc(row.created_at, timezone)}. {reliability}.
        </small>
        {advanced && <p>Model version {row.model_version || 'Unknown'}</p>}
      </div>
    </details>
  )
}

function TicketRow({
  ticket,
  timezone,
  restore,
  busy,
  showError,
}: {
  ticket: Ticket
  timezone: string
  restore: () => void
  busy: boolean
  showError: Props['showError']
}) {
  const download = (format: 'csv' | 'json') => downloadTicket(ticket.id, format).catch(showError)
  return (
    <details className="archive-row">
      <summary>
        <span className="archive-match">
          <strong>{ticket.name}</strong>
          <small>
            # {ticket.id} / {ticket.archived ? 'Archived' : 'Active'}
          </small>
        </span>
        <span className="archive-time">{utc(ticket.created_at, timezone)}</span>
        <span className="archive-pick">
          Matches {ticket.legs.length} <strong>{percent(ticket.probability_independence)}</strong>
        </span>
        <Outcome value={ticket.status} />
        <ChevronDown aria-hidden="true" size={16} />
      </summary>
      <div className="archive-detail">
        <div className="actions">
          {ticket.archived && (
            <button type="button" disabled={busy} onClick={restore}>
              <RotateCcw size={16} />
              Restore
            </button>
          )}
          <button type="button" onClick={() => void download('csv')}>
            <Download size={16} />
            Export CSV
          </button>
          <button type="button" onClick={() => void download('json')}>
            <Download size={16} />
            Export JSON
          </button>
        </div>
        <p className="hint">The combined estimate assumes independent outcomes. This assumption is unverified.</p>
        {ticket.legs.map((leg) => (
          <div className="archive-leg" key={leg.fixture_id}>
            <span>
              <TeamPair home={leg.home_team} away={leg.away_team} />
            </span>
            <span className="archive-pick">
              {leg.market || leg.market_key} <strong>{percent(leg.p_full_win)}</strong>
            </span>
            <Outcome value={leg.outcome} />
          </div>
        ))}
      </div>
    </details>
  )
}

export function Archive({ timezone, mode, showError }: Props) {
  const [ticketsView, setTicketsView] = useState(false)
  const [search, setSearch] = useState('')
  const [date, setDate] = useState('')
  const [competition, setCompetition] = useState('')
  const [market, setMarket] = useState('')
  const [outcome, setOutcome] = useState('')
  const [archived, setArchived] = useState('')
  const [competitions, setCompetitions] = useState(new Map<number, string>())
  const [predictions, setPredictions] = useState<Prediction[]>([])
  const [tickets, setTickets] = useState<Ticket[]>([])
  const [loading, setLoading] = useState(true)
  const [failure, setFailure] = useState('')
  const [retry, setRetry] = useState(0)
  const [more, setMore] = useState(false)
  const [offset, setOffset] = useState(0)
  const [restoring, setRestoring] = useState(false)
  const [confirmation, setConfirmation] = useState('')

  const path = ticketsView
    ? '/tickets?' + query({ archived, limit: pageSize, offset })
    : '/predictions/history?' +
      query({
        date_from: date,
        date_to: date,
        competition_id: competition,
        market_key: market,
        outcome,
        timezone_name: timezone,
        limit: pageSize,
        offset,
      })

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    setLoading(true)
    setFailure('')
    setMore(false)
    if (offset === 0) {
      setTickets([])
      setPredictions([])
    }
    const load = async () => {
      try {
        if (ticketsView) {
          const { items } = await api<{ items: Ticket[] }>(path, { signal })
          if (signal.aborted) return
          setTickets((previous) => [...previous, ...items])
          setMore(items.length === pageSize)
        } else {
          const { items, total_capped } = await api<{ items: Prediction[]; total_capped: number }>(path, { signal })
          if (signal.aborted) return
          setPredictions((previous) => [...previous, ...items])
          setMore(offset + items.length < total_capped)
          setCompetitions((previous) => {
            const next = new Map(previous)
            for (const row of items) next.set(row.competition_id, row.competition_name || String(row.competition_id))
            return next
          })
        }
      } catch (cause) {
        if (!signal.aborted) setFailure(cause instanceof Error ? cause.message : 'Could not load records.')
      } finally {
        if (!signal.aborted) setLoading(false)
      }
    }
    void load()
    return () => controller.abort()
  }, [path, ticketsView, offset, retry])

  const restore = async (ticket: Ticket) => {
    setRestoring(true)
    setConfirmation('')
    try {
      const restored = await api<Ticket>(`/tickets/${ticket.id}/archive`, {
        method: 'PATCH',
        body: JSON.stringify({ archived: false }),
      })
      if (archived === 'true') {
        // Removing a result shifts the server's next offset for this filter.
        setOffset(0)
        setRetry((value) => value + 1)
      } else {
        setTickets((current) => current.map((t) => (t.id === ticket.id ? restored : t)))
      }
      setConfirmation(`“${ticket.name}” restored to active accumulators.`)
    } catch (cause) {
      showError(cause)
    } finally {
      setRestoring(false)
    }
  }

  const reset = () => {
    setDate('')
    setCompetition('')
    setMarket('')
    setSearch('')
    setOutcome('')
    setArchived('')
    setOffset(0)
    setConfirmation('')
  }
  const switchView = (tickets: boolean) => {
    if (tickets === ticketsView) return
    reset()
    setTicketsView(tickets)
  }
  const term = search.trim().toLocaleLowerCase('en-GB')
  const matches = (value: string) => value.toLocaleLowerCase('en-GB').includes(term)
  const shown = predictions.filter((p) => matches(`${p.fixture_name} ${p.competition_name || ''}`))
  const saved = tickets.filter(
    (t) =>
      (!outcome || t.status === outcome) &&
      (!archived || String(t.archived) === archived) &&
      (matches(t.name) || t.legs.some((l) => matches(`${l.home_team} ${l.away_team}`))),
  )
  const count = ticketsView ? saved.length : shown.length
  const filtered = Boolean(date || competition || market || search || outcome || archived)

  return (
    <section className="archive">
      <h2>Archive</h2>
      <div className="tabs" role="group" aria-label="Record type">
        <button
          type="button"
          aria-pressed={!ticketsView}
          className={!ticketsView ? 'active' : ''}
          onClick={() => switchView(false)}
        >
          Predictions
        </button>
        <button
          type="button"
          aria-pressed={ticketsView}
          className={ticketsView ? 'active' : ''}
          onClick={() => switchView(true)}
        >
          Saved accumulators
        </button>
      </div>
      <div className="card">
        <div className={ticketsView ? 'filters archive-filters ticket-records' : 'filters archive-filters'}>
          <label>
            Search
            <input
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder={ticketsView ? 'Name or team' : 'Team or competition'}
            />
          </label>
          {ticketsView ? (
            <label>
              Status
              <select
                value={archived}
                disabled={restoring}
                onChange={(e) => {
                  setOffset(0)
                  setArchived(e.target.value)
                }}
              >
                <option value="">All accumulators</option>
                <option value="true">Archived</option>
                <option value="false">Active</option>
              </select>
            </label>
          ) : (
            <>
              <label>
                Match date
                <input
                  type="date"
                  value={date}
                  onChange={(e) => {
                    setOffset(0)
                    setDate(e.target.value)
                  }}
                />
              </label>
              <label>
                Competition
                <select
                  value={competition}
                  onChange={(e) => {
                    setOffset(0)
                    setCompetition(e.target.value)
                  }}
                >
                  <option value="">All competitions</option>
                  {[...competitions]
                    .sort((a, b) => a[1].localeCompare(b[1], 'en-GB'))
                    .map(([id, name]) => (
                      <option key={id} value={id}>
                        {name}
                      </option>
                    ))}
                </select>
              </label>
              <label>
                Market
                <select
                  value={market}
                  onChange={(e) => {
                    setOffset(0)
                    setMarket(e.target.value)
                  }}
                >
                  <option value="">All markets</option>
                  {allMarketKeys.map((m) => (
                    <option key={m} value={m}>
                      {marketOptionLabel(m)}
                    </option>
                  ))}
                </select>
              </label>
            </>
          )}
          <label>
            Outcome
            <select
              value={outcome}
              onChange={(e) => {
                if (!ticketsView) setOffset(0)
                setOutcome(e.target.value)
              }}
            >
              <option value="">Any</option>
              {Object.entries(outcomes).map(([key, value]) => (
                <option key={key} value={key}>
                  {value}
                </option>
              ))}
            </select>
          </label>
          <button type="button" onClick={reset} disabled={!filtered}>
            Reset
          </button>
        </div>
        {confirmation && (
          <p role="status" className="notice">
            {confirmation}
          </p>
        )}
        {count > 0 && (
          <div className="archive-list">
            <div className="archive-columns" aria-hidden="true">
              <span>
                {ticketsView ? 'Accumulator' : 'Match'} ({count})
              </span>
              <span>{ticketsView ? 'Created' : 'Kickoff'}</span>
              <span>{ticketsView ? 'Selections and estimate' : 'Selection and estimate'}</span>
              <span>Outcome</span>
            </div>
            {ticketsView
              ? saved.map((t) => (
                  <TicketRow
                    key={t.id}
                    ticket={t}
                    timezone={timezone}
                    restore={() => void restore(t)}
                    busy={restoring}
                    showError={showError}
                  />
                ))
              : shown.map((p) => (
                  <PredictionRow key={p.id} row={p} timezone={timezone} advanced={mode === 'advanced'} />
                ))}
          </div>
        )}
        {loading && <p role="status">Loading records…</p>}
        {failure && (
          <div role="alert" className="notice error">
            {failure}{' '}
            <button type="button" onClick={() => setRetry((n) => n + 1)}>
              Retry
            </button>
          </div>
        )}
        {!count && !failure && !loading && (
          <div className="archive-empty" role="status">
            {filtered ? (
              <>
                No matching records in this batch.{' '}
                <button type="button" className="link" onClick={reset}>
                  Clear filters
                </button>
              </>
            ) : ticketsView ? (
              'No saved accumulators yet.'
            ) : (
              'Predictions from saved accumulators will appear here.'
            )}
          </div>
        )}
        {more && (
          <div className="actions">
            <button type="button" onClick={() => setOffset((value) => value + pageSize)}>
              Load more
            </button>
            <small>Search covers loaded records.</small>
          </div>
        )}
      </div>
    </section>
  )
}
