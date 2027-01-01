import { formatINR, safeDateLabel } from '../../lib/format'

export type Item = Record<string, unknown>

export type SystemInfo = {
  app_name: string
  environment: string
  database_engine: string
  llm_configured: boolean
  llm_model: string
  llm_model_license_notice?: string | null
  llm_base_url: string
  rate_limiting: string
  auth_security: string
  version: string
  forecast_engine_status?: {
    requested_engine: string
    active_engine: string
    fallback_active: boolean
    fallback_reason: string | null
  }
}

export type WhatIfResult = {
  product: string
  scenario: Record<string, unknown>
  forecast_demand_during_lead_time: number
  stockout_risk: string
  waste_risk: string
  recommended_order: number
  projected_price: number
}

export type ForecastMonitoring = {
  window_start: string
  window_end: string
  days: number
  minimum_samples: number
  maximum_wape_pct: number
  models: Array<{
    model_name: string
    model_version: string
    sample_count: number
    mae: number
    wape_pct: number | null
    actual_units: number
    status: 'healthy' | 'alert' | 'insufficient_data'
  }>
}

export type ForecastEngineStatus = {
  requested_engine: string
  active_engine: string
  fallback_active: boolean
  fallback_reason: string | null
  ml_dependencies_available: boolean
  artifact_present: boolean
}

export type ProductOption = {
  id: number
  name: string
  price: number
  lead_time_days: number
}

export type ReceivingOrderState = {
  id: string
  po_number?: string
  items: Array<{
    id: string
    product_id: number
    product_name: string
    quantity: number
    received_quantity: number
  }>
}

export const SALES_PAGE_SIZE = 50

export const titles: Record<string, { title: string; subtitle: string }> = {
  inventory: {
    title: 'Inventory Activity & Batches',
    subtitle: 'Every stock movement and batch receipt is retained in the audit log.'
  },
  sales: {
    title: 'Sales Records & Analytics',
    subtitle: 'Daily actuals feed demand forecasts, revenue tracking and waste estimation.'
  },
  forecasts: {
    title: 'Demand Forecasts',
    subtitle: 'Multi-horizon forecasts (7, 14, 30 days) stored per product and date.'
  },
  waste: {
    title: 'Waste Risk & Expiry Prevention',
    subtitle: 'Prioritized surplus exposure and recommended mitigation actions.'
  },
  reorders: {
    title: 'Smart Order Recommendations',
    subtitle: 'Calculated using forecast demand, safety stock, and supplier lead time.'
  },
  orders: {
    title: 'Purchase Orders',
    subtitle: 'Procurement workflow with per-item and partial goods receipt tracking.'
  },
  suppliers: {
    title: 'Supplier Directory',
    subtitle: 'Configured lead times, minimum order quantities and reliability scores.'
  },
  analytics: {
    title: 'Analytics & What-If Simulation',
    subtitle: 'Supplier performance benchmarks and dynamic scenario stress testing.'
  },
  knowledge: {
    title: 'RAG Knowledge Base',
    subtitle: 'Standard operating procedures and policies cited by the conversational chatbot.'
  },
  models: {
    title: 'ML Model Performance & Evaluation',
    subtitle: 'Training results and live forecast accuracy against recorded sales.'
  },
  users: {
    title: 'User Enroll',
    subtitle: 'Enroll store associates, toggle account access, and manage granular permissions.'
  },
  settings: {
    title: 'System Architecture & Configuration',
    subtitle: 'Operational settings, model parameters, and database connectivity.'
  }
}

export const endpoints: Record<string, string> = {
  inventory: '/api/inventory/transactions',
  sales: `/api/sales?page_size=${SALES_PAGE_SIZE}`,
  forecasts: '/api/forecasts?horizon_days=14',
  waste: '/api/waste',
  reorders: '/api/reorders',
  orders: '/api/purchase-orders',
  suppliers: '/api/suppliers',
  analytics: '/api/analytics/suppliers',
  knowledge: '/api/knowledge',
  models: '/api/models/runs',
  users: '/api/users'
}

export const EXCLUDED_KEYS = new Set([
  'id',
  'created_at',
  'updated_at',
  'batches',
  'items',
  'payload',
  'password_hash',
  'permissions'
])

export function formatFieldLabel(key: string): string {
  return key.replace(/_/g, ' ')
}

export function formatFieldValue(value: unknown, key: string): string {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  if (key.includes('date') || key.endsWith('_at')) {
    return safeDateLabel(String(value))
  }
  const isCurrencyKey =
    key.includes('revenue') ||
    key.includes('value') ||
    key.includes('price') ||
    key.includes('amount') ||
    key.includes('cost') ||
    key === 'total' ||
    key.endsWith('_total')
  if (typeof value === 'number' && isCurrencyKey) {
    return formatINR(value)
  }
  if (typeof value === 'number' && (key === 'mae' || key === 'rmse')) {
    return Number.isFinite(value) ? value.toFixed(3) : '—'
  }
  if (typeof value === 'number' && key === 'r2') {
    return Number.isFinite(value) ? `${(value * 100).toFixed(1)}%` : '—'
  }
  if (typeof value === 'number' && key === 'mape') {
    return Number.isFinite(value) ? `${value.toFixed(1)}%` : '—'
  }
  if (typeof value === 'number') {
    return Number.isFinite(value) ? value.toLocaleString('en-IN') : '—'
  }
  return String(value)
}

export function fmtNum(value: unknown, digits: number): string {
  const n = typeof value === 'number' ? value : Number(value)
  return value === null || value === undefined || !Number.isFinite(n) ? '—' : n.toFixed(digits)
}

export function fmtPct(value: unknown, scale = 1): string {
  const n = typeof value === 'number' ? value : Number(value)
  return value === null || value === undefined || !Number.isFinite(n) ? '—' : `${(n * scale).toFixed(1)}%`
}

export function getTableColumns(sample?: Item): string[] {
  if (!sample) return []
  return Object.keys(sample)
    .filter((key) => !EXCLUDED_KEYS.has(key))
    .slice(0, 8)
}

export function filterRecords(items: Item[], query: string): Item[] {
  const q = query.trim().toLowerCase()
  if (!q) return items
  return items.filter((item) =>
    Object.entries(item)
      .filter(([k]) => !EXCLUDED_KEYS.has(k))
      .some(([, v]) => v !== null && v !== undefined && String(v).toLowerCase().includes(q))
  )
}
