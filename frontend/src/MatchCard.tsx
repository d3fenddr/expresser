import { ChartNoAxesColumn, Earth, Trophy } from 'lucide-react'
import { createContext, memo, useContext, useState } from 'react'
import { kickoff, percent } from './api'
import { clubName, monogram } from './clubNames'
import type { Fixture } from './shared'
import darkCrests from './localCrests'

const flags = import.meta.glob<string>(
  '/node_modules/flag-icons/flags/4x3/{ad,al,am,at,az,ba,be,bg,by,ch,cy,cz,de,dk,ee,es,fi,fo,fr,gb-eng,gb-nir,gb-sct,gb-wls,ge,gi,gr,hr,hu,ie,il,is,it,kz,lt,lu,lv,md,me,mk,mt,nl,no,pl,pt,ro,rs,ru,sa,se,si,sk,sm,tr,ua,xk}.svg',
  { eager: true, query: '?url', import: 'default' },
)
const cupIcons: Record<string, string> = {
  'uefa.cl': 'uefa.champions',
  'uefa.el': 'uefa.europa',
  'uefa.ecl': 'uefa.europa.conf',
}
export function Flag({ code, competition }: { code?: string; competition?: string }) {
  if (competition && cupIcons[competition]) return <Trophy size={18} aria-hidden="true" />
  const local: Record<string, string> = { ENG: 'gb-eng', SCO: 'gb-sct', WAL: 'gb-wls', NIR: 'gb-nir' }
  const key = code && (local[code] || code.toLowerCase())
  const src = flags['/node_modules/flag-icons/flags/4x3/' + key + '.svg']
  return src ? <img loading="lazy" className="flag" src={src} alt="" width="20" height="15" /> : <Earth size={18} aria-hidden="true" />
}

const statuses: Record<string, string> = {
  scheduled: 'Scheduled',
  final: 'Full time',
  postponed: 'Postponed',
  cancelled: 'Cancelled',
  abandoned: 'Abandoned',
  suspended: 'Suspended',
  live: 'Live',
  in_progress: 'Live',
}
export function statusName(f: Fixture) {
  if (f.data_status === 'conflict') return 'Result disputed'
  if (f.status === 'live' && f.result_detail?.period === 'half_time' && f.data_status !== 'stale') return 'Half-time'
  if (f.status === 'final' && f.result_detail?.period === 'penalties') return 'Finished on penalties'
  if (f.status === 'final' && f.result_detail?.period === 'extra_time') return 'After extra time'
  if ((f.status === 'live' || f.status === 'in_progress') && f.data_status === 'stale') return 'Last reported'
  if (f.result_pending ?? (f.status === 'scheduled' && !!f.kickoff_utc && Date.parse(f.kickoff_utc) < Date.now())) return 'Result pending'
  return statuses[f.status || ''] || 'Unknown status'
}
export function canAdd(f: Fixture) {
  return (
    f.status === 'scheduled' &&
    f.schedule_precision !== 'date_only' &&
    !!f.kickoff_utc &&
    Date.parse(f.kickoff_utc) > Date.now()
  )
}
export function score(f: Fixture) {
  if (f.result_detail?.display_score) return f.result_detail.display_score.join(' : ')
  return f.home_goals != null && f.away_goals != null ? f.home_goals + ' : ' + f.away_goals : null
}
export const CrestIds = createContext<{ crests: Record<string, string>; dark: boolean }>({ crests: {}, dark: false })
export function Crest({ name = '', size = 20 }: { name?: string; size?: number }) {
  const { crests, dark } = useContext(CrestIds)
  const id = crests[name]?.replace(/^espn:/, '').replace(':', '/')
  const [failed, setFailed] = useState('')
  const normal = '/crests/' + id + '.png'
  if (import.meta.env.VITE_LOCAL_CRESTS === 'true' && id && failed !== normal && /^(?:scores\/)?[0-9]{1,16}$/.test(id)) {
    const alt = dark && darkCrests['./crests-dark/' + id + '.png']
    const src = alt && failed !== alt ? alt : normal
    return <img className="crest" src={src} width={size} height={size} alt=""
      style={dark && id === 'scores/13803' ? { filter: 'brightness(0) invert(1)' } : undefined}
      loading="lazy" onError={() => setFailed(src)} />
  }
  const code = clubName(name)
  let hash = 0
  for (const letter of code) hash = (hash * 31 + letter.charCodeAt(0)) >>> 0
  return (
    <span className="club-badge" aria-hidden="true" style={{
      width: size, height: size, fontSize: Math.max(9, size * .36),
      backgroundColor: 'hsl(' + (hash % 360) + ' 68% 79%)',
    }}>{monogram(name)}</span>
  )
}

