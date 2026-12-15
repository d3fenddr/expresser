import test from 'node:test'
import assert from 'node:assert/strict'
import { clubName, clubMatches } from '../src/clubNames.ts'

test('club names show concise Latin spellings and preserve meaningful qualifiers', () => {
  assert.equal(clubName('FC Internazionale Milano (ITA)'), 'Inter')
  assert.equal(clubName('Club Atlético de Madrid'), 'Atletico Madrid')
  assert.equal(clubName('FC Schalke 04'), 'Schalke 04')
  assert.equal(clubName('FC Bayern München'), 'Bayern Munchen')
  assert.equal(clubName('Çaykur Rizespor'), 'Caykur Rizespor')
  assert.equal(clubName('Manchester United FC'), 'Manchester United')
  assert.equal(clubName('Manchester City FC'), 'Manchester City')
})

test('team search knows the source and display spellings', () => {
  assert.equal(clubMatches('FC Internazionale Milano', 'Inter'), true)
  assert.equal(clubMatches('Club Atlético de Madrid', 'ATLETICO'), true)
  assert.equal(clubMatches('Beşiktaş', 'Besiktas'), true)
  assert.equal(clubMatches('Real Sociedad de Fútbol', 'de Fútbol'), true)
  assert.equal(clubMatches('Inter', 'Arsenal'), false)
})
