import { useEffect, useState } from 'react'
import { Check, Copy } from 'lucide-react'
import { matchTime, percent } from './api'
import { clubName } from './clubNames'
import { decimalOdd } from './MatchCard'
import type { Fixture } from './shared'

const storageKey = 'favorites-win-percent'

export function storedWinPercent() {
  const value = Number(localStorage.getItem(storageKey))
  return value >= 1 && value <= 100 ? value : 80
}

type Props = {
  rows: Fixture[]
  from: string
  to: string
  timezone: string
  market?: string
  threshold: number
  loading: boolean
  apply: (value: number) => void
}

function formatList({ from, to, timezone, rows, threshold, market }: Props) {
  const day = (iso: string) => iso.split('-').reverse().join('.')
  const dates = from === to ? day(from) : day(from) + ' — ' + day(to)
  const lines = rows.map((row) => {
    const pick = row.favorite!
    const home = clubName(row.home_team)
    const away = clubName(row.away_team)
    const team = pick.key === 'P1' || pick.key === '1X' ? home : away
    const label = { P1: 'Home Win', P2: 'Away Win', '1X': 'Double chance 1X', X2: 'Double chance X2' }[pick.key]
    return [
      matchTime(row.kickoff_utc, row.match_date, row.schedule_precision, timezone),
      row.competition_name,
      home + ' — ' + away,
      label + ' (' + team + ')',
      percent(pick.probability) + (pick.source === 'odds' ? ' market only' : pick.source === 'hybrid' ? ' market-informed' : ''),
      pick.price ? 'Odds ' + decimalOdd(pick.price) : '',
      row.status === 'final' ? 'Full time' : '',
    ].filter(Boolean).join(' | ')
  })
  const criteria = [
    market !== 'double' && 'Win from ' + threshold + '%',
    market !== 'win' && 'Double chance from 90%',
    'Matches ' + rows.length,
  ].filter(Boolean)
  return [
    (import.meta.env.VITE_DEMO_MODE === 'true' ? 'Demo Mode · Synthetic selections · ' : '') +
      'Strong Favorites · ' + dates + ' · ' + timezone,
    criteria.join(' · '),
    ...lines,
  ].join('\n')
}

export function FavoriteControls(props: Props) {
  const { threshold, apply, rows, loading } = props
  const [input, setInput] = useState(String(threshold))
  const [copied, setCopied] = useState(false)
  const [manual, setManual] = useState('')
  useEffect(() => {
    setManual('')
    setCopied(false)
  }, [props.from, props.to, props.market, loading])
  const dirty = input === '' || Number(input) !== threshold
  useEffect(() => {
    if (!copied) return
    const timer = window.setTimeout(() => setCopied(false), 2200)
    return () => window.clearTimeout(timer)
  }, [copied])
  async function copy() {
    const text = formatList(props)
    try {
      await navigator.clipboard.writeText(text)
      setCopied(true)
      setManual('')
    } catch {
      setManual(text)
    }
  }
  return (
    <div className="favorite-controls">
      <form onSubmit={(event) => {
        event.preventDefault()
        localStorage.setItem(storageKey, input)
        apply(Number(input))
        setManual('')
        setCopied(false)
      }}>
        <label>
          Win from
          <input
            aria-label="Minimum win probability as a percentage"
            type="number" min="1" max="100" step="0.1" required
            inputMode="decimal" value={input} onChange={(e) => setInput(e.target.value)}
          />
          %
        </label>
        <button disabled={!dirty}>Apply</button>
      </form>
      <button
        type="button" onClick={copy} disabled={dirty || loading || !rows.length}
        title="Copy all filtered matches in this period"
      >
        {copied ? <Check /> : <Copy />}
        <span aria-live="polite">{copied ? 'Copied' : 'Copy all'} ({rows.length})</span>
      </button>
      {manual && (
        <label className="manual-copy">
          Clipboard access denied. Copy the selected text manually.
          <textarea readOnly autoFocus onFocus={(e) => e.target.select()} value={manual} rows={5} />
        </label>
      )}
    </div>
  )
}
