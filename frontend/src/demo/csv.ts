// Mirror the API's spreadsheet guard without changing the stored ticket.
export function csvCell(value: unknown): string {
  const text = String(value ?? '')
  const prefix = typeof value === 'string' && /^\s*[=+\-@＝＋－＠]/u.test(text) ? "'" : ''
  return '"' + prefix + text.replaceAll('"', '""') + '"'
}
