import test from 'node:test'
import assert from 'node:assert/strict'
import { csvCell } from '../src/demo/csv.ts'

test('demo CSV exports spreadsheet-safe text without changing numbers or ordinary names', () => {
  for (const text of ['=123', ' +team', '\t@name', '-team', '\uFEFF＝123', '\n－team']) {
    assert.equal(csvCell(text), `"'${text}"`)
  }
  assert.equal(csvCell('Home, "A"'), '"Home, ""A"""')
  assert.equal(csvCell(-1.5), '"-1.5"')
  assert.equal(csvCell(null), '""')
})
