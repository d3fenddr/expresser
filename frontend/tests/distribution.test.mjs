import test from 'node:test'
import assert from 'node:assert/strict'
import { groupedScores } from '../src/distribution.ts'

test('show all tail mass in the last heatmap row and column, preserving each axis', () => {
  const grid = [[0.4, 0.2, 0.1], [0.1, 0.05, 0.05], [0.05, 0.03, 0.02]]
  const grouped = groupedScores(grid, 1)
  assert.equal(grouped[0][0], .4)
  assert.ok(Math.abs(grouped[0][1] - .3) < 1e-10)
  assert.ok(Math.abs(grouped[1][0] - .15) < 1e-10)
  assert.ok(Math.abs(grouped[1][1] - .15) < 1e-10)
  assert.deepEqual(groupedScores(grid, 2), grid)
})

test('never show a synthetic score grid for missing or invalid forecasts', () => {
  assert.deepEqual(groupedScores(undefined), [])
  assert.deepEqual(groupedScores([[NaN]]), [])
  assert.deepEqual(groupedScores([[0.3]]), [])
  assert.deepEqual(groupedScores([[1], [0]]), [])
})
