import { handleTabNavigation } from '../lib/tabNavigation'
import { parseApiDate } from '../lib/format'
import { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Activity, Database, Download, RefreshCw, ShieldCheck, Trash2, UserPlus, Users, X } from 'lucide-react'
import { api, cachedGet } from '../lib/api'
import type { User } from '../types'
import ErrorBoundary from '../components/ErrorBoundary'

type Overview = { counts?: Record<string, number>; active_accounts?: number; sales_revenue?: number; database_engine?: string; database_bytes?: number | null }
type AdminSlice = 'overview' | 'businesses' | 'accounts' | 'alerts' | 'activity'

const SLICE_LABELS: Record<AdminSlice, string> = {
  overview: 'overview',
  businesses: 'business workspaces',
  accounts: 'accounts',
  alerts: 'alerts',
  activity: 'activity log',
}

function slicesForTab(tab: AdminTab): AdminSlice[] {
  if (tab === 'overview') return ['overview']
  if (tab === 'businesses') return ['businesses']
  if (tab === 'accounts') return ['accounts', 'businesses']
  if (tab === 'alerts') return ['alerts']
  return ['activity']
}
type Account = { id: string; email: string; full_name: string; role: User['role']; is_active: boolean; created_at: string; business_id: string | null; business_name: string | null; audit_events: number; inventory_movements: number; chat_conversations: number; purchase_orders: number }
type ActivityEvent = { id: number; actor: string; actor_email: string; action: string; entity: string; entity_id: string; details: Record<string, unknown>; created_at: string }
type BusinessRow = { id: string; name: string; business_type: string; master_database_name: string; local_database_name: string | null; owner_email: string; owner_phone?: string | null; owner_personal_email?: string | null; phone?: string | null; address?: string | null; is_active: boolean; created_at: string; accounts: number; products: number; sales: number }
type AlertRow = { id: string; severity: 'critical' | 'warning' | 'info'; business_id: string; business_name: string; kind: string; count: number }
type AdminTab = 'overview' | 'businesses' | 'accounts' | 'alerts' | 'activity'
type Draft = { role: User['role']; is_active: boolean; business_id: string | null }

const resources: [string, string][] = [
  ['businesses', 'Business workspaces'], ['products', 'Products'], ['sales', 'Sales transactions'], ['inventory_movements', 'Inventory movements'], ['batches', 'Inventory batches'],
  ['suppliers', 'Suppliers'], ['categories', 'Categories'], ['purchase_orders', 'Purchase orders'], ['purchase_order_items', 'Purchase order items'],
  ['forecasts', 'Forecast records'], ['reorder_recommendations', 'Reorder recommendations'], ['waste_predictions', 'Waste predictions'], ['expiry_alerts', 'Expiry alerts'],
  ['knowledge_documents', 'Knowledge documents'], ['knowledge_chunks', 'Knowledge chunks'], ['chat_conversations', 'Assistant conversations'], ['chat_messages', 'Assistant messages'], ['audit_events', 'Audit events'], ['model_runs', 'Model runs'],
]
function readableDate(value: string) { const date = parseApiDate(value); return Number.isNaN(date.valueOf()) ? value : date.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) }
function formatBytes(bytes: number | null) {
  if (bytes === null) return 'Unavailable'
  if (bytes < 1024) return `${bytes} B`
  const units = ['KB', 'MB', 'GB', 'TB']; let size = bytes / 1024; let unit = 0
  while (size >= 1024 && unit < units.length - 1) { size /= 1024; unit++ }
  return `${size.toFixed(size < 10 ? 1 : 0)} ${units[unit]}`
}

