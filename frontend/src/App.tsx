import { lazy, Suspense, useCallback, useEffect, useMemo, useState } from 'react'
import {
  CalendarDays,
  ChartSpline,
  House,
  Layers,
  TrendingUp,
  Settings as SettingsIcon,
  X,
} from 'lucide-react'
import { api, browserTimezone, dateInZone, items, type RecordValue } from './api'
import { MatchCentre, useSchedule } from './MatchCentre'
import { CrestIds } from './MatchCard'
import { Performance } from './Performance'
import { ThemeControl, type Theme } from './ThemeControl'
import {
  readRecent,
  type Page,
  type Preferences,
  type Competition,
  type Country,
  type Provider,
} from './shared'

const Analysis = lazy(() => import('./Analysis').then((m) => ({ default: m.Analysis })))
const Tickets = lazy(() => import('./Tickets').then((m) => ({ default: m.Tickets })))
const Models = lazy(() => import('./Models').then((m) => ({ default: m.Models })))
const Settings = lazy(() => import('./Settings').then((m) => ({ default: m.Settings })))

const pages = [
  ['overview', 'Overview', House],
  ['matches', 'Matches', CalendarDays],
  ['favorites', 'Strong Favorites', TrendingUp],
  ['tickets', 'Accumulator', Layers],
  ['models', 'Performance', ChartSpline],
  ['settings', 'Settings', SettingsIcon],
] as const

