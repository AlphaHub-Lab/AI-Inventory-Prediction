import { BrainCircuit, RefreshCw, Server, ShieldCheck } from 'lucide-react'
import LoadingState from '../LoadingState'
import type { SystemInfo } from './helpers'

interface SettingsPanelProps {
  title: string
  subtitle: string
  loading: boolean
  error: string
  systemInfo: SystemInfo | null
  onRefresh: () => void
}

export default function SettingsPanel({
  title,
  subtitle,
  loading,
  error,
  systemInfo,
  onRefresh
}: SettingsPanelProps) {
  return (
    <>
      <header className="page-header">
        <div>
          <p className="eyebrow">CONFIGURATION &amp; ARCHITECTURE</p>
          <h1>{title}</h1>
          <p>{subtitle}</p>
        </div>
        <button type="button" className="secondary-button" onClick={onRefresh}>
          <RefreshCw size={15} /> Refresh
        </button>
      </header>

      {loading && !systemInfo && <LoadingState label="Loading system settings…" />}
      {error && (
        <div className="error-state" role="alert">
          <span>{error}</span>
          <button type="button" className="secondary-button" onClick={onRefresh}>Retry</button>
        </div>
      )}

      {systemInfo && (
        <section className="settings-grid" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(320px, 1fr))', gap: '1.25rem' }}>
          <article className="panel" style={{ borderLeft: '4px solid #0f766e' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: '0.5rem' }}>
              <BrainCircuit size={20} color="#0f766e" />
              <h2 style={{ margin: 0 }}>AI Reasoning &amp; Chatbot Engine</h2>
            </div>
            <p style={{ marginBottom: '0.75rem', fontSize: 13, color: '#475569' }}>
              Dual-layer design: Grounded deterministic database query tools combined with LLM conversational formatting and policy RAG citations.
            </p>
            <div style={{ background: '#f8fafc', padding: '0.75rem 1rem', borderRadius: 8, fontSize: 13, display: 'flex', flexDirection: 'column', gap: 6 }}>
              <div>
                <strong>Chatbot generation:</strong>{' '}
                {systemInfo.llm_configured ? (
                  <span style={{ color: '#059669', fontWeight: 600 }}>Configured</span>
                ) : (
                  <span style={{ color: '#d97706', fontWeight: 600 }}>Deterministic fallback</span>
                )}
              </div>
              <div>
                <strong>Active model:</strong>{' '}
                <code style={{ background: '#e2e8f0', padding: '2px 6px', borderRadius: 4 }}>{systemInfo.llm_model}</code>
              </div>
              <div>
                <strong>Inference:</strong>{' '}
                <code style={{ background: '#e2e8f0', padding: '2px 6px', borderRadius: 4 }}>{systemInfo.llm_base_url}</code>
              </div>
              {systemInfo.llm_model_license_notice && (
                <div role="status" style={{ marginTop: 4, padding: '8px 10px', borderRadius: 6, color: '#92400e', background: '#fef3c7', border: '1px solid #fcd34d' }}>
                  <strong>License notice:</strong> {systemInfo.llm_model_license_notice}
                </div>
              )}
              <div>
                <strong>Live database tools:</strong>{' '}
                <span style={{ color: '#0f766e', fontWeight: 600 }}>Active (authoritative for operational values)</span>
              </div>
              <div>
                <strong>RAG retrieval:</strong>{' '}
                <span style={{ color: '#0f766e', fontWeight: 600 }}>Chunked internal knowledge with citations</span>
              </div>
              {systemInfo.forecast_engine_status && <div>
                <strong>Forecast engine:</strong>{' '}{systemInfo.forecast_engine_status.active_engine}
                {systemInfo.forecast_engine_status.fallback_active && <div role="status">
                  Requested {systemInfo.forecast_engine_status.requested_engine}. {systemInfo.forecast_engine_status.fallback_reason}
                </div>}
              </div>}
            </div>
          </article>

          <article className="panel" style={{ borderLeft: '4px solid #0284c7' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: '0.5rem' }}>
              <Server size={20} color="#0284c7" />
              <h2 style={{ margin: 0 }}>Data &amp; Infrastructure</h2>
            </div>
            <p style={{ marginBottom: '0.75rem', fontSize: 13, color: '#475569' }}>
              Relational persistence, model runs tracking, and transactional integrity.
            </p>
            <div style={{ background: '#f8fafc', padding: '0.75rem 1rem', borderRadius: 8, fontSize: 13, display: 'flex', flexDirection: 'column', gap: 6 }}>
              <div><strong>Database Engine:</strong> {systemInfo.database_engine}</div>
              <div><strong>App Environment:</strong> {systemInfo.environment}</div>
              <div><strong>Rate Limiting:</strong> {systemInfo.rate_limiting}</div>
              <div><strong>System Version:</strong> {systemInfo.version}</div>
            </div>
          </article>

          <article className="panel" style={{ borderLeft: '4px solid #4f46e5' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: '0.5rem' }}>
              <ShieldCheck size={20} color="#4f46e5" />
              <h2 style={{ margin: 0 }}>Security &amp; RBAC</h2>
            </div>
            <p style={{ marginBottom: '0.75rem', fontSize: 13, color: '#475569' }}>
              Every protected operation is authenticated using JWT tokens and validated by backend role guards.
            </p>
            <div style={{ background: '#f8fafc', padding: '0.75rem 1rem', borderRadius: 8, fontSize: 13, display: 'flex', flexDirection: 'column', gap: 6 }}>
              <div><strong>Authentication:</strong> {systemInfo.auth_security}</div>
              <div><strong>Secret Storage:</strong> Server-side .env (Never leaked to frontend)</div>
              <div><strong>Roles:</strong> Administrator, Business Owner, Associate</div>
            </div>
          </article>
        </section>
      )}
    </>
  )
}
