import type { CSSProperties } from 'react'
import { useEffect, useRef, useState } from 'react'
import { AlertTriangle, Barcode, CheckCircle2, RefreshCw, UploadCloud, X } from 'lucide-react'
import Modal from '../Modal'
import { safeDateLabel } from '../../lib/format'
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
  onUpdatePrice?: (rowIndex: number, price: number | undefined) => void
  onConfirm: () => void
}

function wholesalerStatusStyle(status?: string): CSSProperties {
  switch (status) {
    case 'matched':
      return { background: '#e7f7ef', color: '#147252', border: '1px solid #bde6cf' }
    case 'needs_review':
      return { background: '#fff7e4', color: '#8a560b', border: '1px solid #f0dcaa' }
    case 'not_found':
      return { background: '#e4f3f1', color: '#0f766e', border: '1px solid #b5ded9' }
    default:
      return { background: '#fff0ee', color: '#b84737', border: '1px solid #f5c6c0' }
  }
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
  onUpdatePrice,
  onConfirm
}: WholesalerModalProps) {
  const fileInputRef = useRef<HTMLInputElement>(null)
  const [dragging, setDragging] = useState(false)
  const [priceDrafts, setPriceDrafts] = useState<Record<number, string>>({})

  const docIdentity = data ? `${data.import_id ?? ''}|${data.file_hash ?? ''}|${data.filename}|${data.items.length}` : ''
  useEffect(() => {
    if (!data) {
      setPriceDrafts({})
      return
    }
    const next: Record<number, string> = {}
    data.items.forEach((item, idx) => {
      next[idx] = item.purchase_price != null && Number.isFinite(item.purchase_price) && item.purchase_price > 0
        ? String(item.purchase_price)
        : ''
    })
    setPriceDrafts(next)
  }, [docIdentity]) // eslint-disable-line react-hooks/exhaustive-deps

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
      backdropClassName="modal-backdrop"
      className="max-w-6xl! w-full space-y-4"
    >
      <div className="modal-header mb-0 pb-3 border-b border-[#e5ece8]">
        <div>
          <p className="eyebrow m-0">DELIVERY IMPORT</p>
          <h2 id="wholesaler-modal-title" className="flex items-center gap-2 mt-1">
            <UploadCloud size={20} className="text-[#0f766e]" />
            <span>Import Supplier / Wholesaler Delivery File</span>
          </h2>
          <p className="text-[12px] text-[#52645c] m-0 mt-1">
            Upload delivery files (CSV, Excel, PDF, Images). Uses strict matching priority (Barcode &gt; SKU &gt; Serial &gt; Variant &gt; Name). Review matches and unit costs before confirming.
          </p>
        </div>
        <button
          type="button"
          className="icon-button"
          aria-label="Close wholesaler import modal"
          disabled={confirming}
          onClick={onClose}
        >
          <X size={18} />
        </button>
      </div>

      {error && (
        <div
          role="alert"
          className="error-state flex items-center gap-2 text-left text-[12px]"
          style={{ padding: '10px 14px', border: '1px solid #f2c6c2' }}
        >
          <AlertTriangle size={16} className="shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {data?.duplicate_delivery_warning && (
        <div
          className="rounded-[9px] text-[12px] flex items-center gap-2"
          style={{ padding: '10px 14px', background: '#fff7e4', color: '#8a560b', border: '1px solid #f0dcaa' }}
        >
          <AlertTriangle size={16} className="shrink-0" />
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
            className="w-full border-2 border-dashed rounded-[10px] p-8 text-center cursor-pointer transition disabled:opacity-60 disabled:cursor-wait"
            style={{
              borderColor: dragging ? '#0f766e' : '#cfe0d8',
              background: dragging ? '#eef7f2' : '#f8fbf9'
            }}
          >
            <div className="kpi-icon mx-auto mb-3" style={{ width: 44, height: 44 }}>
              <UploadCloud size={22} />
            </div>
            <p className="font-semibold text-[#17382e] text-[15px] m-0">Click or drag a supplier delivery file here</p>
            <p className="text-[12px] text-[#52645c] mt-1 mb-0">
              Supports CSV, XLSX, XLS, PDF, PNG, JPG, and JSON (max 15 MB)
            </p>
            {uploading && (
              <div className="mt-4 flex items-center justify-center gap-2 text-[13px] text-[#0f766e]">
                <RefreshCw size={15} className="animate-spin" />
                <span>Extracting line items, preserving barcodes &amp; serials, and matching catalog…</span>
              </div>
            )}
          </button>
        </div>
      )}

      {data && (
        <div className="space-y-4">
          <div className="insight-strip m-0 flex-wrap items-center justify-between gap-3">
            <div>
              <span>Supplier: <strong>{data.supplier_name}</strong></span>
              <span className="mx-2 text-[#a2b8ac]">|</span>
              <span>Invoice: <strong className="font-mono">{data.invoice_number}</strong></span>
            </div>

            {data.summary && (
              <div className="flex flex-wrap items-center gap-2">
                <span className="badge">Total: {data.summary.total_rows}</span>
                <span className="badge active">Matched: {data.summary.matched}</span>
                {data.summary.needs_review > 0 && (
                  <span className="badge medium">Needs Review: {data.summary.needs_review}</span>
                )}
                {data.summary.invalid > 0 && (
                  <span className="badge low">Invalid: {data.summary.invalid}</span>
                )}
              </div>
            )}

            <button
              type="button"
              onClick={onResetFile}
              className="text-action"
            >
              Upload Different File
            </button>
          </div>

          <div className="table-wrap border border-[#e3e9e5] rounded-[10px] max-h-80">
            <table>
              <thead className="sticky top-0 z-10">
                <tr>
                  <th>Imported Item</th>
                  <th>Matched Catalog Product</th>
                  <th>Quantity</th>
                  <th>Unit Cost (₹)</th>
                  <th>Barcode</th>
                  <th>Serial / Batch</th>
                  {supportsExpiry && <th>Expiry</th>}
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((item, idx) => {
                  const isReview = item.status === 'needs_review'
                  const isMatched = item.status === 'matched'
                  const isNotFound = item.status === 'not_found'
                  const draftValue = priceDrafts[idx] ?? (item.purchase_price ? String(item.purchase_price) : '')
                  const parsedPrice = draftValue.trim() === '' ? null : Number(draftValue)
                  const missingOrZeroCost = isMatched && (parsedPrice === null || !Number.isFinite(parsedPrice) || parsedPrice <= 0)

                  return (
                    <tr key={item.id ?? idx}>
                      <td style={{ maxWidth: 220, whiteSpace: 'normal' }}>
                        <strong>{item.raw_product_name}</strong>
                        {item.size && (
                          <small>Variant: {item.color} {item.size}</small>
                        )}
                        {item.error_message && (
                          <small style={{ color: '#b84737' }}>{item.error_message}</small>
                        )}
                      </td>
                      <td>
                        {isReview && item.candidates && item.candidates.length > 0 ? (
                          <div className="space-y-1">
                            <small className="font-semibold" style={{ color: '#8a560b' }}>
                              Multiple Matches - Select One:
                            </small>
                            <select
                              aria-label={`Select catalog match for ${item.raw_product_name}`}
                              onChange={(e) => {
                                const cand = item.candidates?.find((c) => c.product_id === Number(e.target.value))
                                if (cand) onSelectCandidate(idx, cand)
                              }}
                              className="bg-white border border-[#f0dcaa] rounded-[6px] px-2 py-1 text-[12px] text-[#18352d] max-w-xs"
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
                            <strong className="text-[#147252]">{item.matched_product_name}</strong>
                            {onClearCandidate && item.candidates && item.candidates.length > 0 && (
                              <button
                                type="button"
                                onClick={() => onClearCandidate(idx)}
                                className="text-action"
                              >
                                Change match
                              </button>
                            )}
                          </div>
                        ) : isNotFound ? (
                          <span className="text-[#62736b] italic">Not Found in Catalog</span>
                        ) : (
                          <span className="text-[#62736b]">—</span>
                        )}
                      </td>
                      <td className="font-mono font-semibold text-[#17382e]">
                        {item.quantity} {item.unit || ''}
                      </td>
                      <td>
                        <input
                          type="number"
                          aria-label={`Unit cost for ${item.matched_product_name || item.raw_product_name}`}
                          min="0"
                          step="0.01"
                          value={draftValue}
                          placeholder="0.00"
                          onChange={(e) => {
                            const raw = e.target.value
                            setPriceDrafts((prev) => ({ ...prev, [idx]: raw }))
                            if (onUpdatePrice) {
                              if (raw.trim() === '') {
                                onUpdatePrice(idx, undefined)
                              } else {
                                const num = Number(raw)
                                onUpdatePrice(idx, Number.isFinite(num) ? num : undefined)
                              }
                            }
                          }}
                          className="w-24 min-h-[30px] px-2 rounded-[6px] font-mono text-[12px] text-[#18352d]"
                          style={{
                            border: `1px solid ${missingOrZeroCost ? '#d99b38' : '#d9e3de'}`,
                            background: missingOrZeroCost ? '#fffaf0' : '#fff'
                          }}
                        />
                        {missingOrZeroCost && (
                          <small style={{ color: '#8a560b' }}>Enter if unpriced</small>
                        )}
                      </td>
                      <td className="font-mono text-[#0f766e]">
                        {item.barcode ? (
                          <span className="inline-flex items-center gap-1"><Barcode size={13} /> {item.barcode}</span>
                        ) : (
                          '—'
                        )}
                      </td>
                      <td className="font-mono text-[#52645c]">
                        {item.serial_number ? `SN: ${item.serial_number}` : item.batch_number ? `Lot: ${item.batch_number}` : '—'}
                      </td>
                      {supportsExpiry && (
                        <td className="font-mono text-[#52645c]">
                          {safeDateLabel(item.expiry_date)}
                        </td>
                      )}
                      <td>
                        <span className="badge" style={wholesalerStatusStyle(item.status)}>
                          {item.status?.replaceAll('_', ' ') || 'Unknown'}
                        </span>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>

          <div className="pt-3 border-t border-[#e5ece8] flex flex-col sm:flex-row items-center justify-between gap-3">
            <div className="text-[12px] text-[#52645c]">
              Ready to Add into Stock:{' '}
              <strong className="text-[#147252] font-mono text-[13px]">{readyCount} {readyCount === 1 ? 'item' : 'items'}</strong>
              {skippedCount > 0 && (
                <span className="ml-2 text-[#8a560b]">
                  ({skippedCount} unmatched or invalid {skippedCount === 1 ? 'row' : 'rows'} will be skipped)
                </span>
              )}
            </div>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={confirming}
                onClick={onClose}
                className="secondary-button"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={onConfirm}
                disabled={confirming || readyCount === 0}
                className="primary-button"
              >
                {confirming ? <RefreshCw size={15} className="animate-spin" /> : <CheckCircle2 size={15} />}
                <span>Confirm &amp; Add Directly to Stock</span>
              </button>
            </div>
          </div>
        </div>
      )}
    </Modal>
  )
}
