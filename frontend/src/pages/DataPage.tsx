import { type FormEvent, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Download, FilePlus, Pencil, Play, Plus, RefreshCw, Search, TrendingUp, Upload, UserPlus, X } from 'lucide-react'
import { api, apiResponse, invalidateApiCache } from '../lib/api'
import { StatusBadge } from '../components/StatusBadge'
import LoadingState from '../components/LoadingState'
import SettingsPanel from '../components/data/SettingsPanel'
import WhatIfPanel from '../components/data/WhatIfPanel'
import ModelsPanel from '../components/data/ModelsPanel'
import ForecastPanel from '../components/data/ForecastPanel'
import SupplierModal from '../components/data/SupplierModal'
import {
  CreatePOModal,
  PurchaseOrdersTable,
  ReceivePOModal
} from '../components/data/PurchaseOrdersPanel'
import {
  AssociatesTable,
  CreateUserModal,
  EditAssociatePermissionsModal,
  EnrollAssociateModal
} from '../components/data/UsersPermissionsPanel'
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
import type { AssociateUser, ForecastRow, Supplier, User } from '../types'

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
  const [adminBusinesses, setAdminBusinesses] = useState<Array<{ id: string | number; name: string }>>([])

  const [forecastHorizon, setForecastHorizon] = useState<number>(14)
  const [forecastsRefreshKey, setForecastsRefreshKey] = useState(0)
  const [systemInfo, setSystemInfo] = useState<SystemInfo | null>(null)
  const [productsList, setProductsList] = useState<ProductOption[]>([])
  const [monitoring, setMonitoring] = useState<ForecastMonitoring | null>(null)
  const [monitoringLoading, setMonitoringLoading] = useState(false)
  const [monitoringError, setMonitoringError] = useState('')
  const [modelsRefreshKey, setModelsRefreshKey] = useState(0)

  const [showImportModal, setShowImportModal] = useState(false)
  const [showUserModal, setShowUserModal] = useState(false)
  const [showEnrollModal, setShowEnrollModal] = useState(false)
  const [editingAssociate, setEditingAssociate] = useState<AssociateUser | null>(null)
  const [showDocModal, setShowDocModal] = useState(false)
  const [showSupplierModal, setShowSupplierModal] = useState(false)
  const [editingSupplier, setEditingSupplier] = useState<Supplier | null>(null)
  const [showCreatePOModal, setShowCreatePOModal] = useState(false)
  const [actionLoading, setActionLoading] = useState(false)

  const [whatIfProduct, setWhatIfProduct] = useState<string>('')
  const [whatIfDemand, setWhatIfDemand] = useState<number>(20)
  const [whatIfPrice, setWhatIfPrice] = useState<number>(0)
  const [whatIfPromo, setWhatIfPromo] = useState<boolean>(false)
  const [whatIfLead, setWhatIfLead] = useState<number | ''>('')
  const [whatIfResult, setWhatIfResult] = useState<WhatIfResult | null>(null)
  const [simulating, setSimulating] = useState(false)

  const isBusinessOwner = currentUser?.role === 'business_owner'
  const canManageOrders = isBusinessOwner || currentUser?.role === 'admin'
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
          : kind === 'users' && isBusinessOwner
          ? '/api/business/associates'
          : endpoints[kind]
      const payload = await api<Item[] | { items: Item[]; total?: number }>(ep, { signal })
      if (signal?.aborted || seq !== loadSeqRef.current) return
      const rows = Array.isArray(payload) ? payload : payload.items
      setItems(rows)
      if (kind === 'sales') {
        setSalesTotal(!Array.isArray(payload) && typeof payload.total === 'number' ? payload.total : rows.length)
      }
      if (kind === 'forecasts') {
        setForecastsRefreshKey((k) => k + 1)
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
  }, [kind, forecastHorizon, salesPage, isBusinessOwner])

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
    setShowEnrollModal(false)
    setEditingAssociate(null)
    setShowDocModal(false)
    setShowSupplierModal(false)
    setEditingSupplier(null)
    setShowCreatePOModal(false)
  }, [kind])

  useEffect(() => {
    const controller = new AbortController()
    void load(controller.signal)
    return () => controller.abort()
  }, [load])

  useEffect(() => {
    if (kind !== 'analytics') return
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

  const handleToggleAssociateStatus = (associate: AssociateUser) =>
    void runAction(async () => {
      const nextActive = !associate.is_active
      await api(`/api/business/associates/${encodeURIComponent(String(associate.id))}/status`, {
        method: 'PUT',
        body: JSON.stringify({ is_active: nextActive })
      })
      await load()
      return `Associate "${associate.full_name}" ${nextActive ? 'enabled' : 'disabled'}.`
    })

  const handlePOStatus = (poId: string, status: string, label?: string) =>
    void runAction(async () => {
      await api(`/api/purchase-orders/${poId}/status`, { method: 'POST', body: JSON.stringify({ status }) })
      await load()
      const poLabel = label || `PO #${poId}`
      return status === 'cancelled' ? `${poLabel} cancelled.` : `${poLabel} updated to ${status}.`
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
      const poLabel = receivingOrder.po_number || `PO #${receivingOrder.id}`
      setReceivingOrder(null)
      await load()
      return `${poLabel} receipt recorded (${result.status.replace('_', ' ')}). Stock and batch history updated.`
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
              <div style={{ display: 'inline-flex', background: '#edf5f0', borderRadius: 6, padding: 2 }}>
                {[7, 14, 30].map((h) => (
                  <button
                    key={h}
                    type="button"
                    aria-pressed={forecastHorizon === h}
                    onClick={() => setForecastHorizon(h)}
                    style={{
                      padding: '5px 11px',
                      fontSize: 12,
                      fontWeight: 600,
                      borderRadius: 4,
                      border: 'none',
                      background: forecastHorizon === h ? '#0f766e' : 'transparent',
                      color: forecastHorizon === h ? '#fff' : '#52645c',
                      cursor: 'pointer'
                    }}
                  >
                    {h} Days
                  </button>
                ))}
              </div>
              <button type="button" className="primary-button" onClick={handleGenerateForecasts} disabled={actionLoading}>
                <TrendingUp size={15} /> {actionLoading ? 'Generating…' : 'Generate Forecast'}
              </button>
            </div>
          )}
          {kind === 'models' && (
            <button type="button" className="primary-button" onClick={handleTrainModels} disabled={actionLoading}>
              <Play size={15} /> {actionLoading ? 'Training Models…' : 'Train & Evaluate Models'}
            </button>
          )}
          {kind === 'suppliers' && canManageOrders && (
            <button
              type="button"
              className="primary-button"
              onClick={() => {
                setEditingSupplier(null)
                setShowSupplierModal(true)
              }}
            >
              <Plus size={16} /> Add Supplier
            </button>
          )}
          {kind === 'orders' && canManageOrders && (
            <button type="button" className="primary-button" onClick={() => setShowCreatePOModal(true)}>
              <Plus size={16} /> Create Purchase Order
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
          {kind === 'users' && isBusinessOwner && (
            <button type="button" className="primary-button" onClick={() => setShowEnrollModal(true)}>
              <UserPlus size={16} /> Enroll User
            </button>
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

      {kind === 'forecasts' ? (
        <ForecastPanel
          items={items as unknown as ForecastRow[]}
          horizonDays={forecastHorizon}
          loading={loading}
          refreshKey={forecastsRefreshKey}
        />
      ) : (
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
          ) : kind === 'suppliers' ? (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Supplier</th>
                    <th>Contact</th>
                    <th>Lead Time</th>
                    <th>Min Order Qty</th>
                    <th>Reliability</th>
                    <th>Products</th>
                    {canManageOrders && <th>Actions</th>}
                  </tr>
                </thead>
                <tbody>
                  {filtered.map((item, idx) => {
                    const supplier = item as unknown as Supplier
                    const moq = supplier.minimum_order_quantity ?? supplier.min_order_quantity ?? 1
                    const reliability = typeof supplier.reliability_score === 'number' && Number.isFinite(supplier.reliability_score)
                      ? `${Math.round(supplier.reliability_score * 100)}%`
                      : '—'
                    return (
                      <tr key={String(supplier.id ?? idx)}>
                        <td>
                          <strong>{supplier.name}</strong>
                          {supplier.gstin ? <small>GSTIN: {supplier.gstin}</small> : null}
                        </td>
                        <td>
                          <div>{supplier.phone || '—'}</div>
                          {supplier.email ? <small>{supplier.email}</small> : null}
                        </td>
                        <td>{supplier.lead_time_days ?? 0} days</td>
                        <td>{Number(moq).toLocaleString('en-IN')}</td>
                        <td>{reliability}</td>
                        <td>{typeof supplier.product_count === 'number' ? supplier.product_count.toLocaleString('en-IN') : '—'}</td>
                        {canManageOrders && (
                          <td>
                            <button
                              type="button"
                              className="btn-sm btn-approve"
                              onClick={() => {
                                setEditingSupplier(supplier)
                                setShowSupplierModal(true)
                              }}
                            >
                              <Pencil size={13} /> Edit
                            </button>
                          </td>
                        )}
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          ) : kind === 'users' && isBusinessOwner ? (
            <AssociatesTable
              associates={filtered as unknown as AssociateUser[]}
              actionLoading={actionLoading}
              onEditPermissions={(assoc) => setEditingAssociate(assoc)}
              onToggleStatus={handleToggleAssociateStatus}
            />
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    {genericCols.map((key) => <th key={key}>{formatFieldLabel(key)}</th>)}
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
      )}

      <SupplierModal
        open={showSupplierModal}
        supplier={editingSupplier}
        onClose={() => {
          setShowSupplierModal(false)
          setEditingSupplier(null)
        }}
        onSaved={(message) => {
          setShowSupplierModal(false)
          setEditingSupplier(null)
          invalidateApiCache('/api/suppliers')
          setSuccess(message)
          void load()
        }}
      />
      <CreatePOModal
        open={showCreatePOModal}
        onClose={() => setShowCreatePOModal(false)}
        onCreated={(message) => {
          setShowCreatePOModal(false)
          setSuccess(message)
          void load()
        }}
      />
      <ReceivePOModal order={receivingOrder} actionLoading={actionLoading} onClose={() => setReceivingOrder(null)} onSubmit={handlePOReceive} />
      <SalesImportModal open={showImportModal} actionLoading={actionLoading} onClose={() => setShowImportModal(false)} onSubmit={handleCSVUpload} />
      <EnrollAssociateModal
        open={showEnrollModal}
        onClose={() => setShowEnrollModal(false)}
        onEnrolled={(message) => {
          setShowEnrollModal(false)
          setSuccess(message)
          void load()
        }}
      />
      <EditAssociatePermissionsModal
        associate={editingAssociate}
        onClose={() => setEditingAssociate(null)}
        onSaved={(message) => {
          setEditingAssociate(null)
          setSuccess(message)
          void load()
        }}
      />
      <CreateUserModal open={showUserModal} currentUser={currentUser} adminBusinesses={adminBusinesses} actionLoading={actionLoading} onClose={() => setShowUserModal(false)} onSubmit={handleCreateUser} />
      <AddDocumentModal open={showDocModal} actionLoading={actionLoading} onClose={() => setShowDocModal(false)} onSubmit={handleCreateDoc} />
    </>
  )
}
