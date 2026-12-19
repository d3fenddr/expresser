import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import {
  CalendarDays,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Clock3,
  ListFilter,
  PanelsTopLeft,
  RefreshCw,
  Search,
  Trophy,
  X,
} from 'lucide-react'
import { api, dateInZone, items, localDayRange, matchTime, percent, query, shiftDay, utc } from './api'
import { readRecent, type Page, type Fixture, type Competition, type Country } from './shared'
import { Flag, MatchCard, TeamPair, type MatchActions } from './MatchCard'
import { Dashboard } from './Performance'
import { clubMatches } from './clubNames'
import { FavoriteControls, storedWinPercent } from './FavoriteControls'

const Preview = lazy(() => import('./Analysis').then((m) => ({ default: m.Preview })))
const fullDate = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'long', year: 'numeric' })
const monthDay = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short' })
const weekday = new Intl.DateTimeFormat('en-GB', { weekday: 'short' })

const defaults = { country: '', competition: '', search: '', status: '', minProbability: '', international: true }
type Filters = typeof defaults & { market?: 'win' | 'double' | '' }
function validDay(day: string) {
  return /^\d{4}-\d{2}-\d{2}$/.test(day) && day >= '0002-01-01' && day <= '9998-12-31'
}
function storedDays(prefix: string) {
  try {
    const [from, to] = (sessionStorage.getItem(prefix + '-days') || '').split(',')
    if (!validDay(from) || !validDay(to)) return []
    shiftDay(from, 0)
    shiftDay(to, 0)
    return [from, to]
  } catch {
    return []
  }
}
function storedFilters(prefix: string): Filters {
  try {
    const raw = JSON.parse(sessionStorage.getItem(prefix + '-filters') || 'null')
    if (raw && Object.keys(defaults).every((k) => typeof raw[k] === typeof defaults[k as keyof typeof defaults])) {
      return { ...raw, minProbability: prefix === 'favorites' ? '' : raw.minProbability, market: prefix === 'favorites' && ['win', 'double'].includes(raw.market) ? raw.market : '' }
    }
  } catch {
    /* Invalid session state */
  }
  return defaults
}
function shortDate(date: string) {
  return fullDate.format(new Date(date + 'T12:00'))
}
function cupDates(first: string, last: string) {
  const format = (day: string) =>
    monthDay.format(new Date(day + 'T12:00')).replace('.', '')
  if (first === last) return format(first)
  return (first.slice(0, 7) === last.slice(0, 7) ? Number(first.slice(-2)) : format(first)) + '–' + format(last)
}
function fixtureDay(f: Fixture, tz: string) {
  return f.kickoff_utc && f.schedule_precision !== 'date_only'
    ? dateInZone(tz, new Date(f.kickoff_utc))
    : f.match_date || ''
}
export function useSchedule(timezone: string, version: number, enabled: boolean, favorites = false) {
  const prefix = favorites ? 'favorites' : 'centre'
  const sortKey = favorites ? 'favorites-sort' : 'expresser-sort'
  const [clock, setClock] = useState(() => new Date())
  const today = dateInZone(timezone, clock)
  useEffect(() => {
    if (!enabled) return
    const tick = () => setClock(new Date())
    tick()
    const timer = window.setInterval(tick, 30000)
    document.addEventListener('visibilitychange', tick)
    return () => {
      clearInterval(timer)
      document.removeEventListener('visibilitychange', tick)
    }
  }, [enabled])
  const [range, setRange] = useState(() => storedDays(prefix))
  const [winPercent, setWinPercent] = useState(storedWinPercent)
  const [filters, setFilters] = useState(() => storedFilters(prefix))
  const [sort, setSort] = useState(() => localStorage.getItem(sortKey) || 'time')
  const [fixtures, setFixtures] = useState<Fixture[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const from = range[0] || today,
    to = range[1] || from
  const doubleOnly = favorites && filters.market === 'double'
  const includePreview =
    !favorites && (sort === 'probability' || sort === 'reliability' || !!filters.minProbability)
  const first = from,
    last = to
  function dates(start: string, end = start) {
    if (!validDay(start) || !validDay(end)) return
    if (start === today && end === today) {
      sessionStorage.removeItem(prefix + '-days')
      setRange([])
      return
    }
    sessionStorage.setItem(prefix + '-days', [start, end].join(','))
    setRange([start, end])
  }
  useEffect(() => {
    sessionStorage.setItem(prefix + '-filters', JSON.stringify(filters))
  }, [filters, prefix])
  useEffect(() => {
    localStorage.setItem(sortKey, sort)
  }, [sort, sortKey])
  useEffect(() => {
    if (!enabled) return
    const controller = new AbortController()
    const { signal } = controller
    async function fetchDays() {
      setLoading(true)
      setError('')
      setFixtures([])
      try {
        const bounds = localDayRange(first, last, timezone)
        if (Date.parse(bounds.to) - Date.parse(bounds.from) > 60 * 86400000)
          throw new Error('Select up to 60 days.')
        const rows: Fixture[] = []
        do {
          const data = await api<{ items: Fixture[]; total_capped: number }>(
            '/fixtures?' +
              query({
                ...bounds,
                timezone_name: timezone,
                active: 'false',
                favorites_only: favorites ? 'true' : undefined,
                min_win_percent: favorites ? winPercent : undefined,
                double_chance_only: doubleOnly ? 'true' : undefined,
                include_preview: String(includePreview),
                limit: 200,
                offset: rows.length,
              }),
            { signal },
          )
          if (signal.aborted) return
          rows.push(...data.items)
          if (!data.items.length || rows.length >= data.total_capped) break
        } while (rows.length < 5000)
        setFixtures(rows)
      } catch (e) {
        if (!signal.aborted) setError(String((e as Error).message))
      } finally {
        if (!signal.aborted) setLoading(false)
      }
    }
    void fetchDays()
    return () => controller.abort()
  }, [first, last, enabled, timezone, version, retry, favorites, includePreview, winPercent, doubleOnly])
  return {
    first,
    last,
    from,
    to,
    today,
    clock,
    dates,
    filters,
    setFilters,
    sort,
    setSort,
    winPercent,
    setWinPercent,
    fixtures,
    loading,
    error,
    retry: () => setRetry((n) => n + 1),
  }
}

function Sheet({ title, children, close }: { title: string; children: ReactNode; close: () => void }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const el = ref.current!
    const opener = document.activeElement
    el.showModal()
    return () => {
      el.close()
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus({ preventScroll: true })
    }
  }, [])
  return (
    <dialog
      ref={ref}
      aria-label={title}
      onCancel={close}
      onClick={(e) => {
        if (e.target === ref.current) close()
      }}
    >
      <div className="sheet">
        <div className="section-head">
          <h3>{title}</h3>
          <button className="icon" aria-label="Close" onClick={close}>
            <X />
          </button>
        </div>
        {children}
      </div>
    </dialog>
  )
}
type Props = MatchActions & {
  schedule: ReturnType<typeof useSchedule>
  home: boolean
  favorites: boolean
  timezone: string
  competitions: Competition[]
  countries: Country[]
  navigate: (page: Page) => void
  version: number
  startRefresh: (id?: number) => void
  busy: boolean
}

