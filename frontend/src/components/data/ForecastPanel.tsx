import { Fragment, useEffect, useMemo, useRef, useState } from 'react'
import { AlertTriangle, Calendar, ChevronDown, ChevronUp, LineChart as LineChartIcon, Package, Search, TrendingUp } from 'lucide-react'
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { api } from '../../lib/api'
import LoadingState from '../LoadingState'
import type { ForecastRow } from '../../types'
import type { ForecastEngineStatus } from './helpers'

interface ForecastSeriesResponse {
  product: string
  actual: Array<{ date: string; quantity: number }>
  forecast: Array<{ date: string; quantity: number }>
}

interface ChartPoint {
  date: string
  actual?: number | null
  forecast?: number | null
}

type StockStatusKey = 'out' | 'reorder' | 'watch' | 'healthy'

interface GroupedForecast {
  productId: number
  productName: string
  sku: string
  unit: string
  currentStock: number
  reorderPoint: number
  expectedDemand: number
  daysCount: number
  avgPerDay: number
  daysOfCover: number | null
  statusKey: StockStatusKey
  statusLabel: string
  badgeClass: string
  suggestedOrderQty: number
}

interface ForecastPanelProps {
  items: ForecastRow[]
  horizonDays: number
  loading: boolean
  refreshKey: number
}

const STATUS_PRIORITY: Record<StockStatusKey, number> = {
  out: 0,
  reorder: 1,
  watch: 2,
  healthy: 3
}

function buildChartSeries(series: ForecastSeriesResponse): ChartPoint[] {
  const byDate = new Map<string, ChartPoint>()
  for (const pt of series.actual || []) {
    const key = String(pt.date).slice(0, 10)
    const entry = byDate.get(key) ?? { date: key }
    entry.actual = Number(pt.quantity ?? 0)
    byDate.set(key, entry)
  }
  for (const pt of series.forecast || []) {
    const key = String(pt.date).slice(0, 10)
    const entry = byDate.get(key) ?? { date: key }
    entry.forecast = Number(pt.quantity ?? 0)
    byDate.set(key, entry)
  }
  return Array.from(byDate.values()).sort((a, b) => a.date.localeCompare(b.date))
}