function currentPage(): Page {
  const hash = location.hash.slice(1).split('/')[0]
  return hash === 'analysis' || hash === 'models' ? hash : (pages.find(([key]) => hash === key)?.[0] ?? 'overview')
}
const refreshNames: Record<string, string> = {
  pending: 'Queued',
  running: 'Loading matches',
  completed: 'Update complete',
  error: 'Update failed',
  cancelled: 'Update cancelled',
  cancelling: 'Cancelling update',
}
export default function App() {
  const [page, setPage] = useState(currentPage)
  const [theme, setTheme] = useState<Theme>(() =>
    localStorage.getItem('expresser-theme') === 'dark'
      ? 'dark'
      : localStorage.getItem('expresser-theme') === 'light'
        ? 'light'
        : localStorage.getItem('expresser-theme') === 'system' ? 'system' : 'dark',
  )
  const [prefs, setPrefs] = useState<Preferences | null>(null)
  const [version, reload] = useState(0)
  const [selectedFixture, setSelectedFixture] = useState(
    () => Number(sessionStorage.getItem('expresser-fixture')) || null,
  )
  const [competitions, setCompetitions] = useState<Competition[]>([])
  const [countries, setCountries] = useState<Country[]>([])
  const [providers, setProviders] = useState<Provider[]>([])
  const [crests, setCrests] = useState<Record<string, string>>({})
  const [dark, setDark] = useState(() => document.documentElement.dataset.theme === 'dark')
  const crestContext = useMemo(() => ({ crests, dark }), [crests, dark])
  const [error, setError] = useState('')
  const [message, notify] = useState('')
  const [loadError, setLoadError] = useState(false)
  const setMessage = useCallback((value: string) => {
    setError('')
    notify(value)
  }, [])
  const [busy, setBusy] = useState(false)
  const [automatic, setAutomatic] = useState(() => localStorage.getItem('auto-schedule') === 'on')
  const [refresh, setRefresh] = useState<RecordValue | null>(null)
  const timezone = prefs?.timezone || browserTimezone()

  const showError = useCallback((cause: unknown) => {
    notify('')
    setLoadError(false)
    setError(cause instanceof Error ? cause.message : 'Unknown error')
  }, [])
  const refreshData = useCallback(() => {
    setError('')
    reload((v) => v + 1)
  }, [])
  const favorites = page === 'favorites'
  const isCentre = page === 'overview' || page === 'matches' || favorites
  const regular = useSchedule(timezone, version, isCentre && !favorites)
  const favoritesSchedule = useSchedule(timezone, version, favorites, true)
  const schedule = favorites ? favoritesSchedule : regular
  const parent = sessionStorage.getItem('analysis-parent')
  const analysisParent = parent === 'favorites' || parent === 'tickets' ? parent : 'matches'

  useEffect(() => {
    let active = true
    const load = <T,>(url: string, apply: (v: T) => void) =>
      api<T>(url)
        .then((v) => {
          if (active) apply(v)
        })
        .catch((e) => {
          if (active) {
            showError(e)
            setLoadError(true)
          }
        })
    load<Preferences>('/settings', (v) => {
      dateInZone(v.timezone)
      setPrefs(v)
    })
    load('/competitions?eligible=true', (v) => setCompetitions(items(v)))
    load('/countries', (v) => setCountries(items(v)))
    if (import.meta.env.VITE_DEMO_MODE !== 'true') load('/providers', (v) => setProviders(items(v)))
    if (import.meta.env.VITE_LOCAL_CRESTS === 'true') api<Record<string, string>>('/team-crests')
      .then((v) => {
        if (active) setCrests(v)
      })
      .catch(() => {
        /* Keep initials when the crest catalog is unavailable. */
      })
    return () => {
      active = false
    }
  }, [showError, version])

  useEffect(() => {
    const media = matchMedia('(prefers-color-scheme: dark)')
    const update = () => {
      document.documentElement.dataset.theme = theme === 'system' ? (media.matches ? 'dark' : 'light') : theme
      setDark(document.documentElement.dataset.theme === 'dark')
    }
    update()
    media.addEventListener('change', update)
    localStorage.setItem('expresser-theme', theme)
    return () => media.removeEventListener('change', update)
  }, [theme])

  useEffect(() => {
    const follow = () => {
      setPage(currentPage())
      setError('')
      setMessage('')
    }
    window.addEventListener('hashchange', follow)
    return () => window.removeEventListener('hashchange', follow)
  }, [])
  useEffect(() => {
    if (!isCentre) {
      window.scrollTo(0, 0)
      return
    }
    if (schedule.loading) return
    const key = 'scroll-' + page
    const frame = requestAnimationFrame(() => {
      window.scrollTo(0, Number(sessionStorage.getItem(key)) || 0)
      window.addEventListener('scroll', remember)
    })
    function remember() {
      sessionStorage.setItem(key, String(window.scrollY))
    }
    return () => {
      cancelAnimationFrame(frame)
      window.removeEventListener('scroll', remember)
    }
  }, [page, isCentre, schedule.loading])

  const navigate = useCallback((next: Page) => {
    if (page === next) return
    if (isCentre) sessionStorage.setItem('scroll-' + page, String(window.scrollY))
    location.hash = next
  }, [page, isCentre])
  const openFixture = useCallback((id: number) => {
    sessionStorage.setItem('analysis-parent', page === 'tickets' ? 'tickets' : favorites ? 'favorites' : 'matches')
    setSelectedFixture(id)
    sessionStorage.setItem('expresser-fixture', String(id))
    const recent = readRecent()
    sessionStorage.setItem('expresser-recent', JSON.stringify([id, ...recent.filter((x) => x !== id)].slice(0, 3)))
    navigate('analysis')
  }, [page, favorites, navigate])
  const steps = items<RecordValue>((refresh?.progress as RecordValue | undefined)?.steps)
  const calendarPages = (refresh?.progress as RecordValue | undefined)?.calendar_pages
  const skipped = steps.filter((step) => step.status === 'skipped').length
  const failures = steps.filter((step) => step.status === 'error').length
  const processed = steps.reduce((n, step) => n + Number(step.created || 0) + Number(step.updated || 0), 0)
  const issues = steps.reduce((n, step) => n + Number(step.conflicts || 0) + Number(step.skipped || 0), 0)
  const refreshing = !!refresh?.run_id && !['completed', 'error', 'cancelled'].includes(String(refresh.status))
  useEffect(() => {
    if (import.meta.env.VITE_DEMO_MODE === 'true') return
    localStorage.setItem('auto-schedule', automatic ? 'on' : 'off')
    if ((!isCentre && page !== 'tickets') || refreshing || busy || !providers.some((v) => v.name === 'ESPN')) return
    let active = true
    async function checkSchedule() {
      if (document.hidden) return
      try {
        const state = await api<{ run_id: number | null; due: number[] }>('/refresh/state')
        if (!active) return
        if (state.run_id) {
          setRefresh({ run_id: state.run_id, status: 'running' })
        } else if (
          automatic &&
          state.due.length &&
          Date.now() - Number(localStorage.getItem('last-auto-sync')) > 900000
        ) {
          localStorage.setItem('last-auto-sync', String(Date.now()))
          const run = await api<RecordValue>('/refresh', {
            method: 'POST',
            body: JSON.stringify({ competition_ids: state.due, force: true }),
          })
          if (active) setRefresh(run)
        }
      } catch (e) {
        if (active) showError(e)
      }
    }
    void checkSchedule()
    const timer = window.setInterval(checkSchedule, 60000)
    document.addEventListener('visibilitychange', checkSchedule)
    return () => {
      active = false
      clearInterval(timer)
      document.removeEventListener('visibilitychange', checkSchedule)
    }
  }, [automatic, isCentre, page, refreshing, busy, providers, showError])
  useEffect(() => {
    if (!refreshing) return
    let active = true
    const timer = window.setTimeout(() => {
      api<RecordValue>('/refresh/' + refresh?.run_id)
        .then((run) => {
          if (!active) return
          setRefresh(run)
          if (['completed', 'cancelled', 'error'].includes(String(run.status))) refreshData()
        })
        .catch((e) => {
          if (active) {
            showError(e)
            setRefresh(null)
          }
        })
    }, 2000)
    return () => {
      active = false
      clearTimeout(timer)
    }
  }, [refresh, refreshing, refreshData, showError])
  async function startRefresh(id?: number) {
    setBusy(true)
    setError('')
    setMessage('')
    try {
      setRefresh(
        await api<RecordValue>('/refresh', {
          method: 'POST',
          body: JSON.stringify({ competition_ids: id ? [id] : undefined, force: true }),
        }),
      )
    } catch (e) {
      showError(e)
    } finally {
      setBusy(false)
    }
  }
  async function cancelRefresh() {
    try {
      setRefresh(await api<RecordValue>('/refresh/' + refresh?.run_id + '/cancel', { method: 'POST' }))
    } catch (e) {
      showError(e)
    }
  }
  const refreshProps = { startRefresh, busy: busy || refreshing }
  return (
    <CrestIds.Provider value={crestContext}>
      <div className="shell">
        <a
          href="#content"
          className="skip"
          onClick={(e) => {
            e.preventDefault()
            document.getElementById('content')?.focus()
          }}
        >
          Skip to content
        </a>
        <header className="topbar">
          <div className="container mast">
            <h1>
              <button className="brand" onClick={() => navigate('overview')}>
                <img src="/mark.svg" width="30" height="30" alt="" />
                Expresser
              </button>
            </h1>
            <nav className="sidebar" aria-label="Main navigation">
              {pages.map(([key, label, Icon]) => {
                const current = key === page || (page === 'analysis' && key === analysisParent)
                return (
                  <button
                    key={key}
                    className={key + '-nav'}
                    aria-current={current ? 'page' : undefined}
                    title={label}
                    onClick={() => navigate(key)}
                  >
                    <Icon size={19} />
                    <span>{label}</span>
                    {key === 'models' && <small>Models</small>}
                    {key === 'tickets' && <small>Builder</small>}
                  </button>
                )
              })}
            </nav>
            <div className="top-status">
              <ThemeControl theme={theme} setTheme={setTheme} />
            </div>
          </div>
        </header>
        <main id="content" tabIndex={-1} className={'container page-' + page}>
          {import.meta.env.VITE_DEMO_MODE === 'true' && (
            <aside className="demo-notice" aria-label="About the demo">
              <strong>Demo Mode</strong>
              <span>Explore fictional fixtures, sample forecasts and illustrative performance figures.</span>
            </aside>
          )}
          {(error || message) && (
            <div className={'notice feedback ' + (error ? 'error' : '')} role={error ? 'alert' : 'status'}>
              <span>{error || message}</span>
              {error && loadError && <button onClick={refreshData}>Retry</button>}
              <button
                aria-label="Dismiss message"
                onClick={() => {
                  setError('')
                  setMessage('')
                }}
              >
                <X />
              </button>
            </div>
          )}
          {refresh && (
            <div role="status" className="notice feedback">
              <span>
                {refreshNames[String(refresh.status)] || 'Updating'} {String(refresh.error || '')}
                {refreshing && Array.isArray(calendarPages) && <span> · 365Scores calendar {calendarPages.join(' / ')}</span>}
                {steps.length > 0 && (
                  <>
                    {' '}
                    · Competitions processed {steps.length} · Matches updated {processed}
                  </>
                )}
                {issues > 0 && <> · Records to review {issues}</>}
                {skipped + failures > 0 && (
                  <>
                    . Skipped {skipped}. Errors {failures}. Check competition coverage in Settings.
                  </>
                )}
              </span>
              {refreshing ? (
                <button disabled={refresh.status === 'cancelling'} onClick={cancelRefresh}>
                  Cancel
                </button>
              ) : (
                <button onClick={() => setRefresh(null)}>Close</button>
              )}
            </div>
          )}
          {isCentre && (
            <MatchCentre
              {...{
                schedule,
                competitions,
                countries,
                timezone,
                openFixture,
                navigate,
                version,
                ...refreshProps,
              }}
              key={favorites ? 'favorites' : 'regular'}
              home={page === 'overview'}
              favorites={favorites}
            />
          )}
          <Suspense fallback={<p role="status">Loading…</p>}>
            {page === 'analysis' && (
              <Analysis
                key={selectedFixture + ':' + version}
                fixtureId={selectedFixture}
                timezone={timezone}
                fromTicket={analysisParent === 'tickets'} onBack={() => navigate(analysisParent)}
              />
            )}
            {page === 'tickets' && (prefs || loadError) && <Tickets {...{ competitions, countries, showError }} timezone={timezone} onCompare={openFixture} />}
            {page === 'models' && (import.meta.env.VITE_DEMO_MODE === 'true' ? (
              <>
                <h2>Model performance</h2>
                <Performance />
              </>
            ) : <Models {...{ timezone, showError, setMessage }} onModelChange={refreshData} />)}
            {page === 'settings' && (
              <Settings
                {...{
                  prefs,
                  setPrefs,
                  automatic,
                  setAutomatic,
                  theme,
                  setTheme,
                  providers,
                  competitions,
                  showError,
                  setMessage,
                  navigate,
                  ...refreshProps,
                }}
              />
            )}
          </Suspense>
        </main>
      </div>
    </CrestIds.Provider>
  )
}
