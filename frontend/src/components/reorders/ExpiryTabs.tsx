import { Barcode, Calendar, CheckCircle2, Clock, Plus } from 'lucide-react'
import { safeDateLabel } from '../../lib/format'
import type { ReorderItem } from '../../types'

interface ExpiredStockTabProps {
  items: ReorderItem[]
  busyItem: number | null
  onAddToReorder: (item: ReorderItem, qty?: number, reason?: string) => void
}

export function ExpiredStockTab({ items, busyItem, onAddToReorder }: ExpiredStockTabProps) {
  return (
    <div className="space-y-4" role="tabpanel" id="panel-expired-stock" aria-labelledby="tab-expired-stock">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold text-slate-900 flex items-center gap-2">
            <Clock size={18} className="text-amber-700" />
            <span>Expired Stock Batches Requiring Reorder</span>
          </h2>
          <p className="text-xs text-slate-600 mt-0.5">
            Condition B: Inventory batches where Expiry Date ≤ Current Date. Reorders replenishment without deleting stock.
          </p>
        </div>
      </div>

      {items.length === 0 ? (
        <div className="p-12 text-center rounded-xl bg-white border border-slate-200 text-slate-600">
          <CheckCircle2 size={36} className="mx-auto text-emerald-700 mb-2 opacity-80" />
          <p className="font-medium text-slate-900">No expired stock detected in store batches.</p>
          <p className="text-sm mt-1">All current inventory batches are active and within safe shelf life dates.</p>
        </div>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
          <table className="w-full text-left text-sm text-slate-700">
            <thead className="bg-slate-50 text-xs uppercase text-slate-600 border-b border-slate-200">
              <tr>
                <th className="py-3 px-4">Product Details</th>
                <th className="py-3 px-4">Expired Units</th>
                <th className="py-3 px-4">Earliest Expiry</th>
                <th className="py-3 px-4">Expired Batches</th>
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
                    <div className="text-xs text-slate-600 font-mono flex items-center gap-2 mt-0.5">
                      <span>{item.sku}</span>
                      {item.barcode && (
                        <span className="text-indigo-700 flex items-center gap-0.5">
                          <Barcode size={12} /> {item.barcode}
                        </span>
                      )}
                    </div>
                  </td>
                  <td className="py-3 px-4">
                    <span className="px-2.5 py-0.5 rounded-full text-xs font-semibold bg-amber-50 text-amber-700 border border-amber-200">
                      {item.expired_quantity || 0} {item.unit || 'units'} expired
                    </span>
                  </td>
                  <td className="py-3 px-4 text-xs font-mono text-rose-700">
                    {item.earliest_expiry ? safeDateLabel(item.earliest_expiry) : 'Expired'}
                  </td>
                  <td className="py-3 px-4 font-mono text-slate-700">{item.expired_batches_count || 1} batch(es)</td>
                  <td className="py-3 px-4 text-xs text-slate-700">{item.supplier_name}</td>
                  <td className="py-3 px-4 font-semibold text-emerald-700">
                    {item.suggested_quantity} {item.unit || 'units'}
                  </td>
                  <td className="py-3 px-4 text-right">
                    <button
                      type="button"
                      onClick={() => onAddToReorder(item, item.suggested_quantity, `Expired stock replacement: ${item.expired_quantity} ${item.unit || 'units'}`)}
                      disabled={busyItem === item.product_id}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-amber-700 hover:bg-amber-500 disabled:opacity-50 text-white font-medium text-xs transition shadow-sm"
                    >
                      <Plus size={14} />
                      <span>{busyItem === item.product_id ? 'Adding…' : 'Reorder Replacement'}</span>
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

interface ExpiringSoonTabProps {
  items: ReorderItem[]
  warningDays: number
  busyItem: number | null
  onAddToReorder: (item: ReorderItem, qty?: number, reason?: string) => void
}

export function ExpiringSoonTab({ items, warningDays, busyItem, onAddToReorder }: ExpiringSoonTabProps) {
  return (
    <div className="space-y-4" role="tabpanel" id="panel-expiring-soon" aria-labelledby="tab-expiring-soon">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold text-slate-900 flex items-center gap-2">
            <Calendar size={18} className="text-yellow-700" />
            <span>Expiring Soon Products (Next {warningDays} Days)</span>
          </h2>
          <p className="text-xs text-slate-600 mt-0.5">
            Configurable warning window enables proactive replenishment orders before stock expires on the shelf.
          </p>
        </div>
      </div>

      {items.length === 0 ? (
        <div className="p-12 text-center rounded-xl bg-white border border-slate-200 text-slate-600">
          <CheckCircle2 size={36} className="mx-auto text-emerald-700 mb-2 opacity-80" />
          <p className="font-medium text-slate-900">No batches expiring within {warningDays} days.</p>
          <p className="text-sm mt-1">Inventory freshness is well within normal thresholds.</p>
        </div>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
          <table className="w-full text-left text-sm text-slate-700">
            <thead className="bg-slate-50 text-xs uppercase text-slate-600 border-b border-slate-200">
              <tr>
                <th className="py-3 px-4">Product Details</th>
                <th className="py-3 px-4">Expiring Qty</th>
                <th className="py-3 px-4">Expiry Date</th>
                <th className="py-3 px-4">Current Stock</th>
                <th className="py-3 px-4">Supplier</th>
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
                  <td className="py-3 px-4">
                    <span className="px-2.5 py-0.5 rounded-full text-xs font-semibold bg-yellow-50 text-yellow-400 border border-yellow-200">
                      {item.expiring_quantity || 0} {item.unit || 'units'}
                    </span>
                  </td>
                  <td className="py-3 px-4 font-mono text-yellow-700 text-xs">
                    {item.earliest_expiry ? safeDateLabel(item.earliest_expiry) : '—'}
                  </td>
                  <td className="py-3 px-4 font-mono text-slate-700">{item.current_stock}</td>
                  <td className="py-3 px-4 text-xs text-slate-600">{item.supplier_name}</td>
                  <td className="py-3 px-4 text-right">
                    <button
                      type="button"
                      onClick={() => onAddToReorder(item, item.suggested_quantity, `Expiring soon warning (${item.earliest_expiry})`)}
                      disabled={busyItem === item.product_id}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-yellow-700 hover:bg-yellow-500 disabled:opacity-50 text-white font-medium text-xs transition shadow-sm"
                    >
                      <Plus size={14} />
                      <span>{busyItem === item.product_id ? 'Adding…' : 'Reorder Proactively'}</span>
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