export default function AdminPage({ currentUser }: { currentUser: User }) {
  const [tab, setTab] = useState<AdminTab>('overview')
  const [overview, setOverview] = useState<Overview | null>(null)
  const [accounts, setAccounts] = useState<Account[]>([])
  const [businesses, setBusinesses] = useState<BusinessRow[]>([])
  const [events, setEvents] = useState<ActivityEvent[]>([])
  const [alerts, setAlerts] = useState<AlertRow[]>([])
  const [drafts, setDrafts] = useState<Record<string, Draft>>({})
  const [query, setQuery] = useState('')
  const [showCreate, setShowCreate] = useState(false)
  const [showBusinessForm, setShowBusinessForm] = useState(false)
  const [busy, setBusy] = useState(false)
  const [pageLoading, setPageLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [personalEmail, setPersonalEmail] = useState('')
  const [emailCode, setEmailCode] = useState('')
  const [emailCodeSent, setEmailCodeSent] = useState(false)
  const [verifiedPersonalEmail, setVerifiedPersonalEmail] = useState('')
  const [confirmSeed, setConfirmSeed] = useState(false)
  const [systemInfo, setSystemInfo] = useState<{ is_production?: boolean } | null>(null)
  const [sliceErrors, setSliceErrors] = useState<Partial<Record<AdminSlice, string>>>({})
  const loadedSlicesRef = useRef<Set<AdminSlice>>(new Set())
  const sliceSeqRef = useRef<Record<AdminSlice, number>>({
    overview: 0,
    businesses: 0,
    accounts: 0,
    alerts: 0,
    activity: 0,
  })
  const sliceAbortRef = useRef<Partial<Record<AdminSlice, AbortController>>>({})

  useEffect(() => {
    const controller = new AbortController()
    cachedGet<{ is_production?: boolean }>('/api/system/info', 30_000, controller.signal)
      .then(info => {
        if (!controller.signal.aborted) setSystemInfo(info)
      })
      .catch(() => {
        if (!controller.signal.aborted) setSystemInfo(null)
      })
    return () => controller.abort()
  }, [])

  useEffect(() => {
    const abortRefs = sliceAbortRef.current
    return () => {
      Object.values(abortRefs).forEach(controller => controller?.abort())
    }
  }, [])

  useEffect(() => {
    if (!confirmSeed) return
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !busy) setConfirmSeed(false)
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [confirmSeed, busy])

function sanitizeError(e: unknown, fallback: string): string {
  if (e instanceof Error) {
    const msg = e.message
    if (
      msg.includes('psycopg') ||
      msg.includes('UndefinedColumn') ||
      msg.includes('UndefinedTable') ||
      msg.includes('syntax error at') ||
      msg.includes('OperationalError') ||
      msg.includes('ProgrammingError') ||
      msg.includes('SQLAlchemy') ||
      /\brelation "[^"]+" does not exist/i.test(msg) ||
      /\bcolumn [^\s]+ does not exist/i.test(msg)
    ) {
      return 'Database service is initializing or temporarily busy. Please refresh in a moment.'
    }
    return msg
  }
  return fallback
}

  const loadSlices = useCallback(async (slices: AdminSlice[], force = false) => {
    const targets = Array.from(new Set(slices)).filter(slice => force || !loadedSlicesRef.current.has(slice))
    if (targets.length === 0) return

    setError('')
    setSliceErrors(prev => {
      const next = { ...prev }
      for (const slice of targets) delete next[slice]
      return next
    })

    const jobs = targets.map(async (slice): Promise<{ slice: AdminSlice; stale: boolean; error?: string }> => {
      sliceAbortRef.current[slice]?.abort()
      const controller = new AbortController()
      sliceAbortRef.current[slice] = controller
      const seq = ++sliceSeqRef.current[slice]

      const isStale = () => seq !== sliceSeqRef.current[slice] || controller.signal.aborted
      try {
        if (slice === 'overview') {
          const data = await api<Overview>('/api/admin/overview', { signal: controller.signal })
          if (isStale()) return { slice, stale: true }
          setOverview(data)
        } else if (slice === 'accounts') {
          const data = await api<Account[]>('/api/admin/accounts', { signal: controller.signal })
          if (isStale()) return { slice, stale: true }
          setAccounts(data)
          setDrafts(Object.fromEntries(data.map(user => [user.id, { role: user.role, is_active: user.is_active, business_id: user.business_id }])))
        } else if (slice === 'businesses') {
          const data = await api<BusinessRow[]>('/api/admin/businesses', { signal: controller.signal })
          if (isStale()) return { slice, stale: true }
          setBusinesses(data)
        } else if (slice === 'alerts') {
          const data = await api<AlertRow[]>('/api/admin/notifications', { signal: controller.signal })
          if (isStale()) return { slice, stale: true }
          setAlerts(data)
        } else {
          const data = await api<ActivityEvent[]>('/api/admin/activity?limit=100', { signal: controller.signal })
          if (isStale()) return { slice, stale: true }
          setEvents(data)
        }
        loadedSlicesRef.current.add(slice)
        return { slice, stale: false }
      } catch (reason) {
        if (isStale()) return { slice, stale: true }
        if (slice === 'overview') setOverview(null)
        else if (slice === 'accounts') {
          // Do not leave actionable account rows visible after a failed refresh.
          setAccounts([])
          setDrafts({})
        } else if (slice === 'businesses') setBusinesses([])
        else if (slice === 'alerts') setAlerts([])
        else setEvents([])
        return {
          slice,
          stale: false,
          error: sanitizeError(reason, 'Administrator services are temporarily unavailable.')
        }
      }
    })

    const results = await Promise.all(jobs)
    const activeUpdates = results.filter(r => !r.stale)
    if (activeUpdates.length > 0) {
      setSliceErrors(prev => {
        const next = { ...prev }
        for (const r of activeUpdates) {
          if (r.error) next[r.slice] = r.error
          else delete next[r.slice]
        }
        return next
      })
    }
    setPageLoading(false)
  }, [])

  useEffect(() => {
    void loadSlices(['overview', ...slicesForTab(tab)])
  }, [tab, loadSlices])

  const combinedLoadError = useMemo(() => {
    const entries = (Object.entries(sliceErrors) as Array<[AdminSlice, string | undefined]>).filter(
      (entry): entry is [AdminSlice, string] => Boolean(entry[1])
    )
    if (!entries.length) return ''
    return entries.map(([slice, msg]) => `${SLICE_LABELS[slice]}: ${msg}`).join(' · ')
  }, [sliceErrors])

  const visibleAccounts = useMemo(() => accounts.filter(user => `${user.full_name} ${user.email} ${user.role}`.toLowerCase().includes(query.toLowerCase())), [accounts, query])

  async function createAccount(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError(''); setNotice('')
    const formElement = event.currentTarget; const form = new FormData(formElement)
    try {
      const role = String(form.get('role'))
      const rawBizId = String(form.get('business_id') ?? '').trim()
      await api('/api/users', { method: 'POST', body: JSON.stringify({ full_name: String(form.get('full_name')).trim(), email: String(form.get('email')).trim(), password: String(form.get('password')), role, business_id: role === 'admin' ? null : (rawBizId || null) }) })
      formElement.reset(); setShowCreate(false); setNotice('Account created.'); loadedSlicesRef.current.delete('activity'); await loadSlices(['overview', 'accounts'], true)
    } catch (e) { setError(e instanceof Error ? e.message : 'Could not create account.') }
    finally { setBusy(false) }
  }

  async function saveAccount(account: Account) {
    const draft = drafts[account.id]
    if (!draft) return
    setBusy(true); setError(''); setNotice('')
    try {
      await api(`/api/admin/users/${account.id}`, { method: 'PUT', body: JSON.stringify(draft) })
      setNotice(`Access updated for ${account.full_name}.`); loadedSlicesRef.current.delete('activity'); await loadSlices(['overview', 'accounts'], true)
    } catch (e) { setError(e instanceof Error ? e.message : 'Could not update account access.') }
    finally { setBusy(false) }
  }

  async function createBusiness(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError(''); setNotice('')
    const formElement = event.currentTarget; const form = new FormData(formElement)
    try {
      if (personalEmail.trim().toLowerCase() !== verifiedPersonalEmail.toLowerCase() || !emailCode) throw new Error('Verify the owner personal email before creating this workspace.')
      await api('/api/admin/businesses', { method: 'POST', body: JSON.stringify({ name: String(form.get('business_name')).trim(), business_type: String(form.get('business_type')), owner_name: String(form.get('owner_name')).trim(), owner_email: String(form.get('owner_email')).trim(), owner_personal_email: personalEmail.trim(), owner_phone: String(form.get('owner_phone')).trim(), phone: String(form.get('business_phone')).trim(), address: String(form.get('business_address')).trim(), email_verification_code: emailCode, owner_password: String(form.get('owner_password')) }) })
      formElement.reset(); setShowBusinessForm(false); setNotice('Business workspace and owner account created.'); loadedSlicesRef.current.delete('accounts'); loadedSlicesRef.current.delete('activity'); await loadSlices(['overview', 'businesses'], true)
      setPersonalEmail(''); setEmailCode(''); setEmailCodeSent(false); setVerifiedPersonalEmail('')
    } catch (e) { setError(e instanceof Error ? e.message : 'Could not create business workspace.') }
    finally { setBusy(false) }
  }

  async function seedDemoData() {
    setConfirmSeed(false)
    setBusy(true); setError(''); setNotice('')
    try {
      const res = await api<{ ok: boolean; message: string }>('/api/admin/seed', { method: 'POST' })
      setNotice(res.message || 'Demo test data seeded successfully!')
      loadedSlicesRef.current.clear()
      await loadSlices(['overview', ...slicesForTab(tab)], true)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not seed test data.')
    } finally {
      setBusy(false)
    }
  }

  async function sendOwnerCode() {
    if (!personalEmail.trim()) { setError('Enter the owner personal email first.'); return }
    setBusy(true); setError(''); setNotice('')
    try {
      const res = await api<{ ok: boolean; dev_code?: string; message?: string }>('/api/admin/businesses/owner-email-code', {
        method: 'POST',
        body: JSON.stringify({ email: personalEmail.trim() }),
      })
      setEmailCodeSent(true)
      setVerifiedPersonalEmail('')
      if (res.dev_code) {
        setEmailCode(res.dev_code)
        setNotice(res.message || `Code: ${res.dev_code} (Auto-filled for setup)`)
      } else {
        setNotice(res.message || 'Verification code sent to the owner personal email.')
      }
    } catch (e) { setError(e instanceof Error ? e.message : 'Could not send the email verification code.') }
    finally { setBusy(false) }
  }

  async function verifyOwnerCode() {
    setBusy(true); setError(''); setNotice('')
    try {
      await api('/api/admin/businesses/verify-owner-email', { method: 'POST', body: JSON.stringify({ email: personalEmail.trim(), code: emailCode }) })
      setVerifiedPersonalEmail(personalEmail.trim()); setNotice('Owner personal email verified.')
    } catch (e) { setError(e instanceof Error ? e.message : 'Could not verify the email code.') }
    finally { setBusy(false) }
  }

  async function toggleBusiness(business: BusinessRow) {
    setBusy(true); setError(''); setNotice('')
    try {
      await api(`/api/admin/businesses/${business.id}`, { method: 'PUT', body: JSON.stringify({ is_active: !business.is_active }) })
      setNotice(`${business.name} ${business.is_active ? 'suspended' : 'reactivated'}.`); loadedSlicesRef.current.delete('alerts'); loadedSlicesRef.current.delete('activity'); await loadSlices(['overview', 'businesses'], true)
    } catch (e) { setError(e instanceof Error ? e.message : 'Could not update workspace status.') }
    finally { setBusy(false) }
  }

  async function deleteBusiness(business: BusinessRow) {
    if (busy || !window.confirm(`Permanently delete ${business.name} and all of its accounts, inventory, sales, receipts, and operational history? This cannot be undone.`)) return
    setBusy(true); setError(''); setNotice('')
    try {
      await api(`/api/admin/businesses/${business.id}`, { method: 'DELETE' })
      setNotice(`${business.name} and its workspace data were permanently deleted.`); loadedSlicesRef.current.delete('accounts'); loadedSlicesRef.current.delete('alerts'); loadedSlicesRef.current.delete('activity'); await loadSlices(['overview', 'businesses'], true)
    } catch (e) { setError(e instanceof Error ? e.message : 'Could not delete the business workspace.') }
    finally { setBusy(false) }
  }

  async function setBusinessType(business: BusinessRow, business_type: string) {
    setBusy(true); setError(''); setNotice('')
    try {
      await api(`/api/admin/businesses/${business.id}`, { method: 'PUT', body: JSON.stringify({ is_active: business.is_active, business_type }) })
      setNotice(`${business.name} now uses the ${business_type} catalog mapping.`); loadedSlicesRef.current.delete('activity'); await loadSlices(['businesses'], true)
    } catch (e) { setError(e instanceof Error ? e.message : 'Could not update business type.') }
    finally { setBusy(false) }
  }

  async function deleteAccount(account: Account) {
    if (account.id === currentUser.id || busy) return
    const confirmed = window.confirm(`Permanently delete ${account.full_name} (${account.email})? Their sign-in, sessions, permissions, and assistant conversations will be deleted. Shared business inventory, orders, receipts, and audit history will remain, with this account detached from those records. This cannot be undone.`)
    if (!confirmed) return
    setBusy(true); setError(''); setNotice('')
    try {
      await api(`/api/admin/accounts/${account.id}`, { method: 'DELETE' })
      setAccounts(prev => prev.filter(row => row.id !== account.id))
      setDrafts(prev => { const next = { ...prev }; delete next[account.id]; return next })
      setNotice(`Account ${account.email} was permanently deleted.`); loadedSlicesRef.current.delete('activity'); await loadSlices(['overview', 'accounts'], true)
    } catch (e) { setError(e instanceof Error ? e.message : 'Could not delete account.') }
    finally { setBusy(false) }
  }

  function exportActivity() {
    const csvCell = (value: unknown) => {
      let str = String(value ?? '')
      if (/^[=+\-@\t\r]/.test(str)) {
        str = `'${str}`
      }
      return `"${str.replaceAll('"', '""')}"`
    }
    const header = ['timestamp', 'actor', 'email', 'action', 'entity', 'entity_id', 'details']
    const rows = events.map(row => [row.created_at, row.actor, row.actor_email, row.action, row.entity, row.entity_id, JSON.stringify(row.details ?? {})])
    const csv = [header, ...rows].map(row => row.map(csvCell).join(',')).join('\r\n')
    const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }))
    const link = document.createElement('a'); link.href = url; link.download = 'stockwise-audit-activity.csv'; link.click()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  }

  const counts = overview?.counts ?? {}
  const totalRecords = overview ? Object.entries(counts).filter(([key]) => key !== 'accounts').reduce((sum, [, count]) => sum + (count ?? 0), 0) : 0
  const displayedError = error || combinedLoadError

  return <ErrorBoundary><div className="admin-page">
    <header className="page-header">
      <div><p className="eyebrow">CENTRAL ACCESS · CROSS-BUSINESS OVERSIGHT</p><h1>Super Administrator</h1><p>Oversee every business workspace, account, resource, and operational alert.</p></div>
      <div className="header-actions">
        <span className="admin-identity"><ShieldCheck size={15}/>{currentUser.email}</span>
        {systemInfo?.is_production === false && (
          <button type="button" className="secondary-button" onClick={() => setConfirmSeed(true)} disabled={busy} title="Seed complete demo workspace, products, suppliers, and sales history"><Database size={15}/>Seed demo data</button>
        )}
        <button type="button" className="secondary-button" onClick={() => { setBusy(true); loadedSlicesRef.current.clear(); void loadSlices(['overview', ...slicesForTab(tab)], true).finally(() => setBusy(false)) }} disabled={busy}><RefreshCw size={15} className={busy ? 'animate-spin' : ''}/>Refresh</button>
      </div>
    </header>
    {pageLoading && <p role="status" className="subtle-text">Loading administrator data…</p>}
    {displayedError && <div className="error-state" role="alert">{displayedError}</div>}{notice && <div className="studio-notice" role="status">{notice}<button type="button" className="text-action" onClick={() => setNotice('')}>Dismiss</button></div>}
    {overview && <section className="admin-kpis">
      <article className="admin-stat"><span className="admin-stat-icon"><Users size={17}/></span><div><small>Business workspaces</small><strong>{(counts.businesses ?? 0).toLocaleString()}</strong><span>{loadedSlicesRef.current.has('businesses') ? `${businesses.filter(b => b.is_active).length} active branches` : 'Platform-wide workspaces'}</span></div></article>
      <article className="admin-stat"><span className="admin-stat-icon mint"><ShieldCheck size={17}/></span><div><small>Active accounts</small><strong>{(overview.active_accounts ?? 0).toLocaleString()}</strong><span>{(counts.accounts ?? 0).toLocaleString()} across all businesses</span></div></article>
      <article className="admin-stat"><span className="admin-stat-icon blue"><Database size={17}/></span><div><small>Records managed</small><strong>{totalRecords.toLocaleString()}</strong><span>Across {resources.length} resource types</span></div></article>
      <article className="admin-stat"><span className="admin-stat-icon orange"><Activity size={17}/></span><div><small>Recorded sales value</small><strong>₹{(overview.sales_revenue ?? 0).toLocaleString('en-IN')}</strong><span>{(counts.sales ?? 0).toLocaleString()} transactions</span></div></article>
      <article className="admin-stat"><span className="admin-stat-icon"><Database size={17}/></span><div><small>Database footprint</small><strong>{formatBytes(overview.database_bytes ?? null)}</strong><span>{(overview.database_engine ?? 'unknown').toUpperCase()}</span></div></article>
    </section>}
    <section className="admin-workspace">
      <div className="admin-tabs" role="tablist" onKeyDown={handleTabNavigation} aria-label="Administrator sections">
        {([['overview', 'Overview'], ['businesses', 'Businesses'], ['accounts', 'Accounts & access'], ['alerts', `Alerts${alerts.length ? ` · ${alerts.length}` : ''}`], ['activity', 'Audit log']] as [AdminTab, string][]).map(([key, label]) => <button type="button" key={key} id={`admin-tab-${key}`} role="tab" aria-selected={tab === key} aria-controls={`admin-panel-${key}`} className={tab === key ? 'admin-tab active' : 'admin-tab'} onClick={() => setTab(key)}>{label}</button>)}
      </div>
      {tab === 'overview' && <div className="admin-section" role="tabpanel" id="admin-panel-overview" aria-labelledby="admin-tab-overview">
        <div className="admin-section-heading"><div><h2>Cross-business overview</h2><p>Central view of resources and activity across all business workspaces.</p></div><span className="admin-live"><i/>Live database</span></div>
        {overview && <div className="resource-grid">{resources.map(([key, label]) => <div className="resource-row" key={key}><span>{label}</span><strong>{(counts[key] ?? 0).toLocaleString()}</strong></div>)}</div>}
        <div className="admin-footnote"><ShieldCheck size={15}/><span>Administrator data and account controls are restricted by server-side role checks.</span></div>
      </div>}
      {tab === 'businesses' && <div className="admin-section" role="tabpanel" id="admin-panel-businesses" aria-labelledby="admin-tab-businesses">
        <div className="admin-section-heading"><div><h2>Business workspaces</h2><p>Each business has a dedicated owner email and isolated operational data.</p></div><button type="button" className="primary-button" onClick={() => setShowBusinessForm(v => !v)}><UserPlus size={16}/>{showBusinessForm ? 'Close form' : 'Add business'}</button></div>
        {showBusinessForm && <form className="business-create-form" onSubmit={createBusiness}>
          <label>Business name<input name="business_name" required minLength={2} maxLength={180} placeholder="Northstar Pharmacy"/></label>
          <label>Business type<select name="business_type" required><option value="medical">Medical store</option><option value="grocery">Grocery store</option><option value="restaurant">Restaurant / cafe</option><option value="food">Food business</option><option value="stationery">Stationery store</option><option value="dairy">Dairy store</option><option value="clothing">Clothing store</option><option value="others">Others</option></select></label>
          <label>Business mobile<input name="business_phone" type="tel" maxLength={40}/></label>
          <label className="admin-wide-field">Business address<input name="business_address" maxLength={500}/></label>
          <label>Owner name<input name="owner_name" required minLength={2} maxLength={120}/></label>
          <label>Owner mobile number<input name="owner_phone" type="tel" required minLength={5} maxLength={40}/></label>
          <label>Account email<input name="owner_email" type="email" required placeholder="owner@business.com"/></label>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            <label htmlFor="admin-owner-personal-email">Owner personal email</label>
            <input id="admin-owner-personal-email" type="email" required value={personalEmail} onChange={e => { setPersonalEmail(e.target.value); setVerifiedPersonalEmail('') }} placeholder="personal@email.com"/>
            <button type="button" className="row-action" disabled={busy || !personalEmail.trim()} onClick={() => void sendOwnerCode()}>{emailCodeSent ? 'Resend code' : 'Send verification code'}</button>
          </div>
          {emailCodeSent && <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            <label htmlFor="admin-owner-email-code">Six-digit email code</label>
            <input id="admin-owner-email-code" inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={emailCode} onChange={e => { setEmailCode(e.target.value.replace(/\D/g, '').slice(0, 6)); setVerifiedPersonalEmail('') }}/>
            <button type="button" className="row-action" disabled={busy || emailCode.length !== 6 || verifiedPersonalEmail.toLowerCase() === personalEmail.trim().toLowerCase()} onClick={() => void verifyOwnerCode()}>{verifiedPersonalEmail.toLowerCase() === personalEmail.trim().toLowerCase() ? 'Email verified' : 'Verify code'}</button>
          </div>}
          <label>Temporary password<input name="owner_password" type="password" required minLength={12} maxLength={128} autoComplete="new-password"/><small>At least 12 characters with uppercase, lowercase, and a number.</small></label>
          <button type="submit" className="primary-button" disabled={busy || verifiedPersonalEmail.toLowerCase() !== personalEmail.trim().toLowerCase()}>Create workspace</button>
        </form>}
        <div className="table-wrap"><table className="admin-table business-table"><thead><tr><th>Business</th><th>Type / master catalog</th><th>Local database</th><th>Owner email</th><th>Accounts</th><th>Products</th><th>Sales</th><th>Status</th><th/></tr></thead><tbody>
          {businesses.map(business => <tr key={business.id}><td><strong>{business.name}</strong><small>Created {readableDate(business.created_at)}</small></td><td><select aria-label={`Business type for ${business.name}`} value={business.business_type} disabled={busy} onChange={event => void setBusinessType(business, event.target.value)}><option value="medical">Medical</option><option value="grocery">Grocery</option><option value="restaurant">Restaurant</option><option value="food">Food</option><option value="stationery">Stationery</option><option value="dairy">Dairy</option><option value="clothing">Clothing</option><option value="others">Others</option></select><small>{business.master_database_name}</small></td><td>{business.local_database_name || 'Not configured'}</td><td>{business.owner_email}<small>{business.owner_phone || 'Owner phone not provided'}</small><small>{business.phone || business.address || 'Business contact details not provided'}</small></td><td>{business.accounts}</td><td>{business.products}</td><td>{business.sales}</td><td><span className={business.is_active ? 'business-state active' : 'business-state disabled'}>{business.is_active ? 'Active' : 'Suspended'}</span></td><td><div className="admin-account-actions"><button type="button" className="row-action" disabled={busy} onClick={() => toggleBusiness(business)}>{business.is_active ? 'Suspend' : 'Reactivate'}</button><button type="button" className="row-action delete-account-action" disabled={busy} onClick={() => void deleteBusiness(business)} aria-label={`Delete business ${business.name}`}><Trash2 size={13}/><span>Delete</span></button></div></td></tr>)}
          {!businesses.length && <tr><td colSpan={9} className="empty-row">{pageLoading ? 'Loading business workspaces…' : 'No business workspaces yet. Add a business to create its owner account.'}</td></tr>}
        </tbody></table></div>
      </div>}
      {tab === 'accounts' && <div className="admin-section" role="tabpanel" id="admin-panel-accounts" aria-labelledby="admin-tab-accounts">
        <div className="admin-section-heading"><div><h2>Accounts &amp; access</h2><p>Role assignments, account status, and activity by user.</p></div><button type="button" className="primary-button" onClick={() => setShowCreate(v => !v)}><UserPlus size={16}/>{showCreate ? 'Close form' : 'Add account'}</button></div>
        {showCreate && <form className="admin-create-form" onSubmit={createAccount}>
          <label>Full name<input name="full_name" required minLength={2} maxLength={120}/></label><label>Email<input name="email" type="email" required/></label><label>Temporary password<input name="password" type="password" required minLength={12} maxLength={128} autoComplete="new-password"/></label><label>Role<select name="role"><option value="associate">Associate</option><option value="admin">Administrator</option></select></label><label>Business<select name="business_id"><option value="">Not assigned</option>{businesses.map(b => <option key={b.id} value={b.id}>{b.name}</option>)}</select></label><button type="submit" className="primary-button" disabled={busy}>Create account</button>
        </form>}
        <div className="table-toolbar admin-toolbar"><label className="search"><Users size={15}/><input aria-label="Search accounts" placeholder="Search name, email, role" value={query} onChange={e => setQuery(e.target.value)}/></label><span>{visibleAccounts.length} accounts</span></div>
        <div className="table-wrap"><table className="admin-table"><thead><tr><th>Account</th><th>Business</th><th>Role</th><th>Activity</th><th>Stock moves</th><th>Assistant</th><th>Orders</th><th>Access</th><th>Actions</th></tr></thead><tbody>
          {visibleAccounts.map(account => { const draft = drafts[account.id] || { role: account.role, is_active: account.is_active, business_id: account.business_id }; const isSelf = account.id === currentUser.id; return <tr key={account.id}><td><strong>{account.full_name}</strong><small>{account.email}</small><small>Joined {readableDate(account.created_at)}</small></td><td><select aria-label={`Business for ${account.email}`} value={draft.business_id ?? ''} disabled={isSelf} onChange={e => setDrafts(prev => ({ ...prev, [account.id]: { ...draft, business_id: e.target.value || null } }))}><option value="">Central</option>{businesses.map(b => <option value={b.id} key={b.id}>{b.name}</option>)}</select></td><td><select aria-label={`Role for ${account.email}`} value={draft.role} disabled={isSelf} onChange={e => setDrafts(prev => ({ ...prev, [account.id]: { ...draft, role: e.target.value as User['role'] } }))}><option value="associate">Associate</option><option value="business_owner">Business owner</option><option value="admin">Administrator</option></select></td><td>{account.audit_events}</td><td>{account.inventory_movements}</td><td>{account.chat_conversations}</td><td>{account.purchase_orders}</td><td><label className="access-toggle"><input type="checkbox" aria-label={`Active status for ${account.email}`} checked={draft.is_active} disabled={isSelf} onChange={e => setDrafts(prev => ({ ...prev, [account.id]: { ...draft, is_active: e.target.checked } }))}/><span>{draft.is_active ? 'Active' : 'Disabled'}</span></label></td><td><div className="admin-account-actions"><button type="button" className="row-action" disabled={busy || isSelf || (draft.role === account.role && draft.is_active === account.is_active && draft.business_id === account.business_id)} onClick={() => saveAccount(account)} title={isSelf ? 'Your own access cannot be changed here' : 'Save access changes'}>Save</button><button type="button" className="row-action delete-account-action" disabled={busy || isSelf} onClick={() => void deleteAccount(account)} title={isSelf ? 'You cannot delete your own account' : `Permanently delete ${account.email}`} aria-label={`Delete account ${account.email}`}><Trash2 size={13}/><span>Delete</span></button></div></td></tr> })}
          {!visibleAccounts.length && <tr><td colSpan={9} className="empty-row">{pageLoading ? 'Loading accounts…' : 'No matching accounts.'}</td></tr>}
        </tbody></table></div>
      </div>}
      {tab === 'alerts' && <div className="admin-section" role="tabpanel" id="admin-panel-alerts" aria-labelledby="admin-tab-alerts">
        <div className="admin-section-heading"><div><h2>Central alerts</h2><p>Current stock, expiry, purchasing, and workspace status signals across all businesses.</p></div><span className={alerts.length ? 'alert-count has-alerts' : 'alert-count'}>{alerts.length ? `${alerts.length} active alerts` : 'All clear'}</span></div>
        <div className="admin-alert-list">{alerts.map(alert => <article className={`admin-alert ${alert.severity}`} key={alert.id}><span className="alert-severity"/><div><strong>{alert.kind}</strong><small>{alert.business_name} · {alert.count} {alert.count === 1 ? 'item' : 'items'}</small></div><span className="alert-pill">{alert.severity}</span></article>)}{!alerts.length && <div className="empty-state">{pageLoading ? 'Loading alerts…' : 'No business alerts right now.'}</div>}</div>
      </div>}
      {tab === 'activity' && <div className="admin-section" role="tabpanel" id="admin-panel-activity" aria-labelledby="admin-tab-activity">
        <div className="admin-section-heading"><div><h2>Audit log</h2><p>Recent account actions and data changes recorded by the application.</p></div><button type="button" className="secondary-button" onClick={exportActivity} disabled={!events.length}><Download size={15}/>Export CSV</button></div>
        <div className="table-wrap"><table className="admin-table activity-table"><thead><tr><th>When</th><th>Actor</th><th>Action</th><th>Resource</th><th>Reference</th><th>Details</th></tr></thead><tbody>
          {events.map(event => { const details = event.details ?? {}; return <tr key={event.id}><td>{readableDate(event.created_at)}</td><td><strong>{event.actor}</strong><small>{event.actor_email || 'System generated'}</small></td><td><span className="audit-action">{event.action.replaceAll('_', ' ')}</span></td><td>{event.entity.replaceAll('_', ' ')}</td><td>#{event.entity_id}</td><td className="audit-details" title={JSON.stringify(details)}>{Object.keys(details).length ? JSON.stringify(details) : '—'}</td></tr> })}
          {!events.length && <tr><td colSpan={6} className="empty-row">{pageLoading ? 'Loading audit events…' : 'No audit events have been recorded.'}</td></tr>}
        </tbody></table></div>
        <p className="admin-footnote"><Activity size={15}/><span>Showing the latest {events.length} events (up to 100). Export downloads this visible set.</span></p>
      </div>}
    </section>
    {confirmSeed && systemInfo?.is_production === false && (
      <div className="modal-backdrop" role="presentation" onMouseDown={e => { if (e.target === e.currentTarget && !busy) setConfirmSeed(false) }}>
        <div className="modal-card" role="dialog" aria-modal="true" aria-labelledby="admin-seed-confirm-heading" style={{ maxWidth: 460 }}>
          <div className="modal-header">
            <h2 id="admin-seed-confirm-heading">Seed demo data?</h2>
            <button type="button" className="icon-button" aria-label="Close confirmation" onClick={() => setConfirmSeed(false)}><X size={18}/></button>
          </div>
          <p style={{ fontSize: 14, color: '#475569', marginBottom: '1.25rem' }}>
            This will insert a sample workspace, products, suppliers, and sales history into the database. Are you sure you want to continue?
          </p>
          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
            <button type="button" className="secondary-button" onClick={() => setConfirmSeed(false)}>Cancel</button>
            <button type="button" className="primary-button" disabled={busy} onClick={() => void seedDemoData()}>Confirm &amp; seed</button>
          </div>
        </div>
      </div>
    )}
  </div></ErrorBoundary>
}
