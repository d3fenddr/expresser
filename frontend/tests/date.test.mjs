import test from 'node:test'
import assert from 'node:assert/strict'
import { dateInZone, kickoff, localDayRange, matchTime, utc } from '../src/api.ts'

test('Baku calendar day includes the preceding UTC evening', () => {
  process.env.TZ = 'Asia/Baku'
  const day = localDayRange('2026-11-07', '2026-11-07')
  assert.equal(day.from, '2026-11-06T20:00:00.000Z')
  assert.equal(day.to, '2026-11-07T19:59:59.999Z')
  assert.match(utc('2026-11-06T21:00:00+00:00'), /7 Nov.*01:00/)
})

test('DST changes the UTC length of a local day', () => {
  process.env.TZ = 'Europe/Berlin'
  const day = localDayRange('2026-03-29', '2026-03-29')
  assert.equal(day.from, '2026-03-28T23:00:00.000Z')
  assert.equal(day.to, '2026-03-29T21:59:59.999Z')
})

test('date-only records never gain a kickoff hour', () => {
  process.env.TZ = 'Asia/Baku'
  assert.match(matchTime(undefined, '2026-11-18', 'date_only'), /18 Nov.*time TBC/)
  assert.equal(utc('2026-11-18T18:00:00'), 'Time TBC')
})

test('changing the active time zone updates every date and time formatter', () => {
  const value = '2026-11-07T21:00:00Z'
  for (const [zone, day, time] of [
    ['UTC', '2026-11-07', '21:00'],
    ['Asia/Baku', '2026-11-08', '01:00'],
    ['UTC', '2026-11-07', '21:00'],
  ]) {
    assert.equal(dateInZone(zone, new Date(value)), day)
    assert.equal(kickoff(value, 'exact', zone), time)
    assert.ok(utc(value, zone).endsWith(time))
    assert.throws(() => dateInZone('invalid/zone'), RangeError)
  }
})
