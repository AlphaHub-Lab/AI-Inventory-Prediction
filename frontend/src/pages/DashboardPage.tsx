import { parseApiDate } from '../lib/format'
import { useCallback, useEffect, useRef, useState } from 'react'
import { CartesianGrid, Cell, Legend, Line, LineChart, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { AlertTriangle, Calendar, IndianRupee, PackageCheck, Plus, RefreshCw, ShoppingBag } from 'lucide-react'
import { api } from '../lib/api'
import LoadingState from '../components/LoadingState'
import type { Dashboard } from '../types'
import type { PageKey } from '../components/Layout'

const categoryChartColors = ['#16816b', '#e49a3a', '#4f8291', '#8a6b55', '#65a276', '#c66550', '#7287bd', '#b586bd']

function localDate(value: Date) {
  const parts = new Intl.DateTimeFormat('en-GB', { timeZone: 'Asia/Kolkata', year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(value)
  const part = (type: Intl.DateTimeFormatPartTypes) => parts.find(item => item.type === type)?.value ?? ''
  return `${part('year')}-${part('month')}-${part('day')}`
}

function greeting() {
  const hour = Number(new Intl.DateTimeFormat('en-GB', { timeZone: 'Asia/Kolkata', hour: '2-digit', hourCycle: 'h23' }).format(new Date()))
  return hour < 12 ? 'Good morning' : hour < 17 ? 'Good afternoon' : 'Good evening'
}

export default function DashboardPage({ onNavigate }: { onNavigate?: (page: PageKey) => void }) {
  const [data, setData] = useState<Dashboard | null>(null)
  const [daysFilter, setDaysFilter] = useState<number>(30)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState('')
  const requestSeqRef = useRef(0)

  const loadData = useCallback(async (days: number, signal?: AbortSignal) => {
    const seq = ++requestSeqRef.current
    setLoading(true)
    setError('')
    try {
      const today = new Date()
      const start = new Date(today.getTime() - days * 86_400_000)
      const startStr = localDate(start)
      const endStr = localDate(today)

      const url = `/api/dashboard?start=${startStr}&end=${endStr}`
      const res = await api<Dashboard>(url, { signal })
      if (seq === requestSeqRef.current && !signal?.aborted) {
        setData(res)
      }
    } catch (e) {
      if (signal?.aborted || seq !== requestSeqRef.current) return
      setError(e instanceof Error ? e.message : 'Could not load dashboard signals')
    } finally {
      if (seq === requestSeqRef.current && !signal?.aborted) {
        setLoading(false)
      }
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    void loadData(daysFilter, controller.signal)
    return () => controller.abort()
  }, [daysFilter, loadData])

  async function handleRefreshInsights() {
    setRefreshing(true)
    setError('')
    try {
      await api('/api/insights/refresh', { method: 'POST' })
      await loadData(daysFilter)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to refresh operational insights')
    } finally {
      setRefreshing(false)
    }
  }

  const handleAskAI = () => {
    if (onNavigate) {
      onNavigate('chat')
    } else {
      window.location.hash = 'chat'
    }
  }

  if (loading && !data) return <LoadingState label="Loading business overview…" />
  if (error && !data) return (
    <div className="error-state" role="alert">
      <span>{error}</span>
      <button type="button" className="secondary-button" onClick={() => void loadData(daysFilter)}>Retry</button>
    </div>
  )
  if (!data) return null

  const k = data.kpis || {}

  const allCards = [
    { key: 'total_products', label: 'Active Products', value: (k.total_products ?? 0).toLocaleString(), sub: 'Live in catalog', icon: PackageCheck, color: '#16745b', target: 'products' as PageKey },
    { key: 'low_stock_products', label: 'Low-Stock Items', value: (k.low_stock_products ?? 0).toLocaleString(), sub: 'Below 20% of reorder threshold', icon: AlertTriangle, color: '#bf731e', target: 'products' as PageKey },
    { key: 'revenue', label: `Revenue, Last ${daysFilter} Days`, value: `₹${(k.revenue ?? 0).toLocaleString('en-IN', { minimumFractionDigits: 1, maximumFractionDigits: 1 })}`, sub: 'From recorded sales', icon: IndianRupee, color: '#16745b', target: 'sales' as PageKey },
    { key: 'recommended_orders', label: 'Recommended Orders', value: (k.recommended_orders ?? 0).toLocaleString(), sub: 'Awaiting approval', icon: ShoppingBag, color: '#53766c', target: 'reorders' as PageKey },
  ]

  return (
    <>
      <header className="page-header">
        <div>
          <p className="eyebrow">OPERATIONS OVERVIEW</p>
          <h1>{greeting()}, inventory team</h1>
          <p>Live signals from the last {daysFilter} days. Updated {parseApiDate(data.last_updated).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })}.</p>
        </div>
        <div className="header-actions">
          <button type="button" className="secondary-button" disabled={loading} onClick={() => void loadData(daysFilter)}>
            <RefreshCw size={15} className={loading ? 'animate-spin' : ''} /> Refresh data
          </button>
          <button
            type="button"
            className="secondary-button"
            onClick={handleRefreshInsights}
            disabled={refreshing}
            title="Recalculate waste risk and reorders from live database"
          >
            <RefreshCw size={15} className={refreshing ? 'animate-spin' : ''} />
            {refreshing ? 'Recalculating…' : 'Refresh Insights'}
          </button>
          <button
            type="button"
            id="dashboard-ask-ai-button"
            onClick={handleAskAI}
            className="primary-button"
          >
            Ask the AI assistant
          </button>
          <button type="button" className="secondary-button" onClick={() => onNavigate?.('data-input')}><Plus size={15}/>Quick data entry</button>
        </div>
      </header>

      {/* Date Range Filter */}
      <section className="panel dashboard-filter-bar" style={{ padding: '0.85rem 1.25rem', marginBottom: '1.25rem' }}>
        <div className="dashboard-filter-row">
          <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem', flexWrap: 'wrap' }}>
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: '0.45rem', fontSize: 13, fontWeight: 600, color: '#18352d' }}>
              <Calendar size={16} color="#0f766e" aria-hidden="true" />
              Date Range
            </span>
            <div className="range-options">
              {[7, 14, 30, 90].map(d => (
                <button
                  key={d}
                  type="button"
                  className={daysFilter === d ? 'selected' : ''}
                  aria-pressed={daysFilter === d}
                  onClick={() => setDaysFilter(d)}
                >
                  Last {d}d
                </button>
              ))}
            </div>
          </div>
        </div>
      </section>

      {error && (
        <div className="error-state" role="alert" style={{ marginBottom: '1.25rem', display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
          <span>{error}</span>
          <button type="button" className="secondary-button" onClick={() => void loadData(daysFilter)}>Retry</button>
        </div>
      )}

      <section className="kpi-grid dashboard-kpis" style={{ opacity: loading ? 0.6 : 1, transition: 'opacity 150ms ease' }}>
        {allCards.map(({ key, label, value, sub, icon: Icon, color, target }) => (
          <button
            type="button"
            className="kpi-card"
            key={key}
            style={{ cursor: target && onNavigate ? 'pointer' : 'default', borderTop: `3px solid ${color}`, textAlign: 'left', font: 'inherit', color: 'inherit', width: '100%' }}
            onClick={() => target && onNavigate?.(target)}
            disabled={!onNavigate}
            title={target ? `Click to view ${label}` : undefined}
          >
            <div className="kpi-icon" style={{ color }}><Icon size={18} /></div>
            <p>{label}</p>
            <h2 style={{ fontSize: '1.45rem', margin: '0.25rem 0' }}>{value}</h2>
            <small>{sub}</small>
          </button>
        ))}
      </section>

      {/* Charts Section */}
      <section className="chart-grid" style={{ marginTop: '1.25rem', opacity: loading ? 0.6 : 1, transition: 'opacity 150ms ease' }}>
        <article className="panel wide">
          <div className="panel-heading">
            <div>
              <h2>Sales &amp; Revenue Trends</h2>
              <p>Daily revenue (₹) and units sold over the selected period</p>
            </div>
          </div>
          <ResponsiveContainer width="100%" height={280}>
            <LineChart data={data.sales_trend} margin={{ top: 8, right: 6, left: -8, bottom: 0 }}>
              <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e5ece8" />
              <XAxis dataKey="date" tickFormatter={v => String(v).slice(5)} stroke="#5e6f67" fontSize={11} minTickGap={24} />
              <YAxis yAxisId="revenue" stroke="#5e6f67" fontSize={11} width={58} tickFormatter={v => `₹${Number(v).toLocaleString("en-IN")}`} />
              <YAxis yAxisId="units" orientation="right" stroke="#5e6f67" fontSize={11} width={34} />
              <Tooltip formatter={(val: number, name: string) => name.startsWith("Revenue") ? `₹${val.toLocaleString("en-IN")}` : val.toLocaleString("en-IN")} />
              <Legend wrapperStyle={{ fontSize: 12 }} />
              <Line yAxisId="revenue" type="monotone" name="Revenue (₹)" dataKey="revenue" stroke="#0f766e" strokeWidth={2.5} dot={false} />
              <Line yAxisId="units" type="monotone" name="Units Sold" dataKey="units" stroke="#e99b31" strokeWidth={2} dot={false} />
            </LineChart>
          </ResponsiveContainer>
        </article>

        <article className="panel">
          <div className="panel-heading">
            <div>
              <h2>Category Contribution</h2>
              <p>Revenue distribution across departments</p>
            </div>
          </div>
          {data.category_sales.length === 0 ? <p className="subtle-text">No category sales in this period.</p> : <ResponsiveContainer width="100%" height={280}>
            <PieChart>
              <Pie
                data={data.category_sales}
                dataKey="value"
                nameKey="name"
                innerRadius="48%"
                outerRadius="76%"
                paddingAngle={2}
              >
                {data.category_sales.map((entry, index) => (
                  <Cell key={entry.name} fill={categoryChartColors[index % categoryChartColors.length]} />
                ))}
              </Pie>
              <Tooltip formatter={(val: number) => `₹${val.toLocaleString('en-IN')}`} />
              <Legend wrapperStyle={{ fontSize: 12 }} />
            </PieChart>
          </ResponsiveContainer>}
        </article>
      </section>

      {/* Grounded Insight Footer Strip */}
      <section className="insight-strip dashboard-ribbon" style={{ marginTop: '1rem' }}>
        <span>Expected 7-day demand: <strong>{(k.expected_demand ?? 0).toLocaleString()} units</strong></span>
        <span>Predicted waste exposure: <strong>₹{(k.predicted_waste_value ?? 0).toLocaleString('en-IN')}</strong></span>
        <span>Inventory value: <strong>₹{(k.inventory_value ?? 0).toLocaleString('en-IN')}</strong></span>
      </section>
    </>
  )
}
