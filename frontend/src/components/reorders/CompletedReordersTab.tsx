import { FileCheck2 } from 'lucide-react'
import { formatINR, safeDateLabel } from '../../lib/format'
import type { ReorderOverview } from '../../types'

interface CompletedReordersTabProps {
  items: ReorderOverview['completed_reorders']
}

export default function CompletedReordersTab({ items }: CompletedReordersTabProps) {
  return (
    <div className="space-y-4" role="tabpanel" id="panel-completed" aria-labelledby="tab-completed">
      <div className="flex items-center justify-between">
        <h2 className="text-lg font-semibold text-slate-900">Generated Purchase Orders</h2>
        <span className="text-xs text-slate-600">Formal purchase orders sent to suppliers</span>
      </div>

      {items.length === 0 ? (
        <div className="p-12 text-center rounded-xl bg-white border border-slate-200 text-slate-600">
          <FileCheck2 size={36} className="mx-auto text-slate-600 mb-2 opacity-60" />
          <p className="font-medium text-slate-900">No purchase orders generated yet.</p>
          <p className="text-sm mt-1">Select items in the Reorder Stock Table and click Create PO to generate one.</p>
        </div>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
          <table className="w-full text-left text-sm text-slate-700">
            <thead className="bg-slate-50 text-xs uppercase text-slate-600 border-b border-slate-200">
              <tr>
                <th className="py-3 px-4">PO Number</th>
                <th className="py-3 px-4">Supplier</th>
                <th className="py-3 px-4">Items</th>
                <th className="py-3 px-4">Total Amount</th>
                <th className="py-3 px-4">Status</th>
                <th className="py-3 px-4">Created Date</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200">
              {items.map((po) => (
                <tr key={String(po.id)} className="hover:bg-slate-50 transition">
                  <td className="py-3 px-4 font-mono font-medium text-slate-900">{po.po_number}</td>
                  <td className="py-3 px-4 text-xs text-slate-700">{po.supplier_name}</td>
                  <td className="py-3 px-4 font-mono">{po.item_count} items</td>
                  <td className="py-3 px-4 font-semibold text-emerald-700 font-mono">
                    {formatINR(po.total_amount || 0)}
                  </td>
                  <td className="py-3 px-4">
                    <span
                      className={`px-2.5 py-0.5 rounded-full text-xs font-semibold ${
                        po.status === 'received'
                          ? 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                          : po.status === 'approved'
                          ? 'bg-blue-50 text-blue-700 border border-blue-200'
                          : 'bg-amber-50 text-amber-700 border border-amber-200'
                      }`}
                    >
                      {po.status.replaceAll('_', ' ').toUpperCase()}
                    </span>
                  </td>
                  <td className="py-3 px-4 text-xs text-slate-600">
                    {po.created_at ? safeDateLabel(po.created_at) : 'Recent'}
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
