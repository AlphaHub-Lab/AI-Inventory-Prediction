import type { CSSProperties } from 'react'
import { useEffect, useRef, useState } from 'react'
import { AlertTriangle, Layers, Search, Truck } from 'lucide-react'
import { api } from '../../lib/api'
import { parseApiDate, safeDateLabel } from '../../lib/format'
import type { ReceivingHistoryItem } from '../../types'
import { HISTORY_PAGE_SIZE, type HistoryReorderItem } from './types'

interface HistoryTabProps {
  overviewReceipts?: ReceivingHistoryItem[]
  refreshKey: number
}

function formatHistoryDate(value?: string | null): string {
  if (!value) return '—'
  const parsed = parseApiDate(value)
  if (Number.isNaN(parsed.getTime())) return '—'
  return parsed.toLocaleDateString('en-IN')
}

function formatHistoryDateTime(value?: string | null): string {
  if (!value) return 'Recent'
  const parsed = parseApiDate(value)
  if (Number.isNaN(parsed.getTime())) return '—'
  return parsed.toLocaleString('en-IN')
}

function statusStyle(status: string): CSSProperties {
  switch (status.toLowerCase()) {
    case 'received':
      return { background: '#d7f2e5', color: '#0b392f', border: '1px solid #9fd8bc' }
    case 'partially_received':
      return { background: '#fff3e9', color: '#a45c21', border: '1px solid #f0d3b8' }
    case 'ordered':
      return { background: '#e4f3f1', color: '#0f766e', border: '1px solid #b5ded9' }
    case 'cancelled':
      return { background: '#fff0ee', color: '#b84737', border: '1px solid #f5c6c0' }
    default:
      return { background: '#fff7e4', color: '#8a560b', border: '1px solid #f0dcaa' }
  }
}

