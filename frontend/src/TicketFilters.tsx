import { useState } from 'react'
import { dateInZone, shiftDay } from './api'

type Competition = { id: number; name: string; country?: string; type?: string }
const demo = import.meta.env.VITE_DEMO_MODE === 'true'
const presetKey = demo ? 'expresser-demo-presets' : 'expresser-presets'
export type TicketFilterState = {
  start_date: string
  end_date: string
  timezone: string
  include_countries: string[]
  include_competitions: number[]
  exclude_competitions: number[]
  include_international: boolean
  domestic_top_only: boolean
  allowed_market_families: string[]
  allowed_market_keys: string[]
  min_probability: number
  max_probability: number | null
  family_min_probability: Record<string, number>
  line_min_probability: Record<string, number>
  min_legs: number
  max_legs: number
  max_per_competition: number
  max_per_day: number
  reliable_data_only: boolean
  include_exploratory: boolean
  variant: string
}

const marketGroups: [string, string, number[]][] = [
  ['P1', 'Home win', []],
  ['P2', 'Away win', []],
  ['1X', '1X', []],
  ['X2', 'X2', []],
  ['total_over', 'Total over', [0.5, 1.5, 2.5, 3.5, 4.5, 5.5]],
  ['total_under', 'Total under', [0.5, 1.5, 2.5, 3.5, 4.5, 5.5]],
  ['home_over', 'Home over', [0.5, 1.5, 2.5, 3.5]],
  ['home_under', 'Home under', [0.5, 1.5, 2.5, 3.5]],
  ['away_over', 'Away over', [0.5, 1.5, 2.5, 3.5]],
  ['away_under', 'Away under', [0.5, 1.5, 2.5, 3.5]],
  ['home_handicap', 'Home handicap', [-2.5, -2, -1.5, -1, 0, 1, 1.5, 2, 2.5]],
  ['away_handicap', 'Away handicap', [-2.5, -2, -1.5, -1, 0, 1, 1.5, 2, 2.5]],
]
export const allMarketKeys = marketGroups.flatMap(([code, , lines]) =>
  lines.length ? lines.map((line) => `${code}:${line}`) : [code],
)
const marketLabel = (code: string, line?: number) => {
  if (code === 'P1') return 'Home'
  if (code === 'P2') return 'Away'
  if (line === undefined) return code
  const prefix: Record<string, string> = {
    total_over: 'O',
    total_under: 'U',
    home_over: 'Home O',
    home_under: 'Home U',
    away_over: 'Away O',
    away_under: 'Away U',
    home_handicap: 'Home AH',
    away_handicap: 'Away AH',
  }
  return `${prefix[code]} ${code.includes('handicap') && line > 0 ? '+' : ''}${line}`
}
export const marketOptionLabel = (key: string) => {
  const [code, line] = key.split(':')
  return marketLabel(code, line === undefined ? undefined : Number(line))
}

export function defaultTicketFilters(from: string, to: string, timezone: string): TicketFilterState {
  return {
    start_date: from,
    end_date: to,
    timezone,
    include_countries: [],
    include_competitions: [],
    exclude_competitions: [],
    include_international: true,
    domestic_top_only: false,
    allowed_market_families: marketGroups.map(([code]) => code),
    allowed_market_keys: allMarketKeys,
    min_probability: 0.5,
    max_probability: 0.92,
    family_min_probability: {},
    line_min_probability: {},
    min_legs: 10,
    max_legs: 20,
    max_per_competition: 20,
    max_per_day: 3,
    reliable_data_only: !demo,
    include_exploratory: demo,
    variant: 'balanced',
  }
}

function percentInput(value: number | null, onChange: (value: number | null) => void, placeholder?: string) {
  return (
    <input
      type="number"
      min="0"
      max="100"
      step="1"
      placeholder={placeholder}
      value={value == null ? '' : Math.round(value * 100)}
      onChange={(e) => onChange(e.target.value === '' ? null : Number(e.target.value) / 100)}
    />
  )
}

type Preset = { name: string; filters: TicketFilterState }