function ClubSearch({
  today,
  timezone,
  openFixture,
}: {
  today: string
  timezone: string
  openFixture: (id: number) => void
}) {
  const [term, setTerm] = useState('')
  const [rows, setRows] = useState<Fixture[]>()
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const last = shiftDay(today, 6)
  useEffect(() => {
    const controller = new AbortController()
    setError('')
    setRows(undefined)
    async function load() {
      const results: Fixture[] = []
      const bounds = localDayRange(today, last, timezone)
      while (true) {
        const data = await api<{ items: Fixture[]; total_capped: number }>(
          '/fixtures?' +
            query({
              ...bounds,
              timezone_name: timezone,
              active: 'true',
              limit: 200,
              offset: results.length,
            }),
          { signal: controller.signal },
        )
        results.push(...data.items)
        if (!data.items.length || results.length >= data.total_capped) break
      }
      if (!controller.signal.aborted) setRows(results)
    }
    void load().catch((e: Error) => {
      if (!controller.signal.aborted) setError(e.message)
    })
    return () => controller.abort()
  }, [today, last, timezone, retry])
  const search = term.trim()
  const matches = search
    ? rows?.filter((row) => clubMatches(row.home_team, search) || clubMatches(row.away_team, search))
    : []
  return (
    <section className="club-search">
      <p className="hint">
        {shortDate(today)} — {shortDate(last)} · {timezone}
      </p>
      <label className="search-box">
        <Search />
        <input
          type="search"
          aria-label="Club name"
          placeholder="e.g. Inter"
          value={term}
          onChange={(e) => setTerm(e.target.value)}
          autoFocus
        />
      </label>
      {error ? (
        <p role="alert">
          {error} <button onClick={() => setRetry((value) => value + 1)}>Retry</button>
        </p>
      ) : !rows ? (
        <p role="status">Loading fixtures…</p>
      ) : search && !matches?.length ? (
        <p role="status">No fixtures found for this club in the next seven days.</p>
      ) : (
        matches?.map((row) => (
          <button className="saved-row" key={row.id} onClick={() => openFixture(row.id)}>
            <span>
              <TeamPair home={row.home_team} away={row.away_team} />
            </span>
            <small>
              {row.competition_name} · {matchTime(row.kickoff_utc, row.match_date, row.schedule_precision, timezone)}
            </small>
          </button>
        ))
      )}
    </section>
  )
}

