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
    <div className="space-y-4" role="tabpanel" id="panel-suggested" aria-labelledby="tab-suggested">
      <div className="flex items-center justify-between">
        <h2 className="text-lg font-semibold text-slate-900">Algorithm &amp; Stock Velocity Suggestions</h2>
        <span className="text-xs text-slate-600">Human approval is required before purchase</span>
      </div>

      {items.length === 0 ? (
        <div className="p-12 text-center rounded-xl bg-white border border-slate-200 text-slate-600">
          <TrendingUp size={36} className="mx-auto text-slate-600 mb-2 opacity-60" />
          <p className="font-medium text-slate-900">No reorder suggestions right now.</p>
          <p className="text-sm mt-1">All low-stock items are either already in your basket or stock levels are healthy.</p>
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {items.map((item) => (
            <div key={item.product_id} className="p-4 rounded-xl bg-white border border-slate-200 flex flex-col justify-between">
              <div>
                <div className="flex items-start justify-between">
                  <div>
                    <h3 className="font-semibold text-slate-900 text-base">{item.product_name}</h3>
                    <p className="text-xs text-slate-600 mt-0.5">Supplier: {item.supplier_name}</p>
                  </div>
                  <span className="px-2.5 py-1 rounded-full text-xs font-semibold bg-amber-50 text-amber-400 border border-amber-200">
                    {item.reason}
                  </span>
                </div>

                <div className="grid grid-cols-3 gap-2 mt-4 p-3 rounded-lg bg-slate-50 text-xs">
                  <div>
                    <div className="text-slate-600">Current Stock</div>
                    <div className="text-sm font-bold text-slate-900 mt-0.5">{item.current_stock} {item.unit || ''}</div>
                  </div>
                  <div>
                    <div className="text-slate-600">Reorder Level</div>
                    <div className="text-sm font-bold text-slate-900 mt-0.5">{item.reorder_level} {item.unit || ''}</div>
                  </div>
                  <div>
                    <div className="text-slate-600">Suggested</div>
                    <div className="text-sm font-bold text-emerald-700 mt-0.5">{item.suggested_quantity} {item.unit || ''}</div>
                  </div>
                </div>
              </div>

              <div className="mt-4 pt-3 border-t border-slate-200 flex items-center justify-between">
                <span className="text-xs text-slate-600">
                  {item.last_order_quantity != null && item.last_order_quantity > 0
                    ? `Last order: ${item.last_order_quantity} ${item.unit || 'units'}`
                    : 'No prior order'}
                </span>
                <button
                  type="button"
                  disabled={busyItem === item.product_id}
                  onClick={() => onAddToReorder(item, item.suggested_quantity, item.reason)}
                  className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white font-medium text-xs transition"
                >
                  <Plus size={14} />
                  <span>{busyItem === item.product_id ? 'Adding…' : 'Add to Reorder'}</span>
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
