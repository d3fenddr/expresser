import { shiftDay } from '../api'
import type { Benchmark } from '../Performance'
import { competitions } from './fixtures'

// Illustrative table and chart values authored for the demo, without running an evaluation.
export function benchmark(today: string): Benchmark {
  const selected = 'Example forecast'
  const start = shiftDay(today, -90), end = shiftDay(today, -1)
  const first = new Date(today.slice(0, 7) + '-01T00:00:00Z')
  return {
    start, end, selected, n: 120,
    models: [
      { name: selected, n: 120, log_loss: .94, brier: .56, accuracy: .55, ece: .04, rps: .208 },
      { name: 'Example baseline', n: 120, log_loss: 1.03, brier: .61, accuracy: .475, ece: .06, rps: .23 },
    ],
    bins: [
      { p: .12, observed: .15, n: 80 }, { p: .25, observed: .22, n: 94 },
      { p: .38, observed: .34, n: 88 }, { p: .53, observed: .58, n: 52 },
      { p: .68, observed: .65, n: 32 }, { p: .84, observed: .79, n: 14 },
    ],
    leagues: competitions.map(({ name }, i) => ({
      name, n: 24, log_loss: .88 + .03 * i, brier: .52 + .02 * i, accuracy: (11 + i) / 24,
    })),
    months: [-3, -2, -1].map((offset, i) => {
      const month = new Date(first)
      month.setUTCMonth(month.getUTCMonth() + offset)
      return { name: month.toISOString().slice(0, 7), n: 40,
        log_loss: .98 - .04 * i, brier: .59 - .03 * i, accuracy: .5 + .05 * i }
    }),
    coverage: [
      { name: 'More sample history', n: 80, log_loss: .91, brier: .54, accuracy: .575 },
      { name: 'Less sample history', n: 40, log_loss: 1, brier: .6, accuracy: .5 },
    ],
  }
}