export function hasFilterLists(value: TicketFilterState | null) {
  return (
    Array.isArray(value?.allowed_market_keys) &&
    Array.isArray(value.allowed_market_families) &&
    Array.isArray(value.include_competitions) &&
    Array.isArray(value.exclude_competitions) &&
    Array.isArray(value.include_countries) &&
    !!value.family_min_probability &&
    !!value.line_min_probability
  )
}

const builtin: Preset[] = [
  {
    name: 'Home or away wins only',
    filters: {
      ...defaultTicketFilters('', '', ''),
      allowed_market_families: ['P1', 'P2'],
      allowed_market_keys: ['P1', 'P2'],
    },
  },
  {
    name: 'Double chances only',
    filters: {
      ...defaultTicketFilters('', '', ''),
      allowed_market_families: ['1X', 'X2'],
      allowed_market_keys: ['1X', 'X2'],
    },
  },
  {
    name: 'Totals only',
    filters: {
      ...defaultTicketFilters('', '', ''),
      allowed_market_families: ['total_over', 'total_under'],
      allowed_market_keys: allMarketKeys.filter((k) => k.startsWith('total_')),
    },
  },
  { name: 'Today only', filters: { ...defaultTicketFilters('', '', '') } },
  {
    name: 'Conservative accumulator',
    filters: { ...defaultTicketFilters('', '', ''), min_probability: 0.7, min_legs: 5, max_legs: 8 },
  },
  {
    name: 'Domestic competitions only',
    filters: { ...defaultTicketFilters('', '', ''), include_international: false },
  },
]

