import { Plus, TrendingUp } from 'lucide-react'
import type { ReorderItem } from '../../types'

interface SuggestedReordersTabProps {
  items: ReorderItem[]
  busyItem: number | null
  onAddToReorder: (item: ReorderItem, qty?: number, reason?: string) => void
}

export default function SuggestedReordersTab({
  items,
  busyItem,
  onAddToReorder
}: SuggestedReordersTabProps) {
  return (
    <section className="space-y-4" role="tabpanel" id="panel-suggested" aria-labelledby="tab-suggested">
      <div className="panel table-toolbar rounded-[10px] border border-[#e3e9e5]">
        <div>
          <strong className="text-[14px] text-[#17382e] block">Replenishment Suggestions</strong>
          <small className="text-[12px] text-[#52645c]">Human approval is required before adding items to a purchase order.</small>
        </div>
        <span>{items.length} {items.length === 1 ? 'suggestion' : 'suggestions'}</span>
      </div>

      {items.length === 0 ? (
        <div className="panel empty-state">
          <TrendingUp size={36} className="mx-auto text-[#62736b] mb-2 opacity-60" />
          <p className="font-semibold text-[#17382e] m-0">No reorder suggestions right now.</p>
          <p className="text-[13px] mt-1 mb-0">All low-stock items are either already in your basket or stock levels are healthy.</p>
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {items.map((item) => {
            const displayReason = item.reason?.trim() || 'Replenishment suggestion'
            return (
              <div key={item.product_id} className="panel flex flex-col justify-between gap-4">
                <div>
                  <div className="flex items-start justify-between gap-3">
                    <div>
                      <h3 className="font-semibold text-[#17382e] text-[15px] m-0">{item.product_name}</h3>
                      <p className="text-[12px] text-[#52645c] mt-1 mb-0">Supplier: {item.supplier_name || 'Unassigned'}</p>
                    </div>
                    <span className="badge medium shrink-0">{displayReason}</span>
                  </div>

                  <div className="metric-chips mt-4">
                    <div className="metric-chip">
                      <small>Current Stock</small>
                      <strong>{item.current_stock} {item.unit || ''}</strong>
                    </div>
                    <div className="metric-chip">
                      <small>Reorder Level</small>
                      <strong>{item.reorder_level} {item.unit || ''}</strong>
                    </div>
                    <div className="metric-chip">
                      <small>Suggested</small>
                      <strong className="text-[#147252]">{item.suggested_quantity} {item.unit || ''}</strong>
                    </div>
                  </div>
                </div>

                <div className="pt-3 border-t border-[#edf1ee] flex items-center justify-between gap-3">
                  <span className="text-[12px] text-[#52645c]">
                    {item.last_order_quantity != null && item.last_order_quantity > 0
                      ? `Last order: ${item.last_order_quantity} ${item.unit || 'units'}`
                      : 'No prior order'}
                  </span>
                  <button
                    type="button"
                    disabled={busyItem === item.product_id}
                    onClick={() => onAddToReorder(item, item.suggested_quantity, displayReason)}
                    className="btn-sm btn-action disabled:opacity-50"
                  >
                    <Plus size={14} />
                    <span>{busyItem === item.product_id ? 'Adding…' : 'Add to Reorder'}</span>
                  </button>
                </div>
              </div>
            )
          })}
        </div>
      )}
    </section>
  )
}
