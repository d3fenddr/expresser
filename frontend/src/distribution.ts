/** Aggregate both tails; a cell at (i, j) is a home score i and an away score j. */
export function groupedScores(grid?: number[][], limit = 5) {
  if (!grid?.length || grid.some(row => row.length !== grid.length || row.some(p => !Number.isFinite(p) || p < 0))) return []
  const size = Math.min(limit + 1, grid.length)
  const result = Array.from({ length: size }, () => Array<number>(size).fill(0))
  let mass = 0
  grid.forEach((row, home) => row.forEach((p, away) => {
    result[Math.min(home, limit)][Math.min(away, limit)] += p
    mass += p
  }))
  return Math.abs(1 - mass) < 1e-6 ? result : []
}
