import { FileCheck2, RefreshCw } from 'lucide-react'
import { formatINR, safeDateLabel } from '../../lib/format'
import type { ReceiptImport } from '../../types'

interface ReceiptHistoryTableProps {
  imports: ReceiptImport[]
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
    <div className="space-y-4" role="tabpanel" aria-label="Receipt history">
      <div className="flex items-center justify-between">
        <h2 className="text-lg font-semibold text-[#17382e]">Receipt Ingestion History</h2>
        <button
          type="button"
          aria-label="Refresh receipt history"
          onClick={() => void onRefresh()}
          disabled={loading}
          className="rounded-lg border border-[#d9e3de] bg-white p-1.5 text-[#30443d] transition hover:bg-[#f4f8f6] disabled:opacity-50"
        >
          <RefreshCw size={15} className={loading ? 'animate-spin' : ''} />
        </button>
      </div>

      {imports.length === 0 ? (
        <div className="rounded-xl border border-[#e5ece8] bg-white p-12 text-center text-[#52645c] shadow-sm">
          <FileCheck2 size={36} className="mx-auto mb-2 text-[#8ba198] opacity-70" />
          <p className="font-medium text-[#17382e]">No receipts processed yet.</p>
          <p className="mt-1 text-sm">Upload a receipt or invoice to test automated processing.</p>
        </div>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-[#e5ece8] bg-white shadow-sm">
          <table className="w-full text-left text-sm text-[#32443d]">
            <thead className="border-b border-[#e5ece8] bg-[#f9faf9] text-xs uppercase text-[#52645c]">
              <tr>
                <th className="px-4 py-3">Invoice #</th>
                <th className="px-4 py-3">Supplier</th>
                <th className="px-4 py-3">Uploaded By</th>
                <th className="px-4 py-3">Total Amount</th>
                <th className="px-4 py-3">AI Score</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3">Date</th>
                <th className="px-4 py-3 text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#edf0ee]">
              {imports.map((imp) => (
                <tr key={imp.id} className="transition hover:bg-[#f4f8f6]">
                  <td className="px-4 py-3 font-mono font-medium text-[#17382e]">
                    {imp.invoice_number || `REC-${imp.id}`}
                  </td>
                  <td className="px-4 py-3 text-xs text-[#32443d]">
                    {imp.supplier_name || 'Vendor'}
                  </td>
                  <td className="px-4 py-3 text-xs text-[#52645c]">{imp.uploaded_by}</td>
                  <td className="px-4 py-3 font-mono font-semibold text-[#147252]">
                    {formatINR(imp.total_amount)}
                  </td>
                  <td className="px-4 py-3 text-xs">
                    <span className="rounded border border-[#cce8d8] bg-[#eaf7f0] px-2 py-0.5 font-mono font-semibold text-[#0f766e]">
                      {imp.ai_confidence}%
                    </span>
                  </td>
                  <td className="px-4 py-3">
                    <span
                      className={`rounded-full border px-2.5 py-0.5 text-xs font-semibold ${
                        imp.processing_status === 'imported'
                          ? 'border-[#c2ebd7] bg-[#e7f7ef] text-[#147252]'
                          : imp.processing_status === 'review_required'
                          ? 'border-[#f0d8a8] bg-[#fff7e4] text-[#8a560b]'
                          : 'border-[#dfe9e3] bg-[#edf2ef] text-[#52635b]'
                      }`}
                    >
                      {imp.processing_status.replaceAll('_', ' ').toUpperCase()}
                    </span>
                  </td>
                  <td className="px-4 py-3 text-xs text-[#52645c]">
                    {safeDateLabel(imp.created_at)}
                  </td>
                  <td className="px-4 py-3 text-right">
                    <button
                      type="button"
                      onClick={() => void onOpenReceipt(imp.id)}
                      className="rounded-md border border-[#d9e3de] bg-white px-3 py-1 text-xs font-medium text-[#30443d] transition hover:bg-[#0b392f] hover:text-white"
                    >
                      {imp.processing_status === 'review_required' ? 'Review' : 'View Details'}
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
