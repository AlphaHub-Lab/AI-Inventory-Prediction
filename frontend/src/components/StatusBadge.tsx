export function StatusBadge({ value }: { value?: string | null }) {
  const label = String(value ?? 'unknown')
  return <span className={`badge ${label.toLowerCase().replaceAll('_', '-')}`}>{label.replaceAll('_', ' ')}</span>
}
