import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { monogram } from '../src/clubNames.ts'

test('every catalog alias can use a local team badge', () => {
  const names = JSON.parse(readFileSync(new URL('../../backend/app/providers/espn_teams.json', import.meta.url), 'utf8'))
  assert.ok(Object.keys(names).length >= 343)
  for (const aliases of Object.values(names)) {
    assert.ok(aliases.length > 0)
    for (const alias of aliases) assert.match(monogram(alias), /^[A-Z0-9]{1,2}$/, alias)
  }
  assert.equal(monogram('Manchester United FC'), 'MU')
  assert.equal(monogram('FC Schalke 04'), 'SC')
  assert.equal(monogram(''), '?')
})
