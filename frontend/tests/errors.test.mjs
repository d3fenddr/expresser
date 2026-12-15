import test from 'node:test'
import assert from 'node:assert/strict'
import { api } from '../src/api.ts'

test('server faults retain the HTTP status without leaking internal details', async (t) => {
  t.mock.method(globalThis, 'fetch', async () => Response.json({ detail: 'internal data' }, { status: 500 }))
  await assert.rejects(api('/backtests/accumulators'), (error) => {
    assert.match(error.message, /HTTP 500/)
    assert.doesNotMatch(error.message, /internal data/)
    return true
  })
})

test('validation errors expose the actual input problem', async (t) => {
  t.mock.method(globalThis, 'fetch', async () =>
    Response.json({ detail: [{ msg: 'Value error, Unknown time zone' }] }, { status: 422 }),
  )
  await assert.rejects(api('/settings'), { message: 'Unknown time zone' })
})