function Saved({ openFixture }: { openFixture: Props['openFixture'] }) {
  const [recent, setRecent] = useState<Fixture[]>([])
  useEffect(() => {
    Promise.all(readRecent().map((id) => api<Fixture>('/fixtures/' + id).catch(() => null))).then((rows) =>
      setRecent(rows.filter((r): r is Fixture => !!r)),
    )
  }, [])
  return (
    <>
      {recent.length > 0 && (
        <section className="panel saved">
          <h3>Recently viewed</h3>
          {recent.map((f) => (
            <button key={f.id} className="saved-row" onClick={() => openFixture(f.id)}>
              <span>
                <TeamPair home={f.home_team} away={f.away_team} />
              </span>
            </button>
          ))}
        </section>
      )}
    </>
  )
}

export function MatchCentre({
  schedule: s,
  timezone,
  competitions,
  countries,
  openFixture,
  home,
  favorites,
  navigate,
  startRefresh,
  busy,
  version,
}: Props) {
  const { from, to, today, dates, fixtures, sort, setSort, filters: f, setFilters } = s
  const [sheet, setSheet] = useState<'filters' | 'match' | 'dates' | 'club' | null>(null)
  const selectionKey = favorites ? 'favorites-selected' : 'centre-selected'
  const [selected, select] = useState(() => Number(sessionStorage.getItem(selectionKey)))
  const [collapsed, collapse] = useState(() => localStorage.getItem('centre-collapse') === 'yes')
  const [closed, setClosed] = useState<string[]>([])
  const [next, setNext] = useState<Fixture[]>()
  const [nextError, setNextError] = useState(false)
  const [wide, setWide] = useState(() => matchMedia('(min-width: 960px)').matches)
  useEffect(() => {
    const mq = matchMedia('(min-width: 960px)')
    const resize = () => {
      setWide(mq.matches)
      setSheet(null)
    }
    mq.addEventListener('change', resize)
    return () => mq.removeEventListener('change', resize)
  }, [])
  useEffect(() => {
    if (!home) return
    let active = true
    setNextError(false)
    api(
      '/fixtures?' +
        query({
          ...localDayRange(shiftDay(today, 1), shiftDay(today, 14), timezone),
          limit: 4,
          timezone_name: timezone,
        }),
    )
      .then((v) => {
        if (active) setNext(items(v))
      })
      .catch(() => {
        if (active) setNextError(true)
      })
    return () => {
      active = false
    }
  }, [today, home, timezone, version])
  const match = (patch: Partial<Filters>) => {
    setFilters({ ...f, ...patch })
    setClosed([])
  }
  const reset = () => {
    setFilters(defaults)
    setSort('time')
    setClosed([])
  }
  const filterCount = (Object.keys(defaults) as (keyof typeof defaults)[]).filter((k) => f[k] !== defaults[k]).length
  const { rows, dayMatches, counts, shown, lastUpdated } = useMemo(() => {
    const search = f.search.trim()
    const now = Date.now()
    const probability = (row: Fixture) => (favorites ? row.favorite?.probability : row.best_pick?.p_full_win) ?? -1
    const dayMatches = fixtures.filter(
      (row) =>
        (!favorites || (row.favorite && (!f.market || (row.favorite.key.startsWith('P') ? 'win' : 'double') === f.market))) &&
        (f.international || row.competition_type === 'domestic_top' || row.competition_type === 'domestic_lower') &&
        (!f.country || row.country === f.country) &&
        (!f.status ||
          (row.status === f.status &&
            (f.status !== 'scheduled' ||
              (!row.kickoff_utc
                ? !!row.match_date && row.match_date >= today
                : Date.parse(row.kickoff_utc) > now)))) &&
        (!f.minProbability || probability(row) >= Number(f.minProbability)) &&
        (!search ||
          clubMatches(row.home_team, search) ||
          clubMatches(row.away_team, search) ||
          row.competition_name?.toLowerCase().includes(search.toLowerCase())),
    )
    const counts = new Map<number, number>()
    for (const row of dayMatches) counts.set(row.competition_id, (counts.get(row.competition_id) || 0) + 1)
    const rows = dayMatches.filter((row) => !f.competition || row.competition_id === Number(f.competition))
    if (sort === 'probability') rows.sort((a, b) => probability(b) - probability(a))
    if (sort === 'quality') rows.sort((a, b) => Number(b.data_status === 'fresh') - Number(a.data_status === 'fresh'))
    if (sort === 'competition')
      rows.sort((a, b) => String(a.competition_name).localeCompare(String(b.competition_name), 'en-GB'))
    if (sort === 'reliability')
      rows.sort(
        (a, b) => Number(b.best_pick?.reliability === 'calibrated') - Number(a.best_pick?.reliability === 'calibrated'),
      )
    const groups = new Map<string, Fixture[]>()
    for (const row of rows) {
      const key = fixtureDay(row, timezone) + '/' + row.competition_id
      if (!groups.has(key)) groups.set(key, [])
      groups.get(key)!.push(row)
    }
    const shown = home ? Array.from(groups).slice(0, 3) : Array.from(groups)
    const lastUpdated = rows.reduce<string | undefined>((oldest, row) => {
      const stamp = row.last_refreshed || ''
      return oldest === undefined || stamp < oldest ? stamp : oldest
    }, undefined)
    return { rows, dayMatches, counts, shown, lastUpdated }
  }, [fixtures, favorites, f, today, sort, timezone, home, s.clock])
  const visibleRows = shown.flatMap(([key, group]) => (closed.includes(key) ? [] : home ? group.slice(0, 4) : group))
  const active = visibleRows.find((row) => row.id === selected) ?? visibleRows[0]
  const context = useRef<HTMLElement>(null)
  useEffect(() => {
    context.current?.scrollTo(0, 0)
  }, [active?.id])
  const current = competitions.find((c) => String(c.id) === f.competition)
  const [leagueQuery, setLeagueQuery] = useState('')
  const domestic = useMemo(() => countries.flatMap((country) => {
    return competitions
      .filter((c) => (c.type === 'domestic_top' || c.type === 'domestic_lower') && c.country === country.code && c.provider)
      .sort((a, b) => a.code.localeCompare(b.code))
      .map((league) => ({ league, country }))
  }), [competitions, countries])
  const leagueDate = (day: string) => day.length === 10 ? day : dateInZone(timezone, new Date(day))
  const cups = ['uefa.cl', 'uefa.el', 'uefa.ecl'].flatMap((code) => {
    const cup = competitions.find((c) => c.code === code)
    if (!cup?.cup_window) return []
    const first = leagueDate(cup.cup_window.first)
    const last = leagueDate(cup.cup_window.last)
    return [{ cup, first, last, upcoming: cup.cup_window.upcoming }]
  })
  const togglePanel = useCallback((value: boolean) => {
    collapse(value)
    localStorage.setItem('centre-collapse', value ? 'yes' : 'no')
  }, [])
  const choose = useCallback((row: Fixture) => {
    select(row.id)
    sessionStorage.setItem(selectionKey, String(row.id))
    if (!wide) setSheet('match')
    else togglePanel(false)
  }, [wide, selectionKey, togglePanel])
  function goDate(d: string, end = d) {
    sessionStorage.removeItem(home ? 'scroll-overview' : favorites ? 'scroll-favorites' : 'scroll-matches')
    dates(d, end)
    setSheet(null)
    setClosed([])
    window.scrollTo(0, 0)
  }
  const filters = (
    <>
      <div className="section-head">
        <h3>Competitions</h3>
        {filterCount > 0 && (
          <button className="link" onClick={reset}>
            Reset
          </button>
        )}
      </div>
      {domestic.length > 0 && (
        <details className="europe-leagues">
          <summary>Leagues <small>{domestic.length}</small></summary>
          <div className="league-list">
            <input
              type="search"
              aria-label="Find a country or league"
              placeholder="Country or league"
              value={leagueQuery}
              onChange={(event) => setLeagueQuery(event.target.value)}
            />
            <div className="europe-options">
              {domestic.map(({ league, country }) => {
                if (!(country.name + ' ' + league.name).toLowerCase().includes(leagueQuery.trim().toLowerCase())) return null
                const range = league.league_window
                const first = range && leagueDate(range.first)
                const last = range && leagueDate(range.last)
                const label = !range ? 'Awaiting schedule' : range.upcoming ? 'Upcoming fixtures' : 'Latest results'
                return (
                  <button
                    key={league.code}
                    disabled={!range}
                    aria-pressed={current === league}
                    title={league.name + ' · ' + label}
                    onClick={(event) => {
                      if (!first || !last) return
                      setFilters({ ...defaults, competition: String(league.id) })
                      setLeagueQuery('')
                      event.currentTarget.closest('details')?.removeAttribute('open')
                      goDate(first, last)
                      if (home) navigate('matches')
                    }}
                  >
                    <Flag code={country.code} />
                    <span>
                      {league.name}
                      <small>{country.name} · {label}{first && last ? ' · ' + cupDates(first, last) : ''}</small>
                    </span>
                  </button>
                )
              })}
            </div>
          </div>
        </details>
      )}
      <div className="league-list">
        <button aria-pressed={!f.competition} onClick={() => match({ competition: '' })}>
          <Trophy size={17} />
          All competitions<small>{dayMatches.length}</small>
        </button>
        {competitions
          .filter((c) => counts.has(c.id) || current === c)
          .map((c) => (
            <button key={c.id} aria-pressed={current === c} onClick={() => match({ competition: String(c.id) })}>
              <Flag code={c.country} competition={c.code} />
              <span>{c.name}</span>
              <small>{counts.get(c.id) || 0}</small>
            </button>
          ))}
      </div>
      {cups.length > 0 && (
        <section className="league-list cups">
          <h3>European cups</h3>
          {cups.map(({ cup, first, last, upcoming }) => (
            <button
              key={cup.code}
              aria-pressed={current === cup && first === from && last === to}
              title={(upcoming ? 'Upcoming fixtures' : 'Latest results') + ' · ' + cup.name}
              onClick={() => {
                setFilters({ ...defaults, competition: String(cup.id) })
                goDate(first, last)
                if (home) navigate('matches')
              }}
            >
              <Flag competition={cup.code} />
              <span>{cup.name.replace(/^UEFA /, '')}</span>
              <small>{cupDates(first, last)}</small>
            </button>
          ))}
        </section>
      )}
      <div className="filter-body">
        <label>
          Country
          <select value={f.country} onChange={(e) => match({ country: e.target.value, competition: '' })}>
            <option value="">All countries</option>
            {countries.map((c) => (
              <option value={c.code} key={c.code}>
                {c.name}
                {c.code === 'LI' ? ' (clubs play in Switzerland)' : c.data_status === 'unsupported' ? ' (no source)' : ''}
              </option>
            ))}
          </select>
        </label>
        <label>
          Competition catalog
          <select value={f.competition} onChange={(e) => match({ competition: e.target.value })}>
            <option value="">All competitions</option>
            {competitions
              .filter((c) => !f.country || c.country === f.country)
              .map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                  {!c.provider ? ' (no source)' : ''}
                </option>
              ))}
          </select>
        </label>
        {favorites && (
          <label>
            Match status
            <select value={f.status} onChange={(e) => match({ status: e.target.value })}>
              <option value="">All matches</option>
              <option value="scheduled">Upcoming</option>
              <option value="final">Finished</option>
            </select>
          </label>
        )}
        {!favorites && (
          <label>
            Min. probability
            <select value={f.minProbability} onChange={(e) => match({ minProbability: e.target.value })}>
              <option value="">No threshold</option>
              {[0.5, 0.6, 0.7].map((x) => (
                <option value={x} key={x}>
                  {percent(x)}
                </option>
              ))}
            </select>
          </label>
        )}
        <label className="check">
          <input
            type="checkbox"
            checked={f.international}
            onChange={(e) => match({ international: e.target.checked })}
          />
          International competitions
        </label>
        <button onClick={() => setSheet('dates')}>
          <CalendarDays />
          Choose dates
        </button>
      </div>
    </>
  )
  const preview = !s.loading && active && (
    <Suspense fallback={<p role="status">Loading analysis…</p>}>
      <Preview
        key={active.id + ':' + version}
        fixture={active}
        {...{ timezone, openFixture }}
        close={() => (wide ? togglePanel(true) : setSheet(null))}
      />
    </Suspense>
  )
  const saved = home && <Saved openFixture={openFixture} />
  const dateLabel = from === today ? 'Today' : from === shiftDay(today, 1) ? 'Tomorrow' : null

  const details = wide && !collapsed
  return (
    <>
      <div className="page-title">
        <div>
          <h2>{home ? 'Overview' : favorites ? 'Strong Favorites' : 'Matches'}</h2>
          <span className="timezone">
            <Clock3 />
            {timezone}
          </span>
        </div>
        <div className="actions">
          {import.meta.env.VITE_DEMO_MODE !== 'true' && <button
            className="refresh"
            title="Update from providers"
            disabled={busy}
            onClick={() => startRefresh(current?.id)}
          >
            <RefreshCw />
            <span>{busy ? 'Updating…' : 'Refresh data'}</span>
          </button>}
          <button
            className="primary"
            onClick={() => {
              sessionStorage.setItem('expresser-ticket-day', JSON.stringify({ from, to }))
              navigate('tickets')
            }}
          >
            Build accumulator
          </button>
        </div>
      </div>
      {home && <Dashboard timezone={timezone} version={version} />}
      <div className={'centre' + (details ? '' : ' expanded')}>
        <aside className="rail">
          {wide && <section className="panel league-filter">{filters}</section>}
          {wide && (
            <div className="data-note">
              <strong>
                {rows.some((x) => x.data_status === 'stale') ? 'Some data is stale' : 'Schedule data'}
              </strong>
              <p>{import.meta.env.VITE_DEMO_MODE === 'true' ? 'Fictional fixtures and results'
                : lastUpdated ? 'Oldest update ' + utc(lastUpdated, timezone) : 'Freshness unknown'}</p>
              <button className="link" onClick={() => navigate('settings')}>
                Data sources
              </button>
            </div>
          )}
        </aside>
        <div className="feed">
          <section className="panel tools">
            <div className="date-nav">
              <button className="icon" aria-label="Previous day" onClick={() => goDate(shiftDay(from, -1))}>
                <ChevronLeft />
              </button>
              <button className="date-title" title="Choose dates" onClick={() => setSheet('dates')}>
                <CalendarDays />
                <span className="full-date">
                  {from === to
                    ? (dateLabel ? dateLabel + ', ' : '') + shortDate(from)
                    : shortDate(from) + ' / ' + shortDate(to)}
                </span>
                <span className="short-date">
                  {from === to
                    ? shortDate(from).split(' ').slice(0, 2).join(' ')
                    : from.slice(5).split('-').reverse().join('.') + ' / ' + to.slice(5).split('-').reverse().join('.')}
                </span>
                <ChevronDown />
              </button>
              <button className="icon" aria-label="Next day" onClick={() => goDate(shiftDay(to, 1))}>
                <ChevronRight />
              </button>
              <button className="today" onClick={() => goDate(today)}>
                Today
              </button>
            </div>
            <div className="days">
              {[-3, -2, -1, 0, 1, 2, 3].map((offset) => {
                const iso = shiftDay(from, offset)
                return (
                  <button
                    key={iso}
                    title={shortDate(iso)}
                    aria-pressed={iso >= from && iso <= to}
                    onClick={() => goDate(iso)}
                  >
                    <span>{weekday.format(new Date(iso + 'T12:00'))}</span>
                    <strong>{Number(iso.slice(-2))}</strong>
                  </button>
                )
              })}
            </div>
            <div className="search-row">
              <label className="search-box">
                <Search />
                <input
                  aria-label="Search"
                  type="search"
                  value={f.search}
                  onChange={(e) => match({ search: e.target.value })}
                  placeholder="Team or competition"
                />
              </label>
              <select aria-label="Sort" value={sort} onChange={(e) => setSort(e.target.value)}>
                <option value="time">Kickoff</option>
                <option value="probability">Probability</option>
                {!favorites && <option value="reliability">Model reliability</option>}
                <option value="quality">Data quality</option>
                <option value="competition">Competition</option>
              </select>
              {!wide && (
                <button className="icon" aria-label="Filters" onClick={() => setSheet('filters')}>
                  <ListFilter />
                  {filterCount || ''}
                </button>
              )}
            </div>
            {favorites ? (
              <>
                <div className="favorite-period">
                  <button className="link" onClick={() => setSheet('dates')}>
                    <CalendarDays /> Choose dates
                  </button>
                  <button className="link" onClick={() => goDate(today, shiftDay(today, 6))}>
                    Next 7 days
                  </button>
                </div>
                <FavoriteControls
                  {...{ from, to, timezone }}
                  rows={shown.flatMap(([, group]) => group)}
                  market={f.market}
                  loading={s.loading}
                  threshold={s.winPercent}
                  apply={(value) => {
                    s.setWinPercent(value)
                    setClosed([])
                  }}
                />
              </>
            ) : (
              <button className="link week-search" onClick={() => setSheet('club')}>
                <Search size={16} /> Club search · next 7 days
              </button>
            )}
          </section>
          <div className="status-line">
            {favorites ? (
              <div role="group" aria-label="Forecast type">
                {([['', 'All'], ['win', 'Win ≥ ' + s.winPercent + '%'], ['double', 'Double chance ≥ 90%']] as const).map(([key, label]) => (
                  <button key={key} aria-pressed={key === (f.market || '')} onClick={() => match({ market: key })}>
                    {label}
                  </button>
                ))}
              </div>
            ) : (
              <div role="group" aria-label="Match status">
                {[
                  ['', 'All'],
                  ['scheduled', 'Upcoming'],
                  ['final', 'Finished'],
                ].map(([key, label]) => (
                  <button key={key} aria-pressed={key === f.status} onClick={() => match({ status: key })}>
                    {label}
                  </button>
                ))}
              </div>
            )}
            <small aria-live="polite">
              {s.loading
                ? '…'
                : home && visibleRows.length < rows.length
                  ? 'Showing ' + visibleRows.length + ' of ' + rows.length
                  : rows.length}
            </small>
            {wide && collapsed && active && (
              <button
                className="icon"
                title="Show overview"
                aria-label="Show overview"
                onClick={() => togglePanel(false)}
              >
                <PanelsTopLeft />
              </button>
            )}
          </div>
          {!!filterCount && (
            <div className="filter-note">
              <span>
                {[
                  current?.name,
                  favorites && f.status ? (f.status === 'scheduled' ? 'Upcoming' : 'Finished') : '',
                  countries.find((c) => c.code === f.country)?.name,
                  f.minProbability ? 'from ' + percent(Number(f.minProbability)) : '',
                  !f.international ? 'Domestic only' : '',
                ]
                  .filter(Boolean)
                  .join(', ') || 'Filters applied'}
              </span>
              <button className="link" onClick={reset}>
                Reset
              </button>
            </div>
          )}
          {s.loading ? (
            <div className="panel empty" role="status">
              Loading matches…
              <div className="skeleton" />
            </div>
          ) : s.error ? (
            <div className="panel empty" role="alert">
              {s.error}
              <button onClick={s.retry}>Retry</button>
            </div>
          ) : !rows.length ? (
            <div className="panel empty">
              <h3>{favorites ? 'No matching favorites' : fixtures.length ? 'No results' : 'No matches on these dates'}</h3>
              <p>
                {current && !current.provider
                  ? 'No provider configured for this competition.'
                  : 'Try another date range or adjust the filters.'}
              </p>
              <button onClick={filterCount || f.market ? reset : () => setSheet('dates')}>
                {filterCount || f.market ? 'Clear filters' : 'Choose dates'}
              </button>
            </div>
          ) : (
            shown.map(([key, group]) => {
              const row = group[0]
              const country = countries.find((c) => c.code === row.country)
              const day = key.split('/')[0]
              const date = from === to
                ? country?.name
                : favorites && from.slice(0, 4) === to.slice(0, 4)
                  ? cupDates(day, day)
                  : shortDate(day)
              return (
                <section className="panel league" key={key}>
                  <button
                    className="group-head"
                    aria-expanded={!closed.includes(key)}
                    onClick={() => setClosed(closed.includes(key) ? closed.filter((k) => k !== key) : [...closed, key])}
                  >
                    <Flag code={row.country} competition={row.competition_code} />
                    <strong>{row.competition_name}</strong>
                    <small>{date}</small>
                    <ChevronDown />
                  </button>
                  {!closed.includes(key) &&
                    (home ? group.slice(0, 4) : group).map((r) => (
                      <MatchCard
                        key={r.id}
                        fixture={r}
                        active={details && r.id === active?.id}
                        onSelect={choose}
                        {...{ timezone, openFixture }}
                      />
                    ))}
                </section>
              )
            })
          )}
          {home && (
            <>
              <button className="all-matches" onClick={() => navigate('matches')}>
                All matches in period ({rows.length})
              </button>
              <section className="panel saved">
                <h3>Up next</h3>
                {nextError ? (
                  <p>Schedule unavailable.</p>
                ) : !next ? (
                  <p>Loading fixtures…</p>
                ) : !next.length ? (
                  <p>No fixtures found in the next two weeks.</p>
                ) : (
                  next.map((r) => (
                    <button className="saved-row" key={r.id} onClick={() => openFixture(r.id)}>
                      <span>
                        <TeamPair home={r.home_team} away={r.away_team} />
                      </span>
                      <small>{matchTime(r.kickoff_utc, r.match_date, r.schedule_precision, timezone)}</small>
                    </button>
                  ))
                )}
              </section>
            </>
          )}
          {!details && saved}
        </div>
        {details && (
          <aside className="context" ref={context}>
            {preview}
            {saved}
          </aside>
        )}
      </div>
      {sheet === 'match' && (
        <Sheet title="Match overview" close={() => setSheet(null)}>
          {preview}
        </Sheet>
      )}
      {sheet === 'club' && (
        <Sheet title="Club fixtures over 7 days" close={() => setSheet(null)}>
          <ClubSearch
            {...{ today, timezone }}
            openFixture={(id) => {
              setSheet(null)
              openFixture(id)
            }}
          />
        </Sheet>
      )}
      {sheet === 'filters' && (
        <Sheet title="Filters" close={() => setSheet(null)}>
          <div className="league-filter">{filters}</div>
          <button className="primary" onClick={() => setSheet(null)}>
            Show matches ({rows.length})
          </button>
        </Sheet>
      )}
      {sheet === 'dates' && (
        <Sheet title="Choose dates" close={() => setSheet(null)}>
          <form
            className="date-form"
            onSubmit={(e) => {
              e.preventDefault()
              const data = new FormData(e.currentTarget)
              goDate(String(data.get('from')), String(data.get('to') || data.get('from')))
            }}
          >
            <label>
              From
              <input type="date" min="0002-01-01" max="9998-12-31" required name="from" defaultValue={from} />
            </label>
            <label>
              To (optional)
              <input type="date" min="0002-01-01" max="9998-12-31" name="to" defaultValue={to === from ? '' : to} />
            </label>
            <p className="hint">Leave the end date blank for one day. Select up to 60 days.</p>
            <div className="actions">
              <button type="button" onClick={() => goDate(today)}>
                Today
              </button>
              <button type="button" onClick={() => goDate(shiftDay(today, 1))}>
                Tomorrow
              </button>
              <button type="submit" className="primary">
                Apply
              </button>
            </div>
          </form>
        </Sheet>
      )}
    </>
  )
}