export default function ForecastPanel({ items, horizonDays, loading, refreshKey }: ForecastPanelProps) {
  const [search, setSearch] = useState('')
  const [engineStatus, setEngineStatus] = useState<ForecastEngineStatus | null>(null)
  const [expandedProductId, setExpandedProductId] = useState<number | null>(null)
  const [seriesCache, setSeriesCache] = useState<Record<number, ChartPoint[]>>({})
  const [seriesLoadingId, setSeriesLoadingId] = useState<number | null>(null)
  const [seriesError, setSeriesError] = useState<Record<number, string>>({})
  const seriesAbortRef = useRef<AbortController | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    api<ForecastEngineStatus>('/api/forecasts/engine-status', { signal: controller.signal })
      .then((res) => {
        if (!controller.signal.aborted && res && typeof res.active_engine === 'string') {
          setEngineStatus(res)
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) setEngineStatus(null)
      })
    return () => controller.abort()
  }, [refreshKey])

  useEffect(() => {
    seriesAbortRef.current?.abort()
    setSeriesCache({})
    setSeriesError({})
    setSeriesLoadingId(null)
    setExpandedProductId(null)
  }, [refreshKey, horizonDays])

  useEffect(() => () => {
    seriesAbortRef.current?.abort()
  }, [])

  const grouped = useMemo<GroupedForecast[]>(() => {
    const buckets = new Map<number, { sample: ForecastRow; total: number; count: number }>()
    for (const row of items) {
      const pid = Number(row.product_id)
      if (!Number.isFinite(pid)) continue
      const existing = buckets.get(pid)
      const qty = Number(row.predicted_quantity ?? 0)
      if (existing) {
        existing.total += Number.isFinite(qty) ? qty : 0
        existing.count += 1
      } else {
        buckets.set(pid, {
          sample: row,
          total: Number.isFinite(qty) ? qty : 0,
          count: 1
        })
      }
    }

    const results: GroupedForecast[] = []
    for (const [productId, { sample, total, count }] of buckets.entries()) {
      const currentStock = Number(sample.current_stock ?? 0)
      const reorderPoint = Number(sample.reorder_point ?? 0)
      const unit = sample.unit || 'unit'
      const avgPerDay = total / Math.max(count, 1)
      const daysOfCover = avgPerDay > 0 ? currentStock / avgPerDay : null

      let statusKey: StockStatusKey = 'healthy'
      let statusLabel = 'Healthy cover'
      let badgeClass = 'badge active'
      if (currentStock <= 0) {
        statusKey = 'out'
        statusLabel = 'Out of stock'
        badgeClass = 'badge high'
      } else if (currentStock <= reorderPoint || (daysOfCover !== null && daysOfCover < 7)) {
        statusKey = 'reorder'
        statusLabel = 'Reorder soon'
        badgeClass = 'badge medium'
      } else if (daysOfCover !== null && daysOfCover < horizonDays) {
        statusKey = 'watch'
        statusLabel = 'Low cover'
        badgeClass = 'badge medium'
      }

      const suggestedOrderQty = Math.max(0, Math.ceil(total + reorderPoint - currentStock))

      results.push({
        productId,
        productName: sample.product_name || `Product #${productId}`,
        sku: sample.sku || '—',
        unit,
        currentStock,
        reorderPoint,
        expectedDemand: total,
        daysCount: count,
        avgPerDay,
        daysOfCover,
        statusKey,
        statusLabel,
        badgeClass,
        suggestedOrderQty
      })
    }

    return results.sort((a, b) => {
      const pDiff = STATUS_PRIORITY[a.statusKey] - STATUS_PRIORITY[b.statusKey]
      if (pDiff !== 0) return pDiff
      return b.expectedDemand - a.expectedDemand
    })
  }, [items, horizonDays])

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase()
    if (!q) return grouped
    return grouped.filter(
      (row) => row.productName.toLowerCase().includes(q) || row.sku.toLowerCase().includes(q)
    )
  }, [grouped, search])

  const kpis = useMemo(() => {
    const totalExpectedDemand = grouped.reduce((sum, r) => sum + r.expectedDemand, 0)
    const needsReorderCount = grouped.filter(
      (r) => r.statusKey === 'out' || r.statusKey === 'reorder' || r.statusKey === 'watch'
    ).length
    return {
      productsForecasted: grouped.length,
      totalExpectedDemand: Math.ceil(totalExpectedDemand),
      needsReorderCount
    }
  }, [grouped])

  const toggleChart = async (productId: number) => {
    if (expandedProductId === productId) {
      setExpandedProductId(null)
      return
    }
    setExpandedProductId(productId)
    if (seriesCache[productId]) return

    seriesAbortRef.current?.abort()
    const controller = new AbortController()
    seriesAbortRef.current = controller
    setSeriesLoadingId(productId)
    setSeriesError((prev) => ({ ...prev, [productId]: '' }))

    try {
      const res = await api<ForecastSeriesResponse>(
        `/api/forecasts/${productId}/series?history_days=30`,
        { signal: controller.signal }
      )
      if (!controller.signal.aborted) {
        setSeriesCache((prev) => ({ ...prev, [productId]: buildChartSeries(res) }))
      }
    } catch (err) {
      if (!controller.signal.aborted) {
        setSeriesError((prev) => ({
          ...prev,
          [productId]: err instanceof Error ? err.message : 'Could not load forecast trend chart.'
        }))
      }
    } finally {
      if (!controller.signal.aborted) setSeriesLoadingId(null)
    }
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      {engineStatus && (
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
          <span
            title={engineStatus.fallback_reason || undefined}
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
              padding: '4px 10px',
              borderRadius: 999,
              fontSize: 12,
              fontWeight: 600,
              background: engineStatus.fallback_active ? '#fff7e4' : '#eaf7f0',
              color: engineStatus.fallback_active ? '#8a560b' : '#147252',
              border: `1px solid ${engineStatus.fallback_active ? '#f3dfa8' : '#cce8d8'}`
            }}
          >
            {engineStatus.fallback_active ? (
              <>
                <AlertTriangle size={13} />
                Forecast engine: {engineStatus.active_engine} (fallback from {engineStatus.requested_engine})
              </>
            ) : (
              <>
                <TrendingUp size={13} />
                Forecast engine: {engineStatus.active_engine}
              </>
            )}
          </span>
          <span style={{ fontSize: 12, color: '#52645c' }}>
            Grouped by product for the next {horizonDays} days
          </span>
        </div>
      )}

      <section className="kpi-grid" style={{ marginBottom: 0 }}>
        <div className="kpi-card" style={{ borderTop: '3px solid #0f766e' }}>
          <div className="kpi-icon"><Package size={18} /></div>
          <p>Products Forecasted</p>
          <h2>{kpis.productsForecasted.toLocaleString('en-IN')}</h2>
          <small>Active SKUs with forecasts</small>
        </div>
        <div className="kpi-card" style={{ borderTop: '3px solid #16816b' }}>
          <div className="kpi-icon"><TrendingUp size={18} /></div>
          <p>Total Expected Demand</p>
          <h2>{kpis.totalExpectedDemand.toLocaleString('en-IN')}</h2>
          <small>Projected units over {horizonDays} days</small>
        </div>
        <div className="kpi-card" style={{ borderTop: '3px solid #bf731e' }}>
          <div className="kpi-icon" style={{ background: '#fff7e4', color: '#8a560b' }}>
            <AlertTriangle size={18} />
          </div>
          <p>Needs Reorder Soon</p>
          <h2>{kpis.needsReorderCount.toLocaleString('en-IN')}</h2>
          <small>Low cover or below reorder point</small>
        </div>
        <div className="kpi-card" style={{ borderTop: '3px solid #53766c' }}>
          <div className="kpi-icon"><Calendar size={18} /></div>
          <p>Horizon</p>
          <h2>{horizonDays} Days</h2>
          <small>Forward demand window</small>
        </div>
      </section>

      <section className="panel table-panel">
        <div className="table-toolbar">
          <div className="search">
            <Search size={16} />
            <input
              aria-label="Search forecasted products"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search product or SKU…"
            />
          </div>
          <span>{filtered.length} product{filtered.length === 1 ? '' : 's'}</span>
        </div>

        {loading ? (
          <LoadingState label="Loading demand forecasts…" />
        ) : !filtered.length ? (
          <div className="empty-state">
            No forecast records found for {horizonDays} days. Click <strong>Generate Forecast</strong> above to compute fresh predictions.
          </div>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Product (SKU)</th>
                  <th>Current Stock</th>
                  <th>Expected Demand</th>
                  <th>Avg / Day</th>
                  <th>Stock Status / Days of Cover</th>
                  <th>Suggested Order Qty</th>
                  <th>Chart</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((row) => {
                  const isExpanded = expandedProductId === row.productId
                  const chartData = seriesCache[row.productId]
                  const chartErr = seriesError[row.productId]
                  const coverText =
                    row.daysOfCover === null
                      ? 'No expected burn'
                      : `${row.daysOfCover.toFixed(1)} days cover`
                  return (
                    <Fragment key={row.productId}>
                      <tr>
                        <td>
                          <strong>{row.productName}</strong>
                          <small>{row.sku}</small>
                        </td>
                        <td>
                          {row.currentStock.toLocaleString('en-IN')} {row.unit}
                          {row.reorderPoint > 0 && (
                            <small>ROP: {row.reorderPoint.toLocaleString('en-IN')}</small>
                          )}
                        </td>
                        <td>
                          <strong>{Math.ceil(row.expectedDemand).toLocaleString('en-IN')} {row.unit}</strong>
                          <small>{row.daysCount} day{row.daysCount === 1 ? '' : 's'} window</small>
                        </td>
                        <td>{row.avgPerDay.toFixed(1)} / day</td>
                        <td>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                            <span className={row.badgeClass}>{row.statusLabel}</span>
                            <span style={{ fontSize: 12, color: '#52645c' }}>{coverText}</span>
                          </div>
                        </td>
                        <td>
                          {row.suggestedOrderQty > 0 ? (
                            <strong style={{ color: '#0f766e', fontSize: 14 }}>
                              {row.suggestedOrderQty.toLocaleString('en-IN')} {row.unit}
                            </strong>
                          ) : (
                            <span style={{ color: '#52645c' }}>0</span>
                          )}
                        </td>
                        <td>
                          <button
                            type="button"
                            className="btn-sm"
                            style={{
                              background: isExpanded ? '#eaf7f0' : '#edf5f0',
                              color: '#17382e',
                              border: '1px solid #d9e3de'
                            }}
                            aria-expanded={isExpanded}
                            onClick={() => void toggleChart(row.productId)}
                          >
                            <LineChartIcon size={14} />
                            Chart
                            {isExpanded ? <ChevronUp size={13} /> : <ChevronDown size={13} />}
                          </button>
                        </td>
                      </tr>
                      {isExpanded && (
                        <tr>
                          <td colSpan={7} style={{ background: '#f8fbf9', padding: '16px 20px', whiteSpace: 'normal' }}>
                            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                              <strong style={{ color: '#17382e' }}>
                                {row.productName} — 30-Day Sales History &amp; Forecast
                              </strong>
                              <span style={{ fontSize: 12, color: '#52645c' }}>
                                Solid = actual sales · Dashed = predicted demand
                              </span>
                            </div>
                            {seriesLoadingId === row.productId ? (
                              <LoadingState label="Loading trend chart…" />
                            ) : chartErr ? (
                              <div className="error-state" role="alert" style={{ padding: 16 }}>
                                {chartErr}
                              </div>
                            ) : !chartData || chartData.length === 0 ? (
                              <div className="empty-state" style={{ padding: 16 }}>
                                No historical sales or forecast points available for this product.
                              </div>
                            ) : (
                              <ResponsiveContainer width="100%" height={230}>
                                <LineChart data={chartData}>
                                  <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e5ece8" />
                                  <XAxis
                                    dataKey="date"
                                    tickFormatter={(v) => String(v).slice(5)}
                                    stroke="#5e6f67"
                                    fontSize={12}
                                  />
                                  <YAxis stroke="#5e6f67" fontSize={12} />
                                  <Tooltip
                                    formatter={(val: number, name: string) => [
                                      `${Number(val).toFixed(1)} ${row.unit}`,
                                      name
                                    ]}
                                  />
                                  <Legend />
                                  <Line
                                    type="monotone"
                                    dataKey="actual"
                                    name="Actual Sales"
                                    stroke="#0f766e"
                                    strokeWidth={2.5}
                                    dot={false}
                                    connectNulls
                                  />
                                  <Line
                                    type="monotone"
                                    dataKey="forecast"
                                    name="Forecast"
                                    stroke="#e49a3a"
                                    strokeWidth={2.5}
                                    strokeDasharray="5 4"
                                    dot={false}
                                    connectNulls
                                  />
                                </LineChart>
                              </ResponsiveContainer>
                            )}
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  )
}
