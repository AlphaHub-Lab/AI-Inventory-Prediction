import { FileCheck2, RefreshCw } from 'lucide-react'
import { formatINR, safeDateLabel } from '../../lib/format'
import type { ReceiptImportRow } from './types'

function statusBadgeClass(status: string): string {
  if (status === 'imported' || status === 'confirmed') return 'badge active'
  if (status === 'review_required' || status === 'partially_reviewed') return 'badge medium'
  if (status === 'failed') return 'badge low'
  return 'badge'
}

interface ReceiptHistoryTableProps {
  imports: ReceiptImportRow[]
  loading: boolean
  onRefresh: () => void | Promise<void>
  onOpenReceipt: (id: number) => void | Promise<void>
}

export default function ReceiptHistoryTable({
  imports,
  loading,
  onRefresh,
  onOpenReceipt
}: ReceiptHistoryTableProps) {
  return (
    <section className="panel table-panel" role="tabpanel" aria-label="Receipt history">
      <div className="table-toolbar">
        <div>
          <strong style={{ display: 'block', fontSize: 15, color: '#17382e' }}>
            Receipt Ingestion History
          </strong>
          <span className="subtle-text" style={{ fontSize: 12 }}>
            {imports.length} receipt{imports.length === 1 ? '' : 's'} tracked
          </span>
        </div>
        <button
          type="button"
          className="secondary-button"
          aria-label="Refresh receipt history"
          onClick={() => void onRefresh()}
          disabled={loading}
          style={{ minHeight: 33 }}
        >
          <RefreshCw size={14} className={loading ? 'animate-spin' : ''} />
          Refresh
        </button>
      </div>

      {imports.length === 0 ? (
        <div className="empty-state">
          <FileCheck2 size={36} style={{ margin: '0 auto 10px', color: '#8ba198' }} />
          <p style={{ margin: 0, fontWeight: 600, color: '#17382e' }}>No receipts processed yet.</p>
          <p className="subtle-text" style={{ margin: '4px 0 0' }}>
            Upload a receipt or invoice to extract line items and track payment.
          </p>
        </div>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Invoice #</th>
                <th>Supplier</th>
                <th>Items</th>
                <th>Batch / Expiry</th>
                <th>Total (₹)</th>
                <th>Status</th>
                <th>Payment</th>
                <th>Date</th>
                <th style={{ textAlign: 'right' }}>Track / Review</th>
              </tr>
            </thead>
            <tbody>
              {imports.map((imp) => {
                const isConfirmed =
                  imp.processing_status === 'imported' || imp.processing_status === 'confirmed'
                const payStatus = imp.payment_status
                  ? imp.payment_status.toUpperCase()
                  : isConfirmed
                  ? 'PAID'
                  : null
                const expiryLabel = safeDateLabel(imp.earliest_expiry)

                return (
                  <tr key={imp.id}>
                    <td>
                      <strong
                        style={{
                          fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace',
                          color: '#17382e'
                        }}
                      >
                        {imp.invoice_number || `REC-${imp.id}`}
                      </strong>
                      {imp.duplicate_warning && <small className="danger-text">Duplicate warning</small>}
                    </td>
                    <td>{imp.supplier_name || 'Vendor'}</td>
                    <td>{imp.items_count != null ? imp.items_count : '—'}</td>
                    <td>
                      <strong>{imp.batch_summary || '—'}</strong>
                      {expiryLabel !== '—' && <small>Exp: {expiryLabel}</small>}
                    </td>
                    <td>
                      <strong style={{ color: '#147252', fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace' }}>
                        {formatINR(imp.total_amount)}
                      </strong>
                    </td>
                    <td>
                      <span className={statusBadgeClass(imp.processing_status)}>
                        {imp.processing_status.replaceAll('_', ' ')}
                      </span>
                    </td>
                    <td>
                      {payStatus ? (
                        <span className={payStatus === 'PAID' ? 'badge active' : 'badge medium'}>
                          {payStatus}
                        </span>
                      ) : (
                        <span className="subtle-text">—</span>
                      )}
                    </td>
                    <td>{safeDateLabel(imp.invoice_date || imp.created_at)}</td>
                    <td style={{ textAlign: 'right' }}>
                      <button
                        type="button"
                        className="secondary-button"
                        style={{ minHeight: 30, padding: '0 11px', fontSize: 12 }}
                        onClick={() => void onOpenReceipt(imp.id)}
                      >
                        {imp.processing_status === 'review_required' ? 'Review' : 'Track'}
                      </button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
