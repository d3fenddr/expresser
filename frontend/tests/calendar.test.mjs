import test from 'node:test'
import assert from 'node:assert/strict'
import { dateInZone, shiftDay, localDayRange, kickoff, matchTime } from '../src/api.ts'

test('calendar follows the configured zone independently of the computer', () => {
  const now = new Date('2026-12-31T22:00Z')
  assert.equal(dateInZone('Asia/Baku', now), '2027-01-01')
  assert.equal(shiftDay('2027-01-01', -1), '2026-12-31')
  assert.equal(localDayRange('2026-12-13', '2026-12-13', 'Asia/Baku').from, '2026-12-12T20:00:00.000Z')
  assert.equal(localDayRange('2026-10-25', '2026-10-25', 'Europe/Berlin').to, '2026-10-25T22:59:59.999Z')
  assert.equal(localDayRange('2026-03-29', '2026-03-29', 'Europe/Berlin').to, '2026-03-29T21:59:59.999Z')
  assert.throws(() => localDayRange('2026-02-30', '2026-03-01', 'UTC'))
})
test('only exact, zoned kickoffs get a time', () => {
  assert.equal(kickoff('2026-12-13T16:30:00Z', 'exact', 'Asia/Baku'), '20:30')
  assert.equal(kickoff('2026-12-13T16:30:00Z', 'date_only', 'Asia/Baku'), null)
  assert.equal(kickoff('2026-12-13T16:30:00', 'exact', 'Asia/Baku'), null)
  assert.match(matchTime(undefined, '2026-12-13', 'date_only', 'America/New_York'), /13 Dec/)
})

test('a late European game belongs to the next day in Baku even at midnight', () => {
  const instant = '2026-12-14T20:00:00+00:00'
  assert.equal(kickoff(instant, 'exact', 'Asia/Baku'), '00:00')
  assert.equal(dateInZone('Asia/Baku', new Date(instant)), '2026-12-15')
  assert.equal(dateInZone('Europe/London', new Date(instant)), '2026-12-14')
  assert.equal(localDayRange('2026-12-14', '2026-12-14', 'Asia/Baku').to, '2026-12-14T19:59:59.999Z')
})