export function TeamPair({ home, away }: { home?: string; away?: string }) {
  return (
    <>
      <Crest name={home} size={17} /> {clubName(home) || 'Home'} / <Crest name={away} size={17} />{' '}
      {clubName(away) || 'Away'}
    </>
  )
}
export type MatchActions = { openFixture: (id: number) => void }
const decimal = new Intl.NumberFormat('en-GB', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
export const decimalOdd = (value: number) => decimal.format(value)

const marketStates: Record<string, string> = {
  disabled: 'Market data disabled', closed: 'Pre-match prices closed', not_covered: 'Market not covered by this feed',
  stale: 'Odds stale', not_yet_available: 'Odds not yet available', provider_unavailable: 'Odds provider unavailable',
}

function MatchOdds({ fixture }: { fixture: Fixture }) {
  const odds = fixture.odds
  if (!odds) return <small className="odds-absent">{marketStates[fixture.odds_status ?? ''] ?? 'Market data unavailable'}</small>
  if (!['P1', 'X', 'P2'].some(key => odds.prices[key])) {
    return <small className="odds-absent" title={`${odds.provider} · ${odds.source}`}>Other bookmaker markets available</small>
  }
  return (
    <span className="match-odds" title={odds ? odds.provider + ' · ' + odds.source : 'Odds unavailable'}>
      {(
        [
          ['P1', 'Home'],
          ['X', 'Draw'],
          ['P2', 'Away'],
        ] as const
      ).map(([key, label]) => (
        <span key={key}>
          <small>{label}</small>
          <b>{odds?.prices[key] ? decimalOdd(odds.prices[key]) : '–'}</b>
        </span>
      ))}
    </span>
  )
}
function FavoriteOdds({ pick }: { pick: NonNullable<Fixture['favorite']> }) {
  const label = { P1: 'Home', P2: 'Away', '1X': '1X', X2: 'X2' }[pick.key]
  const kind = pick.key.startsWith('P') ? 'Win' : 'Double chance'
  return (
    <span className="favorite-odds">
      <small>{kind}{pick.source === 'hybrid' ? ' · hybrid' : ''}</small>
      <strong>{label} · {percent(pick.probability)}</strong>
      {(pick.price || pick.source === 'odds') && (
        <small>
          {pick.source === 'odds' ? 'Market' : 'Odds'}
          {pick.price ? ' ' + decimalOdd(pick.price) : ''}
        </small>
      )}
    </span>
  )
}

type RowProps = {
  openFixture: MatchActions['openFixture']
  fixture: Fixture
  timezone: string
  active: boolean
  onSelect: (fixture: Fixture) => void
}
export const MatchCard = memo(function MatchCard({ fixture: f, timezone, active, onSelect, openFixture }: RowProps) {
  const time = kickoff(f.kickoff_utc, f.schedule_precision, timezone)
  const home = clubName(f.home_team) || 'Home'
  const away = clubName(f.away_team) || 'Away'
  const teams = home + ' and ' + away
  const favoriteHome = f.favorite?.key === 'P1' || f.favorite?.key === '1X'
  return (
    <article className={'match-card' + (active ? ' selected' : '')}>
      <button className="match-select" onClick={() => onSelect(f)} aria-pressed={active} title={statusName(f)}>
        <span className="row-time">
          {time ? <time dateTime={f.kickoff_utc}>{time}</time> : <>Time TBC</>}
          {f.favorite && score(f) && <small title="Full time">{score(f)}</small>}
        </span>
        <span className="pair">
          <span className={favoriteHome ? 'favored-team' : undefined}>
            <Crest name={f.home_team} />
            {home}
          </span>
          <span className={f.favorite && !favoriteHome ? 'favored-team' : undefined}>
            <Crest name={f.away_team} />
            {away}
          </span>
        </span>
        {f.favorite ? (
          <FavoriteOdds pick={f.favorite} />
        ) : score(f) ? (
          <strong className="score">
            {score(f)}
            {f.status === 'live' && <small>{statusName(f)}</small>}
          </strong>
        ) : f.status !== 'scheduled' || statusName(f) === 'Result pending' ? (
          <small>{statusName(f)}</small>
        ) : (
          <MatchOdds fixture={f} />
        )}
      </button>
      <button
        className="icon analyze"
        title="Compare teams"
        aria-label={'Compare teams, ' + teams}
        onClick={() => openFixture(f.id)}
      >
        <ChartNoAxesColumn />
        <span className="visually-hidden">Compare</span>
      </button>
    </article>
  )
})