export function TicketFilters({
  filters,
  onChange,
  competitions,
  countries,
  advanced,
}: {
  filters: TicketFilterState
  onChange: (next: TicketFilterState) => void
  competitions: Competition[]
  countries: { code: string; name: string }[]
  advanced: boolean
}) {
  const [search, setSearch] = useState('')
  const [presetName, setPresetName] = useState('')
  const [saved, setSaved] = useState<Preset[]>(() => {
    try {
      const value = JSON.parse(localStorage.getItem(presetKey) || '[]')
      return Array.isArray(value) ? value.filter((p) => typeof p?.name === 'string' && hasFilterLists(p.filters)) : []
    } catch {
      return []
    }
  })
  const change = (patch: Partial<TicketFilterState>) => onChange({ ...filters, ...patch })
  const setMarkets = (keys: string[]) =>
    change({
      allowed_market_keys: keys,
      allowed_market_families: [...new Set(keys.map((key) => key.split(':')[0]))],
    })
  const toggle = <T,>(rows: T[], value: T) =>
    rows.includes(value) ? rows.filter((x) => x !== value) : [...rows, value]
  const save = () => {
    if (!presetName.trim()) return
    if (saved.some((p) => p.name === presetName.trim()) && !window.confirm('Update existing preset?')) return
    const next = [...saved.filter((p) => p.name !== presetName.trim()), { name: presetName.trim(), filters }]
    setSaved(next)
    localStorage.setItem(presetKey, JSON.stringify(next))
  }
  const apply = (preset: Preset) => {
    const custom = saved.includes(preset)
    const today = !custom && preset.name === 'Today only' ? dateInZone(filters.timezone) : ''
    setPresetName(custom ? preset.name : '')
    onChange({
      ...preset.filters,
      timezone: filters.timezone,
      start_date: today || preset.filters.start_date || filters.start_date,
      end_date: today || preset.filters.end_date || filters.end_date,
    })
  }
  return (
    <div className="ticket-filters">
      <div className="filters">
        <label>
          From
          <input type="date" value={filters.start_date} onChange={(e) => change({ start_date: e.target.value })} />
        </label>
        <label>
          To
          <input type="date" value={filters.end_date} onChange={(e) => change({ end_date: e.target.value })} />
        </label>
        <label>
          Min. probability, %{' '}
          {percentInput(filters.min_probability, (value) => change({ min_probability: value ?? 0 }), '50')}
        </label>
        <label>
          Max. probability, %{' '}
          {percentInput(filters.max_probability, (value) => change({ max_probability: value }), 'No limit')}
        </label>
      </div>
      <div className="quick-actions">
        <button
          type="button"
          onClick={() => change({ start_date: dateInZone(filters.timezone), end_date: dateInZone(filters.timezone) })}
        >
          Today
        </button>
        <button
          type="button"
          onClick={() => {
            const date = shiftDay(dateInZone(filters.timezone), 1)
            change({ start_date: date, end_date: date })
          }}
        >
          Tomorrow
        </button>
        <button
          type="button"
          onClick={() => onChange(defaultTicketFilters(filters.start_date, filters.end_date, filters.timezone))}
        >
          Clear filters
        </button>
      </div>
      <div className="filters">
        <label>
          Min. matches
          <input
            type="number"
            min="1"
            max="20"
            required
            value={filters.min_legs || ''}
            onChange={(e) => change({ min_legs: Number(e.target.value) })}
          />
        </label>
        <label>
          Max. matches
          <input
            type="number"
            min="1"
            max="20"
            required
            value={filters.max_legs || ''}
            onChange={(e) => change({ max_legs: Number(e.target.value) })}
          />
        </label>
        <label>
          Max. per competition
          <input
            type="number"
            min="1"
            max="20"
            required
            value={filters.max_per_competition || ''}
            onChange={(e) => change({ max_per_competition: Number(e.target.value) })}
          />
        </label>
        <label>
          Max. per day
          <input
            type="number"
            min="1"
            max="20"
            required
            value={filters.max_per_day || ''}
            onChange={(e) => change({ max_per_day: Number(e.target.value) })}
          />
        </label>
      </div>
      <div className="filters ticket-switches">
        <label className="check">
          <input
            type="checkbox"
            checked={filters.include_international}
            onChange={(e) => change({ include_international: e.target.checked })}
          />
          International competitions
        </label>
        <label className="check">
          <input
            type="checkbox"
            checked={filters.domestic_top_only}
            onChange={(e) => change({ domestic_top_only: e.target.checked })}
          />
          Top divisions only
        </label>
        <label className="check">
          <input
            type="checkbox"
            checked={filters.reliable_data_only}
            onChange={(e) => change({ reliable_data_only: e.target.checked })}
          />
          Reliable data only
        </label>
        <label className="check">
          <input
            type="checkbox"
            checked={filters.include_exploratory}
            onChange={(e) => change({ include_exploratory: e.target.checked })}
          />
          Allow exploratory estimates
        </label>
      </div>
      <details>
        <summary>
          Competitions and countries{' '}
          <span>
            Countries {filters.include_countries.length || 'all'} / Competitions{' '}
            {filters.include_competitions.length || 'all'} / Excluded {filters.exclude_competitions.length}
          </span>
        </summary>
        <label>
          Find a competition
          <input
            type="search"
            value={search}
            onKeyDown={(e) => {
              if (e.key === 'Enter') e.preventDefault()
            }}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Competition name"
          />
        </label>
        <div className="quick-actions">
          <button type="button" onClick={() => change({ include_competitions: competitions.map((c) => c.id) })}>
            Select all
          </button>
          <button type="button" onClick={() => change({ include_competitions: [] })}>
            Clear selection
          </button>
          <button
            type="button"
            onClick={() => change({ include_competitions: [], exclude_competitions: [], include_countries: [] })}
          >
            Reset
          </button>
        </div>
        <div className="filter-columns">
          <div>
            <h4>Countries</h4>
            {countries.map((c) => (
              <label className="check" key={c.code}>
                <input
                  type="checkbox"
                  checked={filters.include_countries.includes(c.code)}
                  onChange={() => change({ include_countries: toggle(filters.include_countries, c.code) })}
                />
                {c.name}
              </label>
            ))}
          </div>
          <div>
            <h4>Include competitions</h4>
            {competitions
              .filter((c) => c.name.toLowerCase().includes(search.toLowerCase()))
              .map((c) => (
                <label className="check" key={c.id}>
                  <input
                    type="checkbox"
                    checked={filters.include_competitions.includes(c.id)}
                    onChange={() => change({ include_competitions: toggle(filters.include_competitions, c.id) })}
                  />
                  {c.name}
                </label>
              ))}
          </div>
          <div>
            <h4>Exclude competitions</h4>
            {competitions
              .filter((c) => c.name.toLowerCase().includes(search.toLowerCase()))
              .map((c) => (
                <label className="check" key={c.id}>
                  <input
                    type="checkbox"
                    checked={filters.exclude_competitions.includes(c.id)}
                    onChange={() => change({ exclude_competitions: toggle(filters.exclude_competitions, c.id) })}
                  />
                  {c.name}
                </label>
              ))}
          </div>
        </div>
      </details>
      <details>
        <summary>
          Allowed markets and lines{' '}
          <span>
            {filters.allowed_market_keys.length} of {allMarketKeys.length}
          </span>
        </summary>
        <p className="hint">Only selected lines are eligible. Disabled lines cannot be substituted.</p>
        <div className="quick-actions">
          <button type="button" onClick={() => setMarkets(allMarketKeys)}>
            Select all markets
          </button>
          <button type="button" onClick={() => setMarkets([])}>
            Clear markets
          </button>
        </div>
        <div className="market-groups">
          {marketGroups.map(([code, label, lines]) => {
            const keys = lines.length ? lines.map((line) => `${code}:${line}`) : [code]
            const checked = keys.every((key) => filters.allowed_market_keys.includes(key))
            return (
              <fieldset key={code}>
                <legend>
                  <label className="check">
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => {
                        const next = checked
                          ? filters.allowed_market_keys.filter((k) => !keys.includes(k))
                          : [...new Set([...filters.allowed_market_keys, ...keys])]
                        setMarkets(next)
                      }}
                    />
                    {label}
                  </label>
                </legend>
                {lines.length > 0 && (
                  <div className="market-lines">
                    {lines.map((line) => {
                      const key = `${code}:${line}`
                      return (
                        <label className="check" key={key}>
                          <input
                            type="checkbox"
                            checked={filters.allowed_market_keys.includes(key)}
                            onChange={() => setMarkets(toggle(filters.allowed_market_keys, key))}
                          />
                          {marketLabel(code, line)}
                        </label>
                      )
                    })}
                  </div>
                )}
                {advanced && (
                  <label>
                    Min. for category, %{' '}
                    {percentInput(filters.family_min_probability[code] ?? null, (value) => {
                      const next = { ...filters.family_min_probability }
                      if (value == null) delete next[code]
                      else next[code] = value
                      change({ family_min_probability: next })
                    })}
                  </label>
                )}
                {advanced &&
                  lines.map((line) => {
                    const key = `${code}:${line}`
                    return (
                      filters.allowed_market_keys.includes(key) && (
                        <label key={key}>
                          Min. {marketLabel(code, line)}, %{' '}
                          {percentInput(filters.line_min_probability[key] ?? null, (value) => {
                            const next = { ...filters.line_min_probability }
                            if (value == null) delete next[key]
                            else next[key] = value
                            change({ line_min_probability: next })
                          })}
                        </label>
                      )
                    )
                  })}
              </fieldset>
            )
          })}
        </div>
      </details>
      <details>
        <summary>
          Filter presets <span>Custom presets {saved.length}</span>
        </summary>
        <div className="preset-row">
          {[...builtin.filter((p) => !saved.some((s) => s.name === p.name)), ...saved].map((preset) => (
            <button type="button" key={preset.name} onClick={() => apply(preset)}>
              {preset.name}
            </button>
          ))}
        </div>
        <div className="filters save-preset">
          <label>
            Preset name
            <input
              value={presetName}
              onChange={(e) => setPresetName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault()
                  save()
                }
              }}
              placeholder="My filter"
            />
          </label>
          <button type="button" onClick={save} disabled={!presetName.trim()}>
            Save preset
          </button>
          {saved.some((p) => p.name === presetName) && (
            <button
              type="button"
              onClick={() => {
                if (!window.confirm('Delete this filter preset?')) return
                const next = saved.filter((p) => p.name !== presetName)
                setSaved(next)
                setPresetName('')
                localStorage.setItem(presetKey, JSON.stringify(next))
              }}
            >
              Delete
            </button>
          )}
        </div>
      </details>
    </div>
  )
}
