import { type FormEvent, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Download, FilePlus, Play, RefreshCw, Search, ShoppingCart, TrendingUp, Upload, UserPlus, X } from 'lucide-react'
import { api, apiResponse } from '../lib/api'
import { StatusBadge } from '../components/StatusBadge'
import LoadingState from '../components/LoadingState'
import SettingsPanel from '../components/data/SettingsPanel'
import WhatIfPanel from '../components/data/WhatIfPanel'
import ModelsPanel from '../components/data/ModelsPanel'
import {
  PurchaseOrdersTable,
  ReceivePOModal,
  ReordersRecommendationsTable
} from '../components/data/PurchaseOrdersPanel'
import { AssociatePermissionsCell, CreateUserModal } from '../components/data/UsersPermissionsPanel'
import { AddDocumentModal } from '../components/data/KnowledgePanel'
import { SalesImportModal, SalesPagination } from '../components/data/SalesImportExportPanel'
import {
  SALES_PAGE_SIZE,
  endpoints,
  filterRecords,
  formatFieldLabel,
  formatFieldValue,
  getTableColumns,
  titles,
  type ForecastMonitoring,
  type Item,
  type ProductOption,
  type ReceivingOrderState,
  type SystemInfo,
  type WhatIfResult
} from '../components/data/helpers'
import type { User } from '../types'

