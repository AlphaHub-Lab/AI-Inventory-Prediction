import { useRef, useState } from 'react'
import { AlertTriangle, Barcode, CheckCircle2, RefreshCw, UploadCloud, X } from 'lucide-react'
import Modal from '../Modal'
import type { WholesalerCandidate } from '../../types'
import type { WholesalerDocState } from './types'

interface WholesalerModalProps {
  open: boolean
  data: WholesalerDocState | null
  uploading: boolean
  confirming: boolean
  error: string | null
  supportsExpiry: boolean
  onClose: () => void
  onUploadFile: (file: File) => void
  onResetFile: () => void
  onSelectCandidate: (rowIndex: number, candidate: WholesalerCandidate) => void
  onClearCandidate?: (rowIndex: number) => void
  onConfirm: () => void
}

export default function WholesalerModal({
  open,
  data,
  uploading,
  confirming,
  error,
  supportsExpiry,
  onClose,
  onUploadFile,
  onResetFile,
  onSelectCandidate,
  onClearCandidate,
  onConfirm
}: WholesalerModalProps) {
  const fileInputRef = useRef<HTMLInputElement>(null)
  const [dragging, setDragging] = useState(false)
  const readyCount = data ? data.items.filter((i) => i.status === 'matched' && Number.isFinite(i.quantity) && i.quantity > 0).length : 0
  const skippedCount = data ? Math.max(0, data.items.length - readyCount) : 0

  return (
    <Modal
      open={open}
      onClose={() => {
        if (!confirming) onClose()
      }}
      closeOnBackdrop={!confirming}
      titleId="wholesaler-modal-title"
      backdropClassName="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 overflow-y-auto"
      className="max-w-5xl! bg-white border border-slate-200 rounded-2xl w-full p-6 space-y-5 shadow-2xl my-8"
    >
      <div className="flex items-center justify-between pb-3 border-b border-slate-200">
        <div>
          <h3 id="wholesaler-modal-title" className="text-xl font-bold text-slate-900 flex items-center gap-2">
            <UploadCloud size={22} className="text-blue-700" />
            <span>Import Supplier / Wholesaler Delivery File</span>
          </h3>
          <p className="text-xs text-slate-600 mt-1">
            Upload delivery files (CSV, Excel, PDF, Images). Uses strict matching priority (Barcode &gt; SKU &gt; Serial &gt; Variant &gt; Name). Review before confirming stock.
          </p>
        </div>
        <button
          type="button"
          aria-label="Close wholesaler import modal"
          disabled={confirming}
          onClick={onClose}
          className="text-slate-600 hover:text-slate-900 disabled:opacity-50"
        >
          <X size={20} />
        </button>
      </div>

      {error && (
        <div role="alert" className="p-3 rounded-xl bg-rose-50 border border-rose-200 text-rose-700 text-xs flex items-center gap-2">
          <AlertTriangle size={16} />
          <span>{error}</span>
        </div>
      )}

      {data?.duplicate_delivery_warning && (
        <div className="p-4 rounded-xl bg-amber-50 border border-amber-200 text-amber-700 text-xs flex items-center gap-2">
          <AlertTriangle size={18} className="text-amber-700 shrink-0" />
          <span>{data.duplicate_delivery_warning}</span>
        </div>
      )}

      {!data && (
        <div>
          <input
            type="file"
            ref={fileInputRef}
            className="hidden"
            accept=".csv,.xlsx,.xls,.pdf,.png,.jpg,.jpeg,.webp,.txt,.json"
            onChange={(e) => {
              const file = e.target.files?.[0]
              e.target.value = ''
              if (file) onUploadFile(file)
            }}
          />
          <button
            type="button"
            disabled={uploading}
            aria-label="Choose or drop delivery file"
            onClick={() => fileInputRef.current?.click()}
            onDragOver={(e) => {
              e.preventDefault()
              if (!uploading) setDragging(true)
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              e.preventDefault()
              setDragging(false)
              if (uploading) return
              const file = e.dataTransfer.files?.[0]
              if (file) onUploadFile(file)
            }}
            className={`w-full border-2 border-dashed rounded-2xl p-8 text-center cursor-pointer transition group disabled:opacity-60 disabled:cursor-wait ${
              dragging ? 'border-blue-500 bg-blue-50/40' : 'border-slate-200 hover:border-blue-500 bg-white hover:bg-slate-50'
            }`}
          >
            <div className="w-12 h-12 rounded-xl bg-blue-50 border border-blue-200 text-blue-700 flex items-center justify-center mx-auto mb-3 group-hover:scale-105 transition">
              <UploadCloud size={24} />
            </div>
            <p className="font-semibold text-slate-900 text-base">Click or drag a supplier delivery file here</p>
            <p className="text-xs text-slate-600 mt-1">
              Supports CSV, XLSX, XLS, PDF, PNG, JPG, and JSON (max 15 MB)
            </p>
            {uploading && (
              <div className="mt-4 flex items-center justify-center gap-2 text-sm text-blue-700">
                <RefreshCw size={16} className="animate-spin" />
                <span>Extracting line items, preserving barcodes &amp; serials, and matching catalog…</span>
              </div>
            )}
          </button>
        </div>
      )}

      {data && (
        <div className="space-y-4">
          <div className="p-4 rounded-xl bg-white border border-slate-200 flex flex-wrap items-center justify-between gap-4 text-xs">
            <div>
              <span className="text-slate-600">Supplier: </span>
              <strong className="text-slate-900 text-sm">{data.supplier_name}</strong>
              <span className="mx-2 text-slate-600">|</span>
              <span className="text-slate-600">Invoice: </span>
              <strong className="text-slate-900 font-mono">{data.invoice_number}</strong>
            </div>

            {data.summary && (
              <div className="flex flex-wrap items-center gap-3">
                <span className="px-2.5 py-1 rounded bg-slate-50 text-slate-700">
                  Total Rows: <strong>{data.summary.total_rows}</strong>
                </span>
                <span className="px-2.5 py-1 rounded bg-emerald-50 text-emerald-700 border border-emerald-200">
                  Matched: <strong>{data.summary.matched}</strong>
                </span>
                {data.summary.needs_review > 0 && (
                  <span className="px-2.5 py-1 rounded bg-amber-50 text-amber-700 border border-amber-200">
                    Needs Review: <strong>{data.summary.needs_review}</strong>
                  </span>
                )}
                {data.summary.invalid > 0 && (
                  <span className="px-2.5 py-1 rounded bg-rose-50 text-rose-700 border border-rose-200">
                    Invalid: <strong>{data.summary.invalid}</strong>
                  </span>
                )}
              </div>
            )}

            <button
              type="button"
              onClick={onResetFile}
              className="text-xs text-blue-700 hover:underline"
            >
              Upload Different File
            </button>
          </div>

          <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white max-h-80">
            <table className="w-full text-left text-xs text-slate-700">
              <thead className="bg-slate-50 text-[11px] uppercase text-slate-600 border-b border-slate-200 sticky top-0 z-10">
                <tr>
                  <th className="py-2.5 px-3">Imported Item</th>
                  <th className="py-2.5 px-3">Matched Catalog Product</th>
                  <th className="py-2.5 px-3">Quantity</th>
                  <th className="py-2.5 px-3">Barcode</th>
                  <th className="py-2.5 px-3">Serial / Batch</th>
                  {supportsExpiry && <th className="py-2.5 px-3">Expiry</th>}
                  <th className="py-2.5 px-3">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200">
                {data.items.map((item, idx) => {
                  const isReview = item.status === 'needs_review'
                  const isMatched = item.status === 'matched'
                  const isNotFound = item.status === 'not_found'

                  return (
                    <tr key={item.id ?? idx} className="hover:bg-slate-50">
                      <td className="py-2.5 px-3">
                        <div className="font-semibold text-slate-900">{item.raw_product_name}</div>
                        {item.size && (
                          <div className="text-[10px] text-purple-700">Variant: {item.color} {item.size}</div>
                        )}
                        {item.error_message && (
                          <div className="text-[10px] text-rose-700">{item.error_message}</div>
                        )}
                      </td>
                      <td className="py-2.5 px-3">
                        {isReview && item.candidates && item.candidates.length > 0 ? (
                          <div className="space-y-1">
                            <div className="text-[10px] text-amber-700 font-semibold">Multiple Matches - Select One:</div>
                            <select
                              aria-label={`Select catalog match for ${item.raw_product_name}`}
                              onChange={(e) => {
                                const cand = item.candidates?.find((c) => c.product_id === Number(e.target.value))
                                if (cand) onSelectCandidate(idx, cand)
                              }}
                              className="bg-white border border-amber-200 rounded px-2 py-1 text-xs text-slate-900 max-w-xs"
                              defaultValue=""
                            >
                              <option value="" disabled>Choose matching product…</option>
                              {item.candidates.map((c) => (
                                <option key={c.product_id} value={c.product_id}>
                                  {c.product_name} {c.size ? `(${c.size})` : ''} - Match score: {Math.round(c.score * 100)}%
                                </option>
                              ))}
                            </select>
                          </div>
                        ) : isMatched ? (
                          <div className="flex flex-col items-start gap-1">
                            <span className="font-semibold text-emerald-700">{item.matched_product_name}</span>
                            {onClearCandidate && item.candidates && item.candidates.length > 0 && (
                              <button
                                type="button"
                                onClick={() => onClearCandidate(idx)}
                                className="text-[11px] text-blue-700 hover:underline"
                              >
                                Change match
                              </button>
                            )}
                          </div>
                        ) : isNotFound ? (
                          <span className="text-slate-600 italic">Not Found in Catalog</span>
                        ) : (
                          <span className="text-slate-600">—</span>
                        )}
                      </td>
                      <td className="py-2.5 px-3 font-mono font-bold text-slate-900">
                        {item.quantity} {item.unit || ''}
                      </td>
                      <td className="py-2.5 px-3 font-mono text-indigo-700">
                        {item.barcode ? (
                          <span className="flex items-center gap-1"><Barcode size={13} /> {item.barcode}</span>
                        ) : (
                          '—'
                        )}
                      </td>
                      <td className="py-2.5 px-3 font-mono text-slate-700">
                        {item.serial_number ? `SN: ${item.serial_number}` : item.batch_number ? `Lot: ${item.batch_number}` : '—'}
                      </td>
                      {supportsExpiry && (
                        <td className="py-2.5 px-3 text-slate-600 font-mono">
                          {item.expiry_date || '—'}
                        </td>
                      )}
                      <td className="py-2.5 px-3">
                        <span
                          className={`px-2 py-0.5 rounded-full text-[10px] font-semibold uppercase ${
                            isMatched
                              ? 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                              : isReview
                              ? 'bg-amber-50 text-amber-700 border border-amber-200'
                              : isNotFound
                              ? 'bg-blue-50 text-blue-700 border border-blue-200'
                              : 'bg-rose-50 text-rose-700 border border-rose-200'
                          }`}
                        >
                          {item.status?.replaceAll('_', ' ') || 'Unknown'}
                        </span>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>

          <div className="pt-3 border-t border-slate-200 flex flex-col sm:flex-row items-center justify-between gap-3">
            <div className="text-xs text-slate-600">
              Ready to Add into Stock:{' '}
              <strong className="text-emerald-700 font-mono text-sm">{readyCount} items</strong>
              {skippedCount > 0 && (
                <span className="ml-2 text-amber-800">
                  ({skippedCount} unmatched or invalid {skippedCount === 1 ? 'row' : 'rows'} will be skipped)
                </span>
              )}
            </div>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={confirming}
                onClick={onClose}
                className="px-4 py-2 rounded-xl bg-slate-50 hover:bg-slate-100 text-slate-700 text-sm font-medium transition disabled:opacity-50"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={onConfirm}
                disabled={confirming || readyCount === 0}
                className="px-5 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white font-semibold text-sm transition shadow-lg shadow-emerald-600/20 flex items-center gap-2"
              >
                {confirming ? <RefreshCw size={16} className="animate-spin" /> : <CheckCircle2 size={16} />}
                <span>Confirm &amp; Add Directly to Stock</span>
              </button>
            </div>
          </div>
        </div>
      )}
    </Modal>
  )
}
