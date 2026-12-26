import { parseApiDate } from '../../lib/format'
import { useEffect, useRef, useState } from 'react'
import { AlertTriangle, Layers, Search, Truck } from 'lucide-react'
import { api } from '../../lib/api'
import type { ReceivingHistoryItem } from '../../types'
import { HISTORY_PAGE_SIZE, type HistoryReorderItem } from './types'

interface HistoryTabProps {
  overviewReceipts?: ReceivingHistoryItem[]
  refreshKey: number
}

export default function HistoryTab({ refreshKey }: HistoryTabProps) {
  const [historySubTab, setHistorySubTab] = useState<'reorders' | 'receipts'>('reorders')
  const [historySearch, setHistorySearch] = useState('')
  const [historyStatusFilter, setHistoryStatusFilter] = useState('')
  const [historyOffset, setHistoryOffset] = useState(0)
  const [historyReorders, setHistoryReorders] = useState<HistoryReorderItem[]>([])
  const [historyReceipts, setHistoryReceipts] = useState<ReceivingHistoryItem[] | null>(null)
  const [historyLoading, setHistoryLoading] = useState(false)
  const [historyError, setHistoryError] = useState<string | null>(null)
  const historyTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const historySeqRef = useRef(0)

  useEffect(() => {
    if (historyTimerRef.current) clearTimeout(historyTimerRef.current)
    const controller = new AbortController()
    const seq = ++historySeqRef.current
    setHistoryLoading(true)
    setHistoryError(null)

    historyTimerRef.current = setTimeout(async () => {
      try {
        const params = new URLSearchParams()
        params.set('limit', String(HISTORY_PAGE_SIZE))
        params.set('offset', String(historyOffset))
        params.set('include_reorders', String(historySubTab === 'reorders'))
        params.set('include_receipts', String(historySubTab === 'receipts'))
        if (historySearch.trim()) params.set('q', historySearch.trim())
        if (historyStatusFilter) params.set('status', historyStatusFilter)
        const res = await api<{
          reorders: HistoryReorderItem[]
          receiving_history: ReceivingHistoryItem[]
          limit: number
          offset: number
        }>(`/api/reorders/history?${params.toString()}`, { signal: controller.signal })
        if (controller.signal.aborted || seq !== historySeqRef.current) return
        setHistoryReorders(res.reorders || [])
        setHistoryReceipts(res.receiving_history || [])
      } catch (err) {
        if (controller.signal.aborted || seq !== historySeqRef.current) return
        setHistoryError(err instanceof Error ? err.message : 'Failed to load reorder history')
      } finally {
        if (!controller.signal.aborted && seq === historySeqRef.current) setHistoryLoading(false)
      }
    }, 250)

    return () => {
      if (historyTimerRef.current) clearTimeout(historyTimerRef.current)
      controller.abort()
    }
  }, [historySearch, historyStatusFilter, historyOffset, historySubTab, refreshKey])

  const filteredReceiptHistory = (historyReceipts ?? []).filter((item) => {
    if (!historySearch.trim()) return true
    const term = historySearch.toLowerCase()
    return (
      item.product_name.toLowerCase().includes(term) ||
      item.sku.toLowerCase().includes(term) ||
      Boolean(item.barcode && item.barcode.toLowerCase().includes(term)) ||
      Boolean(item.lot_number && item.lot_number.toLowerCase().includes(term)) ||
      Boolean(item.serial_number && item.serial_number.toLowerCase().includes(term))
    )
  })

  return (
    <div className="space-y-4" role="tabpanel" id="panel-history" aria-labelledby="tab-history">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => { setHistorySubTab('reorders'); setHistoryOffset(0) }}
            className={`px-3.5 py-1.5 rounded-lg text-xs font-semibold transition ${
              historySubTab === 'reorders'
                ? 'bg-indigo-600 text-white'
                : 'bg-slate-50 text-slate-600 hover:text-slate-900'
            }`}
          >
            Reorder Requests History
          </button>
          <button
            type="button"
            onClick={() => { setHistorySubTab('receipts'); setHistoryOffset(0) }}
            className={`px-3.5 py-1.5 rounded-lg text-xs font-semibold transition ${
              historySubTab === 'receipts'
                ? 'bg-emerald-600 text-white'
                : 'bg-slate-50 text-slate-600 hover:text-slate-900'
            }`}
          >
            Stock Receiving Audit Log ({filteredReceiptHistory.length})
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {historySubTab === 'reorders' && (
            <select
              aria-label="Filter reorder history by status"
              value={historyStatusFilter}
              onChange={(e) => {
                setHistoryStatusFilter(e.target.value)
                setHistoryOffset(0)
              }}
              className="px-2.5 py-1.5 rounded-lg bg-white border border-slate-300 text-xs text-slate-800"
            >
              <option value="">All statuses</option>
              <option value="pending">Pending</option>
              <option value="partially_received">Partially Received</option>
              <option value="ordered">Ordered</option>
              <option value="received">Received</option>
              <option value="cancelled">Cancelled</option>
            </select>
          )}

          <div className="relative w-64">
            <Search size={14} className="absolute left-3 top-2.5 text-slate-600" />
            <input
              type="text"
              aria-label="Search history"
              value={historySearch}
              onChange={(e) => {
                setHistorySearch(e.target.value)
                setHistoryOffset(0)
              }}
              placeholder="Search history by name, SKU, batch..."
              className="w-full pl-8 pr-3 py-1.5 rounded-lg bg-slate-50 border border-slate-200 text-slate-900 text-xs focus:outline-none focus:border-indigo-500"
            />
          </div>
        </div>
      </div>

      {historyError && (
        <div role="alert" className="p-3 rounded-xl bg-rose-50 border border-rose-200 text-rose-700 text-xs flex items-center gap-2">
          <AlertTriangle size={15} />
          <span>{historyError}</span>
        </div>
      )}

      {historySubTab === 'reorders' ? (
        historyLoading ? (
          <div className="p-10 text-center rounded-xl bg-white border border-slate-200 text-slate-600 text-sm">
            Loading reorder requests history…
          </div>
        ) : historyReorders.length === 0 ? (
          <div className="p-12 text-center rounded-xl bg-white border border-slate-200 text-slate-600">
            <Layers size={36} className="mx-auto text-slate-600 mb-2 opacity-60" />
            <p className="font-medium text-slate-900">No reorder history entries found.</p>
            <p className="text-sm mt-1">Try adjusting your search or status filter.</p>
          </div>
        ) : (
          <div className="space-y-3">
            <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
              <table className="w-full text-left text-xs text-slate-700">
                <thead className="bg-slate-50 text-[11px] uppercase text-slate-600 border-b border-slate-200">
                  <tr>
                    <th className="py-2.5 px-3">Product Name</th>
                    <th className="py-2.5 px-3">SKU / Barcode</th>
                    <th className="py-2.5 px-3">Requested</th>
                    <th className="py-2.5 px-3">Received</th>
                    <th className="py-2.5 px-3">Supplier</th>
                    <th className="py-2.5 px-3">Reason</th>
                    <th className="py-2.5 px-3">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200">
                  {historyReorders.map((item) => (
                    <tr key={item.id} className="hover:bg-slate-50">
                      <td className="py-2.5 px-3 font-semibold text-slate-900">{item.product_name}</td>
                      <td className="py-2.5 px-3 font-mono text-slate-600">{item.sku}</td>
                      <td className="py-2.5 px-3 font-bold text-slate-900 font-mono">
                        {item.requested_quantity ?? item.selected_quantity} {item.unit}
                      </td>
                      <td className="py-2.5 px-3 font-mono text-emerald-700">{item.received_quantity} {item.unit}</td>
                      <td className="py-2.5 px-3 text-slate-700">{item.supplier_name}</td>
                      <td className="py-2.5 px-3 text-slate-600">{item.reason || item.source}</td>
                      <td className="py-2.5 px-3">
                        <span className="px-2 py-0.5 rounded text-[10px] font-semibold bg-slate-50 text-slate-700 uppercase">
                          {item.status.replaceAll('_', ' ')}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {(historyOffset > 0 || historyReorders.length === HISTORY_PAGE_SIZE) && (
              <div className="flex items-center justify-end gap-2 text-xs">
                <button
                  type="button"
                  disabled={historyOffset === 0 || historyLoading}
                  onClick={() => setHistoryOffset((prev) => Math.max(0, prev - HISTORY_PAGE_SIZE))}
                  className="secondary-button"
                >
                  Previous
                </button>
                <span className="text-slate-600">
                  Rows {historyOffset + 1}–{historyOffset + historyReorders.length}
                </span>
                <button
                  type="button"
                  disabled={historyReorders.length < HISTORY_PAGE_SIZE || historyLoading}
                  onClick={() => setHistoryOffset((prev) => prev + HISTORY_PAGE_SIZE)}
                  className="secondary-button"
                >
                  Next
                </button>
              </div>
            )}
          </div>
        )
      ) : historyLoading ? (
        <div className="p-10 text-center rounded-xl bg-white border border-slate-200 text-slate-600 text-sm">Loading receiving history…</div>
      ) : filteredReceiptHistory.length === 0 ? (
        <div className="p-12 text-center rounded-xl bg-white border border-slate-200 text-slate-600">
          <Truck size={36} className="mx-auto text-slate-600 mb-2 opacity-60" />
          <p className="font-medium text-slate-900">No stock receiving audit records found.</p>
          <p className="text-sm mt-1">Received shipments will appear here automatically.</p>
        </div>
      ) : (
        <div className="space-y-3">
        <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
          <table className="w-full text-left text-xs text-slate-700">
            <thead className="bg-slate-50 text-[11px] uppercase text-slate-600 border-b border-slate-200">
              <tr>
                <th className="py-2.5 px-3">Receipt / Tx Ref</th>
                <th className="py-2.5 px-3">Product Name</th>
                <th className="py-2.5 px-3">Stock Before</th>
                <th className="py-2.5 px-3">Received Qty</th>
                <th className="py-2.5 px-3">Stock After</th>
                <th className="py-2.5 px-3">Batch / Lot</th>
                <th className="py-2.5 px-3">Serial No</th>
                <th className="py-2.5 px-3">Received By</th>
                <th className="py-2.5 px-3">Date &amp; Time</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200">
              {filteredReceiptHistory.map((item) => (
                <tr key={item.id} className="hover:bg-slate-50">
                  <td className="py-2.5 px-3 font-mono text-indigo-700 font-semibold">{item.transaction_id || `TX-${item.id}`}</td>
                  <td className="py-2.5 px-3 font-semibold text-slate-900">
                    {item.product_name}
                    {item.size && <span className="ml-1 text-[10px] text-purple-700">({item.size})</span>}
                  </td>
                  <td className="py-2.5 px-3 font-mono text-slate-600">{item.previous_stock}</td>
                  <td className="py-2.5 px-3 font-mono font-bold text-emerald-700">+{item.received_quantity} {item.unit}</td>
                  <td className="py-2.5 px-3 font-mono text-slate-900 font-semibold">{item.new_stock}</td>
                  <td className="py-2.5 px-3 font-mono text-slate-600">{item.lot_number || '—'}</td>
                  <td className="py-2.5 px-3 font-mono text-amber-700">{item.serial_number || '—'}</td>
                  <td className="py-2.5 px-3 text-slate-600">{item.performed_by}</td>
                  <td className="py-2.5 px-3 text-slate-600 font-mono text-[11px]">
                    {item.received_at ? parseApiDate(item.received_at).toLocaleString('en-IN') : 'Recent'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {(historyOffset > 0 || (historyReceipts?.length ?? 0) === HISTORY_PAGE_SIZE) && (
          <div className="flex items-center justify-end gap-2 text-xs">
            <button type="button" disabled={historyOffset === 0 || historyLoading} onClick={() => setHistoryOffset(prev => Math.max(0, prev - HISTORY_PAGE_SIZE))} className="secondary-button">Previous</button>
            <span className="text-slate-600">Rows {historyOffset + 1}–{historyOffset + (historyReceipts?.length ?? 0)}</span>
            <button type="button" disabled={(historyReceipts?.length ?? 0) < HISTORY_PAGE_SIZE || historyLoading} onClick={() => setHistoryOffset(prev => prev + HISTORY_PAGE_SIZE)} className="secondary-button">Next</button>
          </div>
        )}
        </div>
      )}
    </div>
  )
}