export default function DataPage({ kind, currentUser }: { kind: string; currentUser?: User }) {
  const [items, setItems] = useState<Item[]>([])
  const [salesPage, setSalesPage] = useState(1)
  const [salesTotal, setSalesTotal] = useState(0)
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')
  const [loading, setLoading] = useState(true)
  const [search, setSearch] = useState('')
  const [expandedOrders, setExpandedOrders] = useState<Record<string, boolean>>({})
  const [receivingOrder, setReceivingOrder] = useState<ReceivingOrderState | null>(null)
  const [permissionDrafts, setPermissionDrafts] = useState<Record<string, string[]>>({})
  const [adminBusinesses, setAdminBusinesses] = useState<Array<{ id: string | number; name: string }>>([])

  const [forecastHorizon, setForecastHorizon] = useState<number>(14)
  const [systemInfo, setSystemInfo] = useState<SystemInfo | null>(null)
  const [productsList, setProductsList] = useState<ProductOption[]>([])
  const [monitoring, setMonitoring] = useState<ForecastMonitoring | null>(null)
  const [monitoringLoading, setMonitoringLoading] = useState(false)
  const [monitoringError, setMonitoringError] = useState('')
  const [modelsRefreshKey, setModelsRefreshKey] = useState(0)

  const [showImportModal, setShowImportModal] = useState(false)
  const [showUserModal, setShowUserModal] = useState(false)
  const [showDocModal, setShowDocModal] = useState(false)
  const [actionLoading, setActionLoading] = useState(false)

  const [whatIfProduct, setWhatIfProduct] = useState<string>('')
  const [whatIfDemand, setWhatIfDemand] = useState<number>(20)
  const [whatIfPrice, setWhatIfPrice] = useState<number>(0)
  const [whatIfPromo, setWhatIfPromo] = useState<boolean>(false)
  const [whatIfLead, setWhatIfLead] = useState<number | ''>('')
  const [whatIfResult, setWhatIfResult] = useState<WhatIfResult | null>(null)
  const [simulating, setSimulating] = useState(false)

  const canManageOrders = currentUser?.role === 'business_owner' || currentUser?.role === 'admin'
  const config = titles[kind] || { title: kind, subtitle: '' }
  const loadSeqRef = useRef(0)

  const load = useCallback(async (signal?: AbortSignal) => {
    const seq = ++loadSeqRef.current
    setLoading(true)
    setError('')
    if (kind === 'models') {
      setMonitoringLoading(true)
      setMonitoringError('')
      setModelsRefreshKey((k) => k + 1)
    }
    try {
      if (kind === 'settings') {
        const info = await api<SystemInfo>('/api/system/info', { signal })
        if (!signal?.aborted && seq === loadSeqRef.current) setSystemInfo(info)
        return
      }
      const ep =
        kind === 'forecasts'
          ? `/api/forecasts?horizon_days=${forecastHorizon}`
          : kind === 'sales'
          ? `/api/sales?page=${salesPage}&page_size=${SALES_PAGE_SIZE}`
          : endpoints[kind]
      const payload = await api<Item[] | { items: Item[]; total?: number }>(ep, { signal })
      if (signal?.aborted || seq !== loadSeqRef.current) return
      const rows = Array.isArray(payload) ? payload : payload.items
      setItems(rows)
      if (kind === 'sales') {
        setSalesTotal(!Array.isArray(payload) && typeof payload.total === 'number' ? payload.total : rows.length)
      }
      if (kind === 'users') {
        setPermissionDrafts(Object.fromEntries(rows.map((row) => [String(row.id), Array.isArray(row.permissions) ? (row.permissions as string[]) : []])))
      }
      if (kind === 'models') {
        try {
          const mon = await api<ForecastMonitoring>('/api/models/monitoring?days=30&min_samples=20', { signal })
          if (!signal?.aborted && seq === loadSeqRef.current) setMonitoring(mon)
        } catch (err) {
          if (!signal?.aborted && seq === loadSeqRef.current) {
            setMonitoringError(err instanceof Error ? err.message : 'Could not load forecast monitoring')
          }
        }
      }
    } catch (err) {
      if (!signal?.aborted && seq === loadSeqRef.current) setError(err instanceof Error ? err.message : 'Could not load records')
    } finally {
      if (!signal?.aborted && seq === loadSeqRef.current) {
        setLoading(false)
        if (kind === 'models') setMonitoringLoading(false)
      }
    }
  }, [kind, forecastHorizon, salesPage])

  useEffect(() => {
    setItems([])
    setSearch('')
    setSuccess('')
    setError('')
    setExpandedOrders({})
    setReceivingOrder(null)
    setWhatIfResult(null)
    setSystemInfo(null)
    setMonitoring(null)
    setMonitoringError('')
    setSalesPage(1)
    setSalesTotal(0)
    setShowImportModal(false)
    setShowUserModal(false)
    setShowDocModal(false)
  }, [kind])

  useEffect(() => {
    const controller = new AbortController()
    void load(controller.signal)
    return () => controller.abort()
  }, [load])

  useEffect(() => {
    if (kind !== 'analytics' && kind !== 'forecasts') return
    const controller = new AbortController()
    api<{ items: ProductOption[] }>('/api/products?page_size=100', { signal: controller.signal })
      .then((r) => {
        if (controller.signal.aborted) return
        setProductsList(r.items)
        if (r.items.length) {
          setWhatIfProduct((cur) => (cur && r.items.some((p) => String(p.id) === cur) ? cur : String(r.items[0].id)))
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) setError(err instanceof Error ? err.message : 'Could not load products for simulation.')
      })
    return () => controller.abort()
  }, [kind])

  useEffect(() => {
    if (kind !== 'users' || currentUser?.role !== 'admin') return
    const controller = new AbortController()
    api<Array<{ id: string | number; name: string }>>('/api/admin/businesses', { signal: controller.signal })
      .then((rows) => { if (!controller.signal.aborted) setAdminBusinesses(rows) })
      .catch(() => {})
    return () => controller.abort()
  }, [kind, currentUser?.role])

  async function runAction(fn: () => Promise<string | void>) {
    if (actionLoading) return
    setActionLoading(true)
    setError('')
    try {
      const msg = await fn()
      if (msg) setSuccess(msg)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Operation failed')
    } finally {
      setActionLoading(false)
    }
  }

  const handleSavePermissions = (userId: string) =>
    void runAction(async () => {
      await api(`/api/users/${encodeURIComponent(userId)}/permissions`, {
        method: 'PUT',
        body: JSON.stringify({ permissions: permissionDrafts[userId] || [] })
      })
      await load()
      return 'Associate permissions saved.'
    })

  const handleReorderAction = (recId: number, status: 'approved' | 'rejected') =>
    void runAction(async () => {
      await api(`/api/reorders/${recId}/action`, { method: 'POST', body: JSON.stringify({ status }) })
      await load()
      return `Recommendation #${recId} marked as ${status}.`
    })

  const handleConvertApprovedReorders = () => {
    const approved = items.filter((r) => r.status === 'approved')
    if (!approved.length) {
      setError('Approve at least one recommendation before converting to a purchase order.')
      return
    }
    void runAction(async () => {
      const res = await api<{ created_pos: (string | number)[]; message: string }>('/api/purchase-orders/from-reorders', {
        method: 'POST',
        body: JSON.stringify({ recommendation_ids: approved.map((r) => Number(r.id)) })
      })
      await load()
      return `${res.message}. View them on the Purchase Orders page.`
    })
  }

  const handlePOStatus = (poId: string, status: string) =>
    void runAction(async () => {
      await api(`/api/purchase-orders/${poId}/status`, { method: 'POST', body: JSON.stringify({ status }) })
      await load()
      return status === 'received' ? `Purchase Order #${poId} received and inventory stock credited!` : `PO #${poId} updated to ${status}.`
    })

  const handlePOReceive = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!receivingOrder) return
    const form = new FormData(event.currentTarget)
    const receiptItems = receivingOrder.items
      .map((item) => ({
        item_id: item.id,
        received_quantity: Number(form.get(`quantity-${item.id}`) || 0),
        lot_number: String(form.get(`lot-${item.id}`) || '').trim(),
        expiry_date: String(form.get(`expiry-${item.id}`) || '') || null
      }))
      .filter((item) => item.received_quantity > 0)
    if (!receiptItems.length) { setError('Enter at least one quantity to receive.'); return }
    if (receiptItems.some((item) => !item.lot_number)) { setError('Enter a supplier lot number for every received item.'); return }
    void runAction(async () => {
      const result = await api<{ status: string }>(`/api/purchase-orders/${receivingOrder.id}/receive`, {
        method: 'POST',
        body: JSON.stringify({ items: receiptItems })
      })
      setReceivingOrder(null)
      await load()
      return `PO #${receivingOrder.id} receipt recorded (${result.status.replace('_', ' ')}). Stock and batch history updated.`
    })
  }

  const handleTrainModels = () =>
    void runAction(async () => {
      const res = await api<{ message: string; results: Array<{ model: string; mae: number; r2: number }> }>('/api/models/train', { method: 'POST' })
      await load()
      return `${res.message}! Evaluated ${res.results.length} models.`
    })

  const handleGenerateForecasts = () =>
    void runAction(async () => {
      const res = await api<{ generated: number; horizon_days: number }>('/api/forecasts/generate', {
        method: 'POST',
        body: JSON.stringify({ horizon_days: forecastHorizon })
      })
      await load()
      return `Generated ${res.generated} forecast records across catalog for ${res.horizon_days} days.`
    })

  const handleCSVUpload = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const fileInput = e.currentTarget.querySelector('input[type="file"]') as HTMLInputElement | null
    if (!fileInput?.files?.length) { setError('Please choose a CSV file.'); return }
    const formData = new FormData()
    formData.append('file', fileInput.files[0])
    void runAction(async () => {
      const res = await api<{ inserted: number; total_errors: number; errors: unknown[] }>('/api/sales/import', { method: 'POST', body: formData })
      const errs = Array.isArray(res.errors) ? res.errors : []
      setShowImportModal(false)
      await load()
      const totalErrors = res.total_errors ?? errs.length
      if (totalErrors > 0) {
        const preview = errs.slice(0, 5).map((item) => (typeof item === 'string' ? item : JSON.stringify(item))).join(' | ')
        setError(`Import failed. No rows were inserted. Errors (${totalErrors}): ${preview}${totalErrors > 5 ? ` (+${totalErrors - 5} more)` : ''}`)
        return
      }
      return `CSV imported: ${res.inserted} sales row${res.inserted === 1 ? '' : 's'} inserted.`
    })
  }

  async function handleSalesExport() {
    try {
      const response = await apiResponse('/api/sales/export')
      const url = URL.createObjectURL(await response.blob())
      const link = document.createElement('a')
      link.href = url
      link.download = 'sales.csv'
      link.click()
      window.setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not export sales CSV.')
    }
  }

  const handleCreateUser = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const form = new FormData(e.currentTarget)
    const role = String(form.get('role'))
    const rawBizId = String(form.get('business_id') ?? '').trim()
    const body = {
      email: String(form.get('email')).trim(),
      full_name: String(form.get('full_name')).trim(),
      password: String(form.get('password')),
      role,
      business_id: role === 'admin' ? null : (rawBizId || null)
    }
    void runAction(async () => {
      await api('/api/users', { method: 'POST', body: JSON.stringify(body) })
      setShowUserModal(false)
      await load()
      return `User ${body.email} created with role ${body.role}.`
    })
  }

  const handleCreateDoc = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const form = new FormData(e.currentTarget)
    const title = String(form.get('title')).trim()
    const bodyText = String(form.get('body')).trim()
    void runAction(async () => {
      await api('/api/knowledge', { method: 'POST', body: JSON.stringify({ title, body: bodyText }) })
      setShowDocModal(false)
      await load()
      return `Document "${title}" saved and indexed for RAG chatbot retrieval.`
    })
  }

  async function runWhatIfSimulation() {
    if (!whatIfProduct) { setError('Please select a product to simulate.'); return }
    setSimulating(true)
    setError('')
    try {
      const payload: Record<string, unknown> = {
        product_id: Number(whatIfProduct),
        demand_change_pct: whatIfDemand,
        price_change_pct: whatIfPrice,
        promotion: whatIfPromo
      }
      if (whatIfLead !== '') payload.lead_time_days = Number(whatIfLead)
      setWhatIfResult(await api<WhatIfResult>('/api/what-if', { method: 'POST', body: JSON.stringify(payload) }))
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Simulation failed')
    } finally {
      setSimulating(false)
    }
  }

  const filtered = useMemo(() => filterRecords(items, search), [items, search])
  const genericCols = useMemo(() => getTableColumns(filtered[0]), [filtered])

  if (kind === 'settings') {
    return (
      <SettingsPanel
        title={config.title}
        subtitle={config.subtitle}
        loading={loading}
        error={error}
        systemInfo={systemInfo}
        onRefresh={() => void load()}
      />
    )
  }

  return (
    <>
      <header className="page-header">
        <div>
          <p className="eyebrow">OPERATIONAL DATA</p>
          <h1>{config.title}</h1>
          <p>{config.subtitle}</p>
        </div>
        <div className="header-actions">
          {kind === 'forecasts' && (
            <div style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
              <div style={{ display: 'inline-flex', background: '#f1f5f9', borderRadius: 6, padding: 2 }}>
                {[7, 14, 30].map((h) => (
                  <button
                    key={h}
                    type="button"
                    onClick={() => setForecastHorizon(h)}
                    style={{
                      padding: '4px 10px',
                      fontSize: 12,
                      fontWeight: 600,
                      borderRadius: 4,
                      border: 'none',
                      background: forecastHorizon === h ? '#0f766e' : 'transparent',
                      color: forecastHorizon === h ? '#fff' : '#64748b',
                      cursor: 'pointer'
                    }}
                  >
                    {h} Days
                  </button>
                ))}
              </div>
              <button type="button" className="primary-button" onClick={handleGenerateForecasts} disabled={actionLoading}>
                <TrendingUp size={15} /> Generate Forecasts
              </button>
            </div>
          )}
          {kind === 'models' && (
            <button type="button" className="primary-button" onClick={handleTrainModels} disabled={actionLoading}>
              <Play size={15} /> {actionLoading ? 'Training Models…' : 'Train & Evaluate Models'}
            </button>
          )}
          {kind === 'reorders' && (
            <button type="button" className="primary-button" disabled={actionLoading} onClick={handleConvertApprovedReorders}>
              <ShoppingCart size={16} /> Convert to Purchase Order
            </button>
          )}
          {kind === 'sales' && (
            <>
              <button type="button" className="secondary-button" onClick={() => setShowImportModal(true)}>
                <Upload size={16} /> Import CSV
              </button>
              <button type="button" className="secondary-button" onClick={() => void handleSalesExport()}>
                <Download size={16} /> Export CSV
              </button>
            </>
          )}
          {kind === 'users' && currentUser?.role === 'admin' && (
            <button type="button" className="primary-button" onClick={() => setShowUserModal(true)}>
              <UserPlus size={16} /> Add User
            </button>
          )}
          {kind === 'knowledge' && (
            <button type="button" className="primary-button" onClick={() => setShowDocModal(true)}>
              <FilePlus size={16} /> Add Policy Document
            </button>
          )}
          <button type="button" className="secondary-button" onClick={() => void load()}>
            <RefreshCw size={16} /> Refresh
          </button>
        </div>
      </header>

      {success && (
        <div className="insight-strip" style={{ marginBottom: 16 }}>
          <span>{success}</span>
          <button type="button" className="icon-button" aria-label="Dismiss success message" onClick={() => setSuccess('')}><X size={14} /></button>
        </div>
      )}
      {error && <div className="error-state" role="alert" style={{ marginBottom: 16 }}>{error}</div>}

      {kind === 'analytics' && (
        <WhatIfPanel
          productsList={productsList}
          whatIfProduct={whatIfProduct}
          setWhatIfProduct={setWhatIfProduct}
          whatIfDemand={whatIfDemand}
          setWhatIfDemand={setWhatIfDemand}
          whatIfPrice={whatIfPrice}
          setWhatIfPrice={setWhatIfPrice}
          whatIfPromo={whatIfPromo}
          setWhatIfPromo={setWhatIfPromo}
          whatIfLead={whatIfLead}
          setWhatIfLead={setWhatIfLead}
          whatIfResult={whatIfResult}
          simulating={simulating}
          onRunSimulation={() => void runWhatIfSimulation()}
        />
      )}

      {kind === 'models' && (
        <ModelsPanel
          items={items}
          monitoring={monitoring}
          monitoringLoading={monitoringLoading}
          monitoringError={monitoringError}
          refreshKey={modelsRefreshKey}
        />
      )}

      <section className="panel table-panel">
        <div className="table-toolbar">
          <div className="search">
            <Search size={16} />
            <input aria-label="Search records" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search records…" />
          </div>
          <span>{filtered.length} records</span>
        </div>

        {loading ? (
          <LoadingState label="Loading records…" />
        ) : !filtered.length ? (
          <div className="empty-state">No records match the current view.</div>
        ) : kind === 'reorders' ? (
          <ReordersRecommendationsTable items={filtered} actionLoading={actionLoading} onAction={handleReorderAction} />
        ) : kind === 'orders' ? (
          <PurchaseOrdersTable
            items={filtered}
            canManageOrders={canManageOrders}
            actionLoading={actionLoading}
            expandedOrders={expandedOrders}
            onToggleExpand={(poId) => setExpandedOrders((prev) => ({ ...prev, [poId]: !prev[poId] }))}
            onUpdateStatus={handlePOStatus}
            onOpenReceive={setReceivingOrder}
          />
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  {genericCols.map((key) => <th key={key}>{formatFieldLabel(key)}</th>)}
                  {kind === 'users' && currentUser?.role === 'business_owner' && <th>Associate permissions</th>}
                </tr>
              </thead>
              <tbody>
                {filtered.map((item, index) => (
                  <tr key={String(item.id ?? index)}>
                    {genericCols.map((key) => (
                      <td key={key}>
                        {key === 'risk_level' || key === 'status' || key === 'severity' || key === 'role'
                          ? <StatusBadge value={String(item[key] ?? '')} />
                          : formatFieldValue(item[key], key)}
                      </td>
                    ))}
                    {kind === 'users' && currentUser?.role === 'business_owner' && (
                      <td>
                        <AssociatePermissionsCell
                          userId={String(item.id)}
                          role={item.role}
                          permissionDrafts={permissionDrafts}
                          setPermissionDrafts={setPermissionDrafts}
                          actionLoading={actionLoading}
                          onSave={handleSavePermissions}
                        />
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {kind === 'sales' && (
          <SalesPagination
            salesPage={salesPage}
            salesTotal={salesTotal}
            loading={loading}
            onPrev={() => setSalesPage((p) => Math.max(1, p - 1))}
            onNext={() => setSalesPage((p) => p + 1)}
          />
        )}
      </section>

      <ReceivePOModal order={receivingOrder} actionLoading={actionLoading} onClose={() => setReceivingOrder(null)} onSubmit={handlePOReceive} />
      <SalesImportModal open={showImportModal} actionLoading={actionLoading} onClose={() => setShowImportModal(false)} onSubmit={handleCSVUpload} />
      <CreateUserModal open={showUserModal} currentUser={currentUser} adminBusinesses={adminBusinesses} actionLoading={actionLoading} onClose={() => setShowUserModal(false)} onSubmit={handleCreateUser} />
      <AddDocumentModal open={showDocModal} actionLoading={actionLoading} onClose={() => setShowDocModal(false)} onSubmit={handleCreateDoc} />
    </>
  )
}
