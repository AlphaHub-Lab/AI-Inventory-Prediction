import { History, Plus } from 'lucide-react'
import { formatINR, safeDateLabel } from '../../lib/format'
import type { ReorderItem } from '../../types'

interface PreviouslyOrderedTabProps {
  items: ReorderItem[]
  allowDecimals: boolean
  busyItem: number | null
  onAddToReorder: (item: ReorderItem, qty?: number, reason?: string) => void
}

export default function PreviouslyOrderedTab({
  items,
  allowDecimals,
  busyItem,
  onAddToReorder
}: PreviouslyOrderedTabProps) {
  return (
    <section className="panel table-panel" role="tabpanel" id="panel-previously-ordered" aria-labelledby="tab-previously-ordered">
      <div className="table-toolbar">
        <div>
          <strong className="text-[14px] text-[#17382e] block">Repeat Previous Purchases</strong>
          <small className="text-[12px] text-[#52645c]">Quickly re-order goods from verified historical invoices.</small>
        </div>
        <span>{items.length} {items.length === 1 ? 'item' : 'items'}</span>
      </div>

      {items.length === 0 ? (
        <div className="empty-state">
          <History size={36} className="mx-auto text-[#62736b] mb-2 opacity-60" />
          <p className="font-semibold text-[#17382e] m-0">No past purchases found.</p>
          <p className="text-[13px] mt-1 mb-0">Once supplier invoices are confirmed, items will appear here for quick reordering.</p>
        </div>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Product</th>
                <th>Supplier</th>
                <th>Last Price</th>
                <th>Last Quantity</th>
                <th>Last Order Date</th>
                <th className="text-right">Action</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => {
                const rawQty = Number(item.last_order_quantity ?? item.suggested_quantity ?? 1)
                const safeRawQty = Number.isFinite(rawQty) && rawQty > 0 ? rawQty : 1
                const reorderQty = !allowDecimals ? Math.max(1, Math.ceil(safeRawQty)) : safeRawQty
                const wasRounded = !allowDecimals && !Number.isInteger(safeRawQty)

                return (
                  <tr key={item.product_id}>
                    <td>
                      <strong>{item.product_name}</strong>
                      <small className="sku-cell">{item.sku}</small>
                    </td>
                    <td>{item.supplier_name || 'Unassigned'}</td>
                    <td className="font-mono text-[12px]">{formatINR(item.previous_price ?? item.purchase_price ?? 0)}</td>
                    <td>
                      <strong>{item.last_order_quantity ?? reorderQty} {item.unit || ''}</strong>
                      {wasRounded && <small>Rounded up to {reorderQty} for integer units</small>}
                    </td>
                    <td className="text-[12px] text-[#52645c]">
                      {item.last_order_date ? safeDateLabel(item.last_order_date) : 'Recent'}
                    </td>
                    <td className="text-right">
                      <button
                        type="button"
                        onClick={() => onAddToReorder(item, reorderQty, 'Repeat previous purchase order')}
                        disabled={busyItem === item.product_id}
                        className="btn-sm btn-action disabled:opacity-50"
                      >
                        <Plus size={13} />
                        <span>{busyItem === item.product_id ? 'Adding…' : `Reorder (${reorderQty})`}</span>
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