export default function HistoryTab({ refreshKey }: HistoryTabProps) {
  const [historySubTab, setHistorySubTab] = useState<'reorders' | 'receipts'>('reorders')
  const [historySearch, setHistorySearch] = useState('')
  const [historyStatusFilter, setHistoryStatusFilter] = useState('')
  const [historyOffset, setHistoryOffset] = useState(0)
  const [historyReorders, setHistoryReorders] = useState<HistoryReorderItem[]>([])
  const [historyReceipts, setHistoryReceipts] = useState<ReceivingHistoryItem[] | null>(null)
  const [receiptsQueryKey, setReceiptsQueryKey] = useState<string | null>(null)
  const [historyLoading, setHistoryLoading] = useState(false)
  const [historyError, setHistoryError] = useState<string | null>(null)
  const historyTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const historySeqRef = useRef(0)

  const currentReceiptKey = `${historySearch.trim()}|${refreshKey}`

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
        if (historySubTab === 'reorders') {
          setHistoryReorders(res.reorders || [])
        } else {
          setHistoryReceipts(res.receiving_history || [])
          setReceiptsQueryKey(currentReceiptKey)
        }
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
  }, [historySearch, historyStatusFilter, historyOffset, historySubTab, refreshKey, currentReceiptKey])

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

  const showReceiptsCount = historyReceipts !== null && receiptsQueryKey === currentReceiptKey

  return (
    <section className="panel table-panel" role="tabpanel" id="panel-history" aria-labelledby="tab-history">
      <div className="studio-tabs">
        <button
          type="button"
          onClick={() => { setHistorySubTab('reorders'); setHistoryOffset(0) }}
          className={`studio-tab ${historySubTab === 'reorders' ? 'active' : ''}`}
        >
          Reorder Requests History
        </button>
        <button
          type="button"
          onClick={() => { setHistorySubTab('receipts'); setHistoryOffset(0) }}
          className={`studio-tab ${historySubTab === 'receipts' ? 'active' : ''}`}
        >
          Stock Receiving Audit Log{showReceiptsCount ? ` (${filteredReceiptHistory.length})` : ''}
        </button>
      </div>

      <div className="table-toolbar flex-wrap gap-3">
        <div className="search">
          <Search size={14} />
          <input
            type="text"
            aria-label="Search history"
            value={historySearch}
            onChange={(e) => {
              setHistorySearch(e.target.value)
              setHistoryOffset(0)
            }}
            placeholder="Search history by name, SKU, batch..."
          />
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
              className="min-h-[34px] px-2.5 rounded-[7px] bg-white border border-[#dce5e0] text-[12px] text-[#18352d]"
            >
              <option value="">All statuses</option>
              <option value="pending">Pending</option>
              <option value="partially_received">Partially Received</option>
              <option value="ordered">Ordered</option>
              <option value="received">Received</option>
              <option value="cancelled">Cancelled</option>
            </select>
          )}
        </div>
      </div>

      {historyError && (
        <div
          role="alert"
          className="error-state mx-4 my-3 flex items-center gap-2 text-left text-[12px]"
          style={{ padding: '10px 14px', border: '1px solid #f2c6c2' }}
        >
          <AlertTriangle size={15} />
          <span>{historyError}</span>
        </div>
      )}

      {historySubTab === 'reorders' ? (
        historyLoading ? (
          <div className="loading">Loading reorder requests history…</div>
        ) : historyReorders.length === 0 ? (
          <div className="empty-state">
            <Layers size={36} className="mx-auto text-[#62736b] mb-2 opacity-60" />
            <p className="font-semibold text-[#17382e] m-0">No reorder history entries found.</p>
            <p className="text-[13px] mt-1 mb-0">Try adjusting your search or status filter.</p>
          </div>
        ) : (
          <>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Date</th>
                    <th>Product Name</th>
                    <th>SKU / Barcode</th>
                    <th>Requested</th>
                    <th>Received</th>
                    <th>Supplier</th>
                    <th>Reason</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {historyReorders.map((item) => (
                    <tr key={item.id}>
                      <td className="font-mono text-[12px] text-[#52645c]">
                        {formatHistoryDate(item.updated_at || item.created_at || item.reorder_date)}
                      </td>
                      <td>
                        <strong>{item.product_name}</strong>
                      </td>
                      <td className="sku-cell">
                        {item.sku}
                        {item.barcode ? ` · ${item.barcode}` : ''}
                      </td>
                      <td className="font-mono font-semibold text-[#17382e]">
                        {item.requested_quantity ?? item.selected_quantity} {item.unit}
                      </td>
                      <td className="font-mono text-[#147252]">{item.received_quantity} {item.unit}</td>
                      <td>{item.supplier_name}</td>
                      <td>{item.reason || item.source}</td>
                      <td>
                        <span className="badge" style={statusStyle(item.status)}>
                          {item.status.replaceAll('_', ' ')}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {(historyOffset > 0 || historyReorders.length === HISTORY_PAGE_SIZE) && (
              <div className="table-toolbar justify-end gap-2 border-t border-[#e6ece8] border-b-0">
                <button
                  type="button"
                  disabled={historyOffset === 0 || historyLoading}
                  onClick={() => setHistoryOffset((prev) => Math.max(0, prev - HISTORY_PAGE_SIZE))}
                  className="secondary-button"
                >
                  Previous
                </button>
                <span className="text-[#52645c]">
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
          </>
        )
      ) : historyLoading ? (
        <div className="loading">Loading receiving history…</div>
      ) : filteredReceiptHistory.length === 0 ? (
        <div className="empty-state">
          <Truck size={36} className="mx-auto text-[#62736b] mb-2 opacity-60" />
          <p className="font-semibold text-[#17382e] m-0">No stock receiving audit records found.</p>
          <p className="text-[13px] mt-1 mb-0">Received shipments will appear here automatically.</p>
        </div>
      ) : (
        <>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Receipt / Tx Ref</th>
                  <th>Product Name</th>
                  <th>Stock Before</th>
                  <th>Received Qty</th>
                  <th>Stock After</th>
                  <th>Batch / Lot</th>
                  <th>Expiry Date</th>
                  <th>Serial No</th>
                  <th>Received By</th>
                  <th>Date &amp; Time</th>
                </tr>
              </thead>
              <tbody>
                {filteredReceiptHistory.map((item) => (
                  <tr key={item.id}>
                    <td className="font-mono text-[#0f766e] font-semibold">
                      {item.transaction_id || `TX-${item.id}`}
                    </td>
                    <td>
                      <strong>
                        {item.product_name}
                        {item.size && <span className="ml-1 text-[11px] text-[#52645c]">({item.size})</span>}
                      </strong>
                      <small className="sku-cell">{item.sku}</small>
                    </td>
                    <td className="font-mono text-[#52645c]">{item.previous_stock}</td>
                    <td className="font-mono font-semibold text-[#147252]">+{item.received_quantity} {item.unit}</td>
                    <td className="font-mono font-semibold text-[#17382e]">{item.new_stock}</td>
                    <td className="font-mono text-[#52645c]">{item.lot_number || '—'}</td>
                    <td className="font-mono text-[#52645c]">{safeDateLabel(item.expiry_date)}</td>
                    <td className="font-mono text-[#8a560b]">{item.serial_number || '—'}</td>
                    <td className="text-[#52645c]">{item.performed_by}</td>
                    <td className="font-mono text-[11px] text-[#52645c]">
                      {formatHistoryDateTime(item.received_at)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {(historyOffset > 0 || (historyReceipts?.length ?? 0) === HISTORY_PAGE_SIZE) && (
            <div className="table-toolbar justify-end gap-2 border-t border-[#e6ece8] border-b-0">
              <button
                type="button"
                disabled={historyOffset === 0 || historyLoading}
                onClick={() => setHistoryOffset((prev) => Math.max(0, prev - HISTORY_PAGE_SIZE))}
                className="secondary-button"
              >
                Previous
              </button>
              <span className="text-[#52645c]">
                Rows {historyOffset + 1}–{historyOffset + (historyReceipts?.length ?? 0)}
              </span>
              <button
                type="button"
                disabled={(historyReceipts?.length ?? 0) < HISTORY_PAGE_SIZE || historyLoading}
                onClick={() => setHistoryOffset((prev) => prev + HISTORY_PAGE_SIZE)}
                className="secondary-button"
              >
                Next
              </button>
            </div>
          )}
        </>
      )}
    </section>
  )
}
