import type { CSSProperties } from 'react'
import { ExternalLink, FileCheck2 } from 'lucide-react'
import { formatINR, safeDateLabel } from '../../lib/format'
import type { ReorderOverview } from '../../types'

interface CompletedReordersTabProps {
  items: ReorderOverview['completed_reorders']
  onOpenPurchaseOrders?: () => void
}

function poStatusStyle(status: string): CSSProperties {
  switch (status.toLowerCase()) {
    case 'draft':
      return { background: '#fff7e4', color: '#8a560b', border: '1px solid #f0dcaa' }
    case 'approved':
      return { background: '#e7f7ef', color: '#147252', border: '1px solid #bde6cf' }
    case 'ordered':
      return { background: '#e4f3f1', color: '#0f766e', border: '1px solid #b5ded9' }
    case 'partially_received':
      return { background: '#fff3e9', color: '#a45c21', border: '1px solid #f0d3b8' }
    case 'received':
      return { background: '#d7f2e5', color: '#0b392f', border: '1px solid #9fd8bc' }
    case 'cancelled':
      return { background: '#fff0ee', color: '#b84737', border: '1px solid #f5c6c0' }
    default:
      return { background: '#edf2ef', color: '#52635b', border: '1px solid #d9e3de' }
  }
}

export default function CompletedReordersTab({ items, onOpenPurchaseOrders }: CompletedReordersTabProps) {
  return (
    <section className="panel table-panel" role="tabpanel" id="panel-completed" aria-labelledby="tab-completed">
      <div className="table-toolbar flex-wrap gap-3">
        <div>
          <strong className="text-[14px] text-[#17382e] block">Generated Purchase Orders</strong>
          <small className="text-[12px] text-[#52645c]">
            Track draft, approved, ordered, and received purchase orders. Manage approvals on Purchase Orders.
          </small>
        </div>
        {onOpenPurchaseOrders && (
          <button
            type="button"
            onClick={onOpenPurchaseOrders}
            className="secondary-button"
          >
            <ExternalLink size={14} />
            <span>Open Purchase Orders</span>
          </button>
        )}
      </div>

      {items.length === 0 ? (
        <div className="empty-state">
          <FileCheck2 size={36} className="mx-auto text-[#62736b] mb-2 opacity-60" />
          <p className="font-semibold text-[#17382e] m-0">No purchase orders generated yet.</p>
          <p className="text-[13px] mt-1 mb-0">Select items in the Reorder Stock Table and click Create PO to generate a draft order.</p>
          {onOpenPurchaseOrders && (
            <button type="button" onClick={onOpenPurchaseOrders} className="secondary-button mt-4">
              <ExternalLink size={14} />
              <span>Open Purchase Orders</span>
            </button>
          )}
        </div>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>PO Number</th>
                <th>Supplier</th>
                <th>Items</th>
                <th>Total Amount</th>
                <th>Status</th>
                <th>Created Date</th>
              </tr>
            </thead>
            <tbody>
              {items.map((po) => {
                const statusClass = po.status.toLowerCase().replaceAll('_', '-')
                return (
                  <tr key={String(po.id)}>
                    <td className="font-mono font-semibold text-[#17382e]">{po.po_number}</td>
                    <td>{po.supplier_name}</td>
                    <td className="font-mono">{po.item_count} {po.item_count === 1 ? 'item' : 'items'}</td>
                    <td className="font-mono font-semibold text-[#147252]">
                      {formatINR(po.total_amount || 0)}
                    </td>
                    <td>
                      <span
                        className={`badge ${statusClass}`}
                        style={poStatusStyle(po.status)}
                      >
                        {po.status.replaceAll('_', ' ')}
                      </span>
                    </td>
                    <td className="text-[12px] text-[#52645c]">
                      {po.created_at ? safeDateLabel(po.created_at) : 'Recent'}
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
