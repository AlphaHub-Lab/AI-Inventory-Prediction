import { useEffect, useState } from 'react'
import { AlertTriangle, CheckCircle2, Info } from 'lucide-react'
import { api } from '../../lib/api'
import { StatusBadge } from '../StatusBadge'
import {
  fmtNum,
  fmtPct,
  type ForecastEngineStatus,
  type ForecastMonitoring,
  type Item
} from './helpers'

interface ModelsPanelProps {
  items: Item[]
  monitoring: ForecastMonitoring | null
  monitoringLoading: boolean
  monitoringError: string
  refreshKey: number
}

export default function ModelsPanel({
  items,
  monitoring,
  monitoringLoading,
  monitoringError,
  refreshKey
}: ModelsPanelProps) {
  const [engineStatus, setEngineStatus] = useState<ForecastEngineStatus | null>(null)
  const [engineLoading, setEngineLoading] = useState(true)
  const [engineUnavailable, setEngineUnavailable] = useState(false)

  useEffect(() => {
    const controller = new AbortController()
    setEngineLoading(true)
    setEngineUnavailable(false)
    api<ForecastEngineStatus>('/api/forecasts/engine-status', { signal: controller.signal })
      .then((res) => {
        if (!controller.signal.aborted && res && typeof res.active_engine === 'string') {
          setEngineStatus(res)
        } else if (!controller.signal.aborted) {
          setEngineUnavailable(true)
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setEngineStatus(null)
          setEngineUnavailable(true)
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setEngineLoading(false)
      })
    return () => controller.abort()
  }, [refreshKey])

  const winner = items
    .filter((row) => ['xgboost_recursive_7d', 'seasonal_naive_7d'].includes(String(row.model_name).toLowerCase()))
    .reduce<Item | null>((top, row) => {
      const topMae = top ? Number(top.mae) : Number.POSITIVE_INFINITY
      const rowMae = Number(row.mae)
      if (!Number.isFinite(rowMae)) return top
      return !top || rowMae < topMae ? row : top
    }, null)

  return (
    <>
      {/* Forecast Engine Status Banner (honest fallback reporting) */}
      <section
        className="panel"
        aria-labelledby="forecast-engine-status-heading"
        role={engineStatus?.fallback_active ? 'alert' : 'status'}
        style={{
          marginBottom: '1.25rem',
          borderLeft: engineStatus?.fallback_active
            ? '4px solid #d97706'
            : engineStatus
            ? '4px solid #0f766e'
            : '4px solid #64748b',
          background: engineStatus?.fallback_active ? '#fffbeb' : undefined
        }}
      >
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 12, flexWrap: 'wrap' }}>
          <div style={{ display: 'flex', gap: 10, alignItems: 'flex-start' }}>
            {engineStatus?.fallback_active ? (
              <AlertTriangle size={20} color="#d97706" style={{ marginTop: 2, flexShrink: 0 }} />
            ) : engineStatus ? (
              <CheckCircle2 size={20} color="#0f766e" style={{ marginTop: 2, flexShrink: 0 }} />
            ) : (
              <Info size={20} color="#64748b" style={{ marginTop: 2, flexShrink: 0 }} />
            )}
            <div>
              <h2 id="forecast-engine-status-heading" style={{ margin: '0 0 4px', fontSize: 15 }}>
                Active Forecast Engine
              </h2>
              {engineLoading ? (
                <p style={{ margin: 0, fontSize: 13, color: '#64748b' }}>Checking active forecasting runtime…</p>
              ) : engineUnavailable || !engineStatus ? (
                <p style={{ margin: 0, fontSize: 13, color: '#64748b' }}>
                  Engine runtime status is currently unavailable from the backend.
                </p>
              ) : engineStatus.fallback_active ? (
                <div style={{ fontSize: 13, color: '#92400e' }}>
                  <strong>Fallback active:</strong> Running <code>{engineStatus.active_engine}</code> instead of requested{' '}
                  <code>{engineStatus.requested_engine}</code>.
                  {engineStatus.fallback_reason && (
                    <div style={{ marginTop: 4 }}>{engineStatus.fallback_reason}</div>
                  )}
                </div>
              ) : (
                <p style={{ margin: 0, fontSize: 13, color: '#0f766e' }}>
                  Running requested engine <code>{engineStatus.active_engine}</code> directly (no fallback active).
                </p>
              )}
            </div>
          </div>

          {engineStatus && (
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', fontSize: 12 }}>
              <span
                style={{
                  padding: '3px 8px',
                  borderRadius: 999,
                  fontWeight: 600,
                  background: engineStatus.fallback_active ? '#fef3c7' : '#dcfce7',
                  color: engineStatus.fallback_active ? '#92400e' : '#15803d',
                  border: `1px solid ${engineStatus.fallback_active ? '#fcd34d' : '#bbf7d0'}`
                }}
              >
                {engineStatus.fallback_active ? `Fallback: ${engineStatus.active_engine}` : `Engine: ${engineStatus.active_engine}`}
              </span>
              <span
                style={{
                  padding: '3px 8px',
                  borderRadius: 999,
                  background: engineStatus.ml_dependencies_available ? '#e0f2fe' : '#fee2e2',
                  color: engineStatus.ml_dependencies_available ? '#0369a1' : '#b91c1c'
                }}
              >
                ML deps: {engineStatus.ml_dependencies_available ? 'Available' : 'Missing'}
              </span>
              <span
                style={{
                  padding: '3px 8px',
                  borderRadius: 999,
                  background: engineStatus.artifact_present ? '#e0f2fe' : '#fef3c7',
                  color: engineStatus.artifact_present ? '#0369a1' : '#92400e'
                }}
              >
                Artifact: {engineStatus.artifact_present ? 'Present' : 'Missing'}
              </span>
            </div>
          )}
        </div>
      </section>

      {/* Model performance comparison cards */}
      {items.length > 0 && (
        <section style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))', gap: '1rem', marginBottom: '1.25rem' }}>
          {['xgboost_recursive_7d', 'seasonal_naive_7d'].map((mName) => {
            const best = items.find((it) => String(it.model_name).toLowerCase() === mName)
            if (!best) return null
            const isWinner = winner === best
            return (
              <div key={mName} className="panel" style={{ borderTop: isWinner ? '3px solid #0f766e' : '3px solid #64748b' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
                  <strong style={{ textTransform: 'capitalize', fontSize: 14 }}>
                    {mName === 'xgboost_recursive_7d' ? 'XGBoost recursive · 7 days' : 'Seasonal naive · 7 days'}
                  </strong>
                  {isWinner && (
                    <span style={{ fontSize: 11, background: '#dcfce7', color: '#15803d', padding: '2px 6px', borderRadius: 4, fontWeight: 600 }}>
                      Lowest MAE
                    </span>
                  )}
                </div>
                <div style={{ fontSize: 13, display: 'flex', flexDirection: 'column', gap: 4, color: '#475569' }}>
                  <div>MAE: <strong>{fmtNum(best.mae, 3)}</strong> (Mean Abs Error)</div>
                  <div>RMSE: <strong>{fmtNum(best.rmse, 3)}</strong></div>
                  <div>MAPE on nonzero days: <strong>{fmtPct(best.mape)}</strong></div>
                  <div>R² Score: <strong style={{ color: '#0f766e' }}>{fmtPct(best.r2, 100)}</strong></div>
                </div>
              </div>
            )
          })}
        </section>
      )}

      {/* Live forecast monitoring */}
      <section className="panel" aria-labelledby="forecast-monitoring-heading" style={{ marginBottom: '1.25rem' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', gap: 16, alignItems: 'flex-start', flexWrap: 'wrap' }}>
          <div>
            <h2 id="forecast-monitoring-heading" style={{ margin: '0 0 6px' }}>Live forecast monitoring</h2>
            <p style={{ margin: 0, color: '#64748b', fontSize: 13 }}>
              Compares completed forecast dates with recorded sales from the last 30 days. At least 20 product-day predictions are needed for a status.
            </p>
          </div>
          {monitoring && <span style={{ color: '#64748b', fontSize: 12 }}>Window: {monitoring.window_start} to {monitoring.window_end}</span>}
        </div>
        {monitoringLoading ? (
          <p role="status" style={{ margin: '16px 0 0', color: '#64748b' }}>Loading live accuracy…</p>
        ) : monitoringError ? (
          <p role="alert" style={{ margin: '16px 0 0', color: '#b42318' }}>{monitoringError}</p>
        ) : !monitoring?.models.length ? (
          <p style={{ margin: '16px 0 0', color: '#64748b' }}>
            No completed forecasts in this window yet. Metrics appear after forecast dates pass and actual sales are recorded.
          </p>
        ) : (
          <div className="table-wrap" style={{ marginTop: 14 }}>
            <table>
              <thead>
                <tr>
                  <th>Model</th>
                  <th>Version</th>
                  <th>Product-days</th>
                  <th>MAE</th>
                  <th>WAPE</th>
                  <th>Actual units</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {monitoring.models.map((model) => (
                  <tr key={`${model.model_name}:${model.model_version}`}>
                    <td><strong>{model.model_name}</strong></td>
                    <td>{model.model_version}</td>
                    <td>{model.sample_count} / {monitoring.minimum_samples}</td>
                    <td>{Number.isFinite(model.mae) ? model.mae.toFixed(2) : '—'}</td>
                    <td>{model.wape_pct === null || !Number.isFinite(model.wape_pct) ? '—' : `${model.wape_pct.toFixed(1)}%`}</td>
                    <td>{Number(model.actual_units ?? 0).toLocaleString('en-IN')}</td>
                    <td><StatusBadge value={model.status.replaceAll('_', ' ')} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  )
}
