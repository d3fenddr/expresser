export type RecordValue = Record<string, unknown>

export async function api<T = unknown>(path: string, init?: RequestInit): Promise<T> {
  if (typeof __EXPRESSER_DEMO__ !== 'undefined' && __EXPRESSER_DEMO__) {
    const { demoRequest } = await import('./demo/provider')
    return demoRequest(path, init) as T
  }
  const response = await fetch(`/api${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...init?.headers },
  }).catch((error: Error) => {
    if (error.name === 'AbortError') throw error
    throw new Error('Cannot reach the API. Check that the server is running.')
  })
  if (response.status === 401) window.location.assign('/auth/login')
  if (!response.ok) {
    let message =
      response.status === 503
        ? 'Server or database unavailable. Please try again later.'
        : response.status >= 500
          ? `Server error (HTTP ${response.status}). Please try again later.`
          : `Request failed (${response.status})`
    try {
      const body = await response.json()
      if (response.status < 500 && Array.isArray(body.detail)) {
        message = body.detail
          .map((item: RecordValue) => String(item.msg ?? message).replace(/^Value error, /, ''))
          .join('. ')
      } else if (response.status < 500) message = String(body.detail?.message ?? body.detail ?? body.message ?? message)
    } catch {
      /* HTTP errors may not have JSON bodies. */
    }
    throw new Error(message)
  }
  return response.json() as Promise<T>
}

export function items<T>(value: unknown): T[] {
  if (Array.isArray(value)) return value as T[]
  if (value && typeof value === 'object') {
    const body = value as RecordValue
    for (const key of ['items', 'fixtures', 'tickets', 'providers', 'competitions', 'runs', 'models']) {
      if (Array.isArray(body[key])) return body[key] as T[]
    }
  }
  return []
}

export function query(values: Record<string, string | number | undefined | null>): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(values))
    if (value !== undefined && value !== null && value !== '') params.set(key, String(value))
  return params.toString()
}

export const browserTimezone = () => Intl.DateTimeFormat().resolvedOptions().timeZone || 'Asia/Baku'

export function localDate(date = new Date()): string {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`
}

// Only retain the current zone for each format. Invalid zones still throw.
function zonedFormatter(locale: string, options: Intl.DateTimeFormatOptions) {
  let lastZone: string | undefined
  let formatter: Intl.DateTimeFormat | undefined
  return (timeZone: string) => {
    if (!formatter || lastZone !== timeZone) {
      formatter = new Intl.DateTimeFormat(locale, { ...options, timeZone })
      lastZone = timeZone
    }
    return formatter
  }
}

const calendarFor = zonedFormatter('sv-SE', {})
const timeFor = zonedFormatter('en-GB', { timeStyle: 'short' })
const timestampFor = zonedFormatter('en-GB', { dateStyle: 'medium', timeStyle: 'short' })
const dateOnly = new Intl.DateTimeFormat('en-GB', { dateStyle: 'medium', timeZone: 'UTC' })

export function dateInZone(timezone: string, date = new Date()): string {
  return calendarFor(timezone).format(date)
}

export function shiftDay(iso: string, offset: number) {
  const day = new Date(iso + 'T00:00:00Z')
  if (!Number.isFinite(+day) || day.toISOString().slice(0, 10) !== iso) throw new Error('Check the date')
  day.setUTCDate(day.getUTCDate() + offset)
  return day.toISOString().slice(0, 10)
}

export function localDayRange(from: string, to: string, timezone = browserTimezone()) {
  const calendar = calendarFor(timezone)
  // Locate each local midnight independently, including DST transitions at midnight.
  function boundary(iso: string) {
    const utcMidnight = Date.parse(iso + 'T00:00:00Z')
    let low = utcMidnight - 86400000,
      high = utcMidnight + 86400000
    while (low < high) {
      const mid = Math.floor((low + high) / 2)
      if (calendar.format(mid) < iso) low = mid + 1
      else high = mid
    }
    return low
  }
  const start = boundary(shiftDay(from, 0))
  const end = boundary(shiftDay(to, 1))
  if (end <= start) throw new Error('Check the date range')
  return { from: new Date(start).toISOString(), to: new Date(end - 1).toISOString(), local_from: from, local_to: to }
}

export function kickoff(value: string | undefined, precision: string | undefined, timezone: string) {
  if (!value || precision === 'date_only' || !/(Z|[+-]\d{2}:\d{2})$/.test(value) || !Number.isFinite(Date.parse(value)))
    return null
  return timeFor(timezone).format(new Date(value))
}

export function utc(value: string | undefined, timezone = browserTimezone()): string {
  if (!value) return 'Time TBC'
  if (!/(Z|[+-]\d{2}:\d{2})$/.test(value)) return 'Time TBC'
  const date = new Date(value)
  if (Number.isNaN(date.valueOf())) return 'Time TBC'
  return timestampFor(timezone).format(date)
}

export function matchTime(
  value?: string,
  matchDate?: string,
  precision?: string,
  timezone = browserTimezone(),
): string {
  if (precision === 'date_only' || !value) {
    if (!matchDate || !/^\d{4}-\d{2}-\d{2}$/.test(matchDate)) return 'Date TBC'
    const [year, month, day] = matchDate.split('-').map(Number)
    return `${dateOnly.format(Date.UTC(year, month - 1, day))}, time TBC`
  }
  return utc(value, timezone)
}

export function percent(value: number | undefined | null): string {
  return typeof value === 'number' && Number.isFinite(value) ? `${(value * 100).toFixed(1)}%` : 'Unavailable'
}

async function ticketFile(id: number, format: 'csv' | 'json') {
  if (typeof __EXPRESSER_DEMO__ !== 'undefined' && __EXPRESSER_DEMO__) {
    const { demoTicketFile } = await import('./demo/tickets')
    return demoTicketFile(id, format)
  }
  const response = await fetch(`/api/tickets/${id}/export?format=${format}`)
  if (response.status === 401) window.location.assign('/auth/login')
  if (!response.ok) throw new Error(`Export failed (${response.status})`)
  return response.blob()
}

export async function downloadTicket(id: number, format: 'csv' | 'json') {
  const url = URL.createObjectURL(await ticketFile(id, format))
  const link = document.createElement('a')
  link.href = url
  link.download = `accumulator-${id}.${format}`
  link.click()
  URL.revokeObjectURL(url)
}
