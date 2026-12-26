import { History, Plus } from 'lucide-react'
import { formatINR, safeDateLabel } from '../../lib/format'
import type { ReorderItem } from '../../types'

interface PreviouslyOrderedTabProps {
  items: ReorderItem[]
  busyItem: number | null
  onAddToReorder: (item: ReorderItem, qty?: number, reason?: string) => void
}

export default function PreviouslyOrderedTab({
  items,
  busyItem,
  onAddToReorder
}: PreviouslyOrderedTabProps) {
  return (
    <div className="space-y-4" role="tabpanel" id="panel-previously-ordered" aria-labelledby="tab-previously-ordered">
      <div className="flex items-center justify-between">
        <h2 className="text-lg font-semibold text-slate-900">Repeat Previous Purchases</h2>
        <span className="text-xs text-slate-600">Quickly re-order goods from verified historical invoices</span>
      </div>

      {items.length === 0 ? (
        <div className="p-12 text-center rounded-xl bg-white border border-slate-200 text-slate-600">
          <History size={36} className="mx-auto text-slate-600 mb-2 opacity-60" />
          <p className="font-medium text-slate-900">No past purchases found.</p>
          <p className="text-sm mt-1">Once supplier invoices are confirmed, items will appear here for quick reordering.</p>
        </div>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
          <table className="w-full text-left text-sm text-slate-700">
            <thead className="bg-slate-50 text-xs uppercase text-slate-600 border-b border-slate-200">
              <tr>
                <th className="py-3 px-4">Product</th>
                <th className="py-3 px-4">Supplier</th>
                <th className="py-3 px-4">Last Price</th>
                <th className="py-3 px-4">Last Quantity</th>
                <th className="py-3 px-4">Last Order Date</th>
                <th className="py-3 px-4 text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200">
              {items.map((item) => (
                <tr key={item.product_id} className="hover:bg-slate-50 transition">
                  <td className="py-3 px-4">
                    <div className="font-medium text-slate-900">{item.product_name}</div>
                    <div className="text-xs text-slate-600 font-mono">{item.sku}</div>
                  </td>
                  <td className="py-3 px-4 text-xs text-slate-700">{item.supplier_name}</td>
                  <td className="py-3 px-4 font-mono text-xs">{formatINR(item.previous_price ?? item.purchase_price ?? 0)}</td>
                  <td className="py-3 px-4 font-semibold text-slate-900">{item.last_order_quantity} {item.unit || ''}</td>
                  <td className="py-3 px-4 text-xs text-slate-600">
                    {item.last_order_date ? safeDateLabel(item.last_order_date) : 'Recent'}
                  </td>
                  <td className="py-3 px-4 text-right">
                    <button
                      type="button"
                      onClick={() => onAddToReorder(item, item.last_order_quantity, 'Repeat previous purchase order')}
                      disabled={busyItem === item.product_id}
                      className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white font-medium text-xs transition"
                    >
                      <Plus size={13} />
                      <span>{busyItem === item.product_id ? 'Adding…' : `Reorder (${item.last_order_quantity})`}</span>
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
