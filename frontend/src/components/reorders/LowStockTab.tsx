import { Barcode, CheckCircle2, Plus } from 'lucide-react'
import { safeDateLabel } from '../../lib/format'
import type { ReorderItem } from '../../types'
import type { StoreCapabilityFlags } from './types'

interface LowStockTabProps {
  items: ReorderItem[]
  flags: StoreCapabilityFlags
  busyItem: number | null
  onAddToReorder: (item: ReorderItem, qty?: number, reason?: string) => void
}

export default function LowStockTab({
  items,
  flags,
  busyItem,
  onAddToReorder
}: LowStockTabProps) {
  const { capability, isClothing } = flags

  return (
    <div className="space-y-4" role="tabpanel" id="panel-low-stock" aria-labelledby="tab-low-stock">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold text-slate-900">Products Below Reorder Threshold</h2>
          <p className="text-xs text-slate-600">Condition A: Current Stock ≤ Reorder Level</p>
        </div>
      </div>

      {items.length === 0 ? (
        <div className="p-12 text-center rounded-xl bg-white border border-slate-200 text-slate-600">
          <CheckCircle2 size={36} className="mx-auto text-emerald-700 mb-2 opacity-80" />
          <p className="font-medium text-slate-900">All product stock levels are healthy.</p>
          <p className="text-sm mt-1">No products are currently at or below their reorder threshold.</p>
        </div>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
          <table className="w-full text-left text-sm text-slate-700">
            <thead className="bg-slate-50 text-xs uppercase text-slate-600 border-b border-slate-200">
              <tr>
                <th className="py-3 px-4">Product Details</th>
                <th className="py-3 px-4">Current Stock</th>
                <th className="py-3 px-4">Reorder Level</th>
                <th className="py-3 px-4">Unit</th>
                <th className="py-3 px-4">Last Order</th>
                <th className="py-3 px-4">Supplier</th>
                <th className="py-3 px-4">Suggested Reorder</th>
                <th className="py-3 px-4 text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200">
              {items.map((item) => (
                <tr key={item.product_id} className="hover:bg-slate-50 transition">
                  <td className="py-3 px-4">
                    <div className="font-medium text-slate-900">{item.product_name}</div>
                    <div className="text-xs text-slate-600 font-mono flex flex-wrap items-center gap-2 mt-0.5">
                      <span>{item.sku}</span>
                      {item.barcode && (
                        <span className="text-indigo-700 flex items-center gap-0.5">
                          <Barcode size={12} /> {item.barcode}
                        </span>
                      )}
                      {isClothing && (item.size || item.color) && (
                        <span className="px-1.5 py-0.5 rounded bg-purple-50 text-purple-700 text-[10px]">
                          {item.color ? `${item.color} / ` : ''}{item.size || ''}
                        </span>
                      )}
                    </div>
                  </td>
                  <td className="py-3 px-4">
                    <span className="px-2.5 py-0.5 rounded-full text-xs font-semibold bg-rose-50 text-rose-700 border border-rose-200">
                      {item.current_stock}/{item.reorder_level}
                    </span>
                  </td>
                  <td className="py-3 px-4 font-mono text-slate-700">{item.reorder_level}</td>
                  <td className="py-3 px-4 text-xs font-mono">{item.unit || capability.default_unit}</td>
                  <td className="py-3 px-4 text-xs">
                    {item.last_order_quantity != null && item.last_order_quantity > 0 ? (
                      <div>
                        <span className="font-semibold text-slate-900">{item.last_order_quantity} {item.unit || 'units'}</span>
                        <div className="text-slate-600">
                          {item.last_order_date ? safeDateLabel(item.last_order_date) : 'Past order'}
                        </div>
                      </div>
                    ) : (
                      <span className="text-slate-600">—</span>
                    )}
                  </td>
                  <td className="py-3 px-4 text-xs text-slate-700">{item.supplier_name}</td>
                  <td className="py-3 px-4 font-semibold text-emerald-700">
                    {item.suggested_quantity} {item.unit || 'units'}
                  </td>
                  <td className="py-3 px-4 text-right">
                    <button
                      type="button"
                      onClick={() => onAddToReorder(item, item.suggested_quantity, `Low stock: ${item.current_stock} remaining`)}
                      disabled={busyItem === item.product_id}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white font-medium text-xs transition shadow-sm"
                    >
                      <Plus size={14} />
                      <span>{busyItem === item.product_id ? 'Adding…' : 'Add to Reorder'}</span>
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
