export function localDate(value: Date = new Date()): string {
  return `${value.getFullYear()}-${String(value.getMonth() + 1).padStart(2, '0')}-${String(value.getDate()).padStart(2, '0')}`
}

export function formatINR(value: number | string | null | undefined, maximumFractionDigits = 2): string {
  const numeric = typeof value === 'string' ? Number(value) : value
  const safe = numeric != null && Number.isFinite(numeric) ? numeric : 0
  return `₹${safe.toLocaleString('en-IN', {
    minimumFractionDigits: maximumFractionDigits === 0 ? 0 : Math.min(2, maximumFractionDigits),
    maximumFractionDigits
  })}`
}

export function safeDateLabel(value: unknown, locale = 'en-IN'): string {
  if (value == null || value === '') return '—'
  const date = value instanceof Date ? value : new Date(String(value))
  if (Number.isNaN(date.getTime())) return '—'
  return date.toLocaleDateString(locale)
}

export function escapeCsvCell(value: unknown): string {
  const raw = value == null ? '' : String(value)
  const neutralized = /^[=+\-@\t\r]/.test(raw) ? `'${raw}` : raw
  return `"${neutralized.replace(/"/g, '""')}"`
}

export function formatWeightGrams(grams: number | null | undefined, unit?: string | null): string {
  const safeGrams = grams != null && Number.isFinite(grams) ? grams : 0
  if (unit === 'g') return `${safeGrams} g`
  return `${(safeGrams / 1000).toFixed(3).replace(/\.?0+$/, '')} kg`
}
