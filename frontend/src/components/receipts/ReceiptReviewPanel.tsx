import { parseApiDate } from '../../lib/format'
import { AlertCircle, CheckCircle2, Plus, Trash2 } from 'lucide-react'
import { formatINR, safeDateLabel } from '../../lib/format'
import type { ReceiptItem } from '../../types'
import type { EditableReceiptItem, ReceiptImportDetail } from './types'

interface ReceiptReviewPanelProps {
  activeImport: ReceiptImportDetail
  isEditable: boolean
  confirming: boolean
  supplierName: string
  supplierGstin: string
  invoiceNumber: string
  invoiceDate: string
  items: EditableReceiptItem[]
  onSupplierNameChange: (value: string) => void
  onSupplierGstinChange: (value: string) => void
  onInvoiceNumberChange: (value: string) => void
  onInvoiceDateChange: (value: string) => void
  onUpdateItem: <K extends keyof ReceiptItem>(
    localKey: string,
    field: K,
    value: ReceiptItem[K]
  ) => void
  onRemoveItem: (localKey: string) => void
  onAddItem: () => void
  onConfirmImport: () => void | Promise<void>
  onBackToHistory: () => void
}

const INPUT_CLASS =
  'w-full rounded-lg border border-[#d9e3de] bg-white px-3 py-2 text-sm text-[#18352d] outline-none focus:border-[#0f766e] focus:ring-2 focus:ring-[#0f766e]/15'

const CELL_INPUT_CLASS =
  'rounded border border-[#d9e3de] bg-white px-2 py-1 text-xs text-[#18352d] outline-none focus:border-[#0f766e] focus:ring-2 focus:ring-[#0f766e]/15'

export default function ReceiptReviewPanel({
  activeImport,
  isEditable,
  confirming,
  supplierName,
  supplierGstin,
  invoiceNumber,
  invoiceDate,
  items,
  onSupplierNameChange,
  onSupplierGstinChange,
  onInvoiceNumberChange,
  onInvoiceDateChange,
  onUpdateItem,
  onRemoveItem,
  onAddItem,
  onConfirmImport,
  onBackToHistory
}: ReceiptReviewPanelProps) {
  const computedSubtotal = items.reduce((sum, i) => {
    const qty = Number.isFinite(i.quantity) ? i.quantity : 0
    const price = Number.isFinite(i.purchase_price) ? i.purchase_price : 0
    return sum + qty * price
  }, 0)

  const computedGst = items.reduce((sum, i) => {
    const qty = Number.isFinite(i.quantity) ? i.quantity : 0
    const price = Number.isFinite(i.purchase_price) ? i.purchase_price : 0
    const gst = i.gst_percentage != null && Number.isFinite(i.gst_percentage) ? i.gst_percentage : 0
    return sum + qty * price * (gst / 100)
  }, 0)

  const computedGrandTotal = computedSubtotal + computedGst

  const confirmedAtLabel = (() => {
    if (!activeImport.confirmed_at) return ''
    const parsed = parseApiDate(activeImport.confirmed_at)
    return Number.isNaN(parsed.getTime()) ? '' : parsed.toLocaleString('en-IN')
  })()

  return (
    <div className="space-y-6 animate-fadeIn" role="tabpanel" aria-label="Receipt review">
      {isEditable ? (
        <div className="flex flex-col justify-between gap-3 rounded-xl border border-[#f0d8a8] bg-[#fff7e4] p-4 sm:flex-row sm:items-center">
          <div className="flex items-center gap-2.5">
            <AlertCircle size={20} className="shrink-0 text-[#8a560b]" />
            <div>
              <h3 className="text-sm font-bold text-[#17382e]">
                Verification Required Before Database Insertion
              </h3>
              <p className="text-xs text-[#6f4e1a]">
                Review extracted vendor info, product matches, quantities, and cost prices. Unverified AI data will not enter inventory until you confirm.
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={() => void onConfirmImport()}
            disabled={confirming || items.length === 0}
            className="flex items-center gap-2 whitespace-nowrap rounded-xl bg-[#0b392f] px-6 py-2.5 text-sm font-bold text-white shadow-sm transition hover:bg-[#145143] disabled:opacity-50"
          >
            <CheckCircle2 size={18} />
            <span>
              {confirming ? 'Executing Atomic Transaction…' : 'Confirm & Import into Inventory'}
            </span>
          </button>
        </div>
      ) : (
        <div
          role="status"
          className="flex flex-col justify-between gap-3 rounded-xl border border-[#cce8d8] bg-[#eaf7f0] p-4 sm:flex-row sm:items-center"
        >
          <div className="flex items-center gap-2.5">
            <CheckCircle2 size={20} className="shrink-0 text-[#147252]" />
            <div>
              <h3 className="text-sm font-bold text-[#17382e]">
                Receipt {activeImport.processing_status.replaceAll('_', ' ').toUpperCase()} — Read-Only View
              </h3>
              <p className="text-xs text-[#355149]">
                {activeImport.confirmed_by
                  ? `Confirmed by ${activeImport.confirmed_by}${confirmedAtLabel ? ` on ${confirmedAtLabel}` : ''}. `
                  : ''}
                This receipt is finalized and cannot be edited or imported again.
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={onBackToHistory}
            className="whitespace-nowrap rounded-lg border border-[#d9e3de] bg-white px-4 py-2 text-xs font-semibold text-[#30443d] transition hover:bg-[#f4f8f6]"
          >
            Back to History
          </button>
        </div>
      )}

      {isEditable && items.length === 0 && (
        <div
          role="status"
          className="rounded-xl border border-[#f0d8a8] bg-[#fff7e4] p-4 text-sm text-[#6f4e1a]"
        >
          No line items were extracted from this file. Add the verified invoice items manually before confirming the receipt.
        </div>
      )}

      <div className="space-y-4 rounded-xl border border-[#e5ece8] bg-white p-5 shadow-sm">
        <div className="text-xs font-semibold uppercase tracking-wider text-[#52645c]">
          Invoice &amp; Supplier Metadata
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 md:grid-cols-4">
          <div>
            <label htmlFor="receipt-supplier-name" className="mb-1 block text-xs font-medium text-[#52645c]">
              Supplier Name
            </label>
            {isEditable ? (
              <input
                id="receipt-supplier-name"
                type="text"
                maxLength={150}
                value={supplierName}
                onChange={(e) => onSupplierNameChange(e.target.value)}
                className={INPUT_CLASS}
                placeholder="Supplier Name"
              />
            ) : (
              <div className="text-sm font-medium text-[#17382e]">{supplierName || '—'}</div>
            )}
          </div>

          <div>
            <label htmlFor="receipt-supplier-gstin" className="mb-1 block text-xs font-medium text-[#52645c]">
              Supplier GSTIN
            </label>
            {isEditable ? (
              <input
                id="receipt-supplier-gstin"
                type="text"
                value={supplierGstin}
                onChange={(e) => onSupplierGstinChange(e.target.value)}
                className={`${INPUT_CLASS} font-mono`}
                placeholder="27AABCU9603R1ZM"
              />
            ) : (
              <div className="font-mono text-sm text-[#17382e]">{supplierGstin || '—'}</div>
            )}
          </div>

          <div>
            <label htmlFor="receipt-invoice-number" className="mb-1 block text-xs font-medium text-[#52645c]">
              Invoice Number
            </label>
            {isEditable ? (
              <input
                id="receipt-invoice-number"
                type="text"
                maxLength={100}
                value={invoiceNumber}
                onChange={(e) => onInvoiceNumberChange(e.target.value)}
                className={`${INPUT_CLASS} font-mono`}
                placeholder="INV-10291"
              />
            ) : (
              <div className="font-mono text-sm text-[#17382e]">
                {invoiceNumber || `REC-${activeImport.id}`}
              </div>
            )}
          </div>

          <div>
            <label htmlFor="receipt-invoice-date" className="mb-1 block text-xs font-medium text-[#52645c]">
              Invoice Date
            </label>
            {isEditable ? (
              <input
                id="receipt-invoice-date"
                type="date"
                value={invoiceDate}
                onChange={(e) => onInvoiceDateChange(e.target.value)}
                className={INPUT_CLASS}
              />
            ) : (
              <div className="font-mono text-sm text-[#17382e]">{safeDateLabel(invoiceDate)}</div>
            )}
          </div>
        </div>
      </div>

      <div className="overflow-hidden rounded-xl border border-[#e5ece8] bg-white shadow-sm">
        <div className="flex items-center justify-between border-b border-[#e5ece8] bg-[#f8fbf9] p-4">
          <div>
            <h3 className="text-sm font-semibold text-[#17382e]">
              {isEditable ? 'Extracted Line Items' : 'Imported Line Items'} ({items.length})
            </h3>
            <p className="text-xs text-[#52645c]">
              {isEditable
                ? 'Click any value to modify before finalizing.'
                : 'Read-only record of verified line items.'}
            </p>
          </div>
          {isEditable && (
            <button
              type="button"
              onClick={onAddItem}
              className="inline-flex items-center gap-1.5 rounded-lg border border-[#d9e3de] bg-white px-3 py-1.5 text-xs font-medium text-[#30443d] transition hover:bg-[#eaf7f0] hover:text-[#147252]"
            >
              <Plus size={14} />
              <span>Add Product</span>
            </button>
          )}
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm text-[#32443d]">
            <thead className="border-b border-[#e5ece8] bg-[#f9faf9] text-xs uppercase text-[#52645c]">
              <tr>
                <th className="px-3 py-3">Product Name</th>
                <th className="px-3 py-3">Catalog Match</th>
                <th className="px-3 py-3">Qty</th>
                <th className="px-3 py-3">Unit Cost (₹)</th>
                <th className="px-3 py-3">Selling Price (₹)</th>
                <th className="px-3 py-3">MRP (₹)</th>
                <th className="px-3 py-3">GST %</th>
                <th className="px-3 py-3">Batch &amp; Expiry</th>
                <th className="px-3 py-3">Total (₹)</th>
                {isEditable && <th className="px-3 py-3 text-right">Remove</th>}
              </tr>
            </thead>
            <tbody className="divide-y divide-[#edf0ee]">
              {items.map((item) => {
                const qty = Number.isFinite(item.quantity) ? item.quantity : 0
                const cost = Number.isFinite(item.purchase_price) ? item.purchase_price : 0
                const lineTot = qty * cost
                return (
                  <tr key={item._localKey} className="transition hover:bg-[#f4f8f6]">
                    <td className="min-w-[180px] px-3 py-2.5">
                      {isEditable ? (
                        <input
                          type="text"
                          aria-label="Product name"
                          maxLength={255}
                          value={item.raw_product_name}
                          onChange={(e) =>
                            onUpdateItem(item._localKey, 'raw_product_name', e.target.value)
                          }
                          className={`w-full ${CELL_INPUT_CLASS}`}
                        />
                      ) : (
                        <span className="text-xs font-medium text-[#17382e]">
                          {item.raw_product_name}
                        </span>
                      )}
                    </td>

                    <td className="min-w-[160px] px-3 py-2.5">
                      <div className="flex flex-col gap-1">
                        <span
                          className={`inline-flex w-fit items-center gap-1 rounded border px-2 py-0.5 text-[11px] font-semibold ${
                            item.confidence_level === 'HIGH'
                              ? 'border-[#c2ebd7] bg-[#e7f7ef] text-[#147252]'
                              : item.confidence_level === 'MEDIUM'
                              ? 'border-[#f0d8a8] bg-[#fff7e4] text-[#8a560b]'
                              : 'border-[#fedbd6] bg-[#fff0ee] text-[#b84737]'
                          }`}
                        >
                          {item.confidence_level === 'HIGH' ? '✓' : '⚠'} {item.confidence_score}% Match
                        </span>
                        <span className="max-w-[150px] truncate text-[11px] text-[#52645c]">
                          {item.matched_product_name ||
                            (item.match_source === 'master' ? 'Master Product' : 'New Local Product')}
                        </span>
                      </div>
                    </td>

                    <td className="w-20 px-3 py-2.5">
                      {isEditable ? (
                        <input
                          type="number"
                          aria-label="Quantity"
                          min="0.001"
                          step="any"
                          value={Number.isFinite(item.quantity) ? item.quantity : ''}
                          onChange={(e) =>
                            onUpdateItem(
                              item._localKey,
                              'quantity',
                              e.target.value === '' ? Number.NaN : Number(e.target.value)
                            )
                          }
                          className={`w-16 font-mono font-bold ${CELL_INPUT_CLASS}`}
                        />
                      ) : (
                        <span className="font-mono text-xs font-bold text-[#17382e]">
                          {item.quantity} {item.unit || ''}
                        </span>
                      )}
                    </td>

                    <td className="w-24 px-3 py-2.5">
                      {isEditable ? (
                        <input
                          type="number"
                          aria-label="Unit cost"
                          min="0.01"
                          step="0.01"
                          value={Number.isFinite(item.purchase_price) ? item.purchase_price : ''}
                          onChange={(e) =>
                            onUpdateItem(
                              item._localKey,
                              'purchase_price',
                              e.target.value === '' ? Number.NaN : Number(e.target.value)
                            )
                          }
                          className={`w-20 font-mono ${CELL_INPUT_CLASS}`}
                        />
                      ) : (
                        <span className="font-mono text-xs text-[#17382e]">{formatINR(cost)}</span>
                      )}
                    </td>

                    <td className="w-24 px-3 py-2.5">
                      {item.match_source === 'local' ? (
                        <span className="text-xs text-[#64748b]">
                          {item.selling_price != null
                            ? formatINR(item.selling_price)
                            : 'Catalog price'}
                        </span>
                      ) : isEditable ? (
                        <input
                          type="number"
                          aria-label="Selling price"
                          min="0.01"
                          step="0.01"
                          value={
                            item.selling_price != null && Number.isFinite(item.selling_price)
                              ? item.selling_price
                              : ''
                          }
                          onChange={(e) =>
                            onUpdateItem(
                              item._localKey,
                              'selling_price',
                              e.target.value === '' ? null : Number(e.target.value)
                            )
                          }
                          className={`w-20 font-mono ${CELL_INPUT_CLASS}`}
                          placeholder="Required"
                        />
                      ) : (
                        <span className="font-mono text-xs text-[#17382e]">
                          {item.selling_price != null ? formatINR(item.selling_price) : '—'}
                        </span>
                      )}
                    </td>

                    <td className="w-24 px-3 py-2.5">
                      {isEditable ? (
                        <input
                          type="number"
                          aria-label="MRP"
                          min="0"
                          step="0.01"
                          value={item.mrp != null && Number.isFinite(item.mrp) ? item.mrp : ''}
                          onChange={(e) =>
                            onUpdateItem(
                              item._localKey,
                              'mrp',
                              e.target.value === '' ? null : Number(e.target.value)
                            )
                          }
                          className={`w-20 font-mono ${CELL_INPUT_CLASS}`}
                          placeholder="MRP"
                        />
                      ) : (
                        <span className="font-mono text-xs text-[#17382e]">
                          {item.mrp != null ? formatINR(item.mrp) : '—'}
                        </span>
                      )}
                    </td>

                    <td className="w-20 px-3 py-2.5">
                      {isEditable ? (
                        <input
                          type="number"
                          aria-label="GST percentage"
                          min="0"
                          max="100"
                          step="0.01"
                          value={
                            item.gst_percentage != null && Number.isFinite(item.gst_percentage)
                              ? item.gst_percentage
                              : ''
                          }
                          onChange={(e) =>
                            onUpdateItem(
                              item._localKey,
                              'gst_percentage',
                              e.target.value === '' ? null : Number(e.target.value)
                            )
                          }
                          className={`w-16 font-mono ${CELL_INPUT_CLASS}`}
                        />
                      ) : (
                        <span className="font-mono text-xs text-[#17382e]">
                          {item.gst_percentage != null ? `${item.gst_percentage}%` : '—'}
                        </span>
                      )}
                    </td>

                    <td className="min-w-[150px] px-3 py-2.5">
                      {isEditable ? (
                        <div className="space-y-1">
                          <input
                            type="text"
                            aria-label="Batch number"
                            value={item.batch_number || ''}
                            onChange={(e) =>
                              onUpdateItem(item._localKey, 'batch_number', e.target.value)
                            }
                            placeholder="Batch #"
                            className={`w-full py-0.5 font-mono text-[11px] ${CELL_INPUT_CLASS}`}
                          />
                          <input
                            type="date"
                            aria-label="Expiry date"
                            value={item.expiry_date || ''}
                            onChange={(e) =>
                              onUpdateItem(item._localKey, 'expiry_date', e.target.value)
                            }
                            className={`w-full py-0.5 text-[11px] ${CELL_INPUT_CLASS}`}
                          />
                        </div>
                      ) : (
                        <div className="font-mono text-[11px] text-[#52645c]">
                          <div>{item.batch_number || '—'}</div>
                          <div>{item.expiry_date || '—'}</div>
                        </div>
                      )}
                    </td>

                    <td className="whitespace-nowrap px-3 py-2.5 font-mono font-semibold text-[#17382e]">
                      {formatINR(lineTot)}
                    </td>

                    {isEditable && (
                      <td className="px-3 py-2.5 text-right">
                        <button
                          type="button"
                          aria-label={`Remove ${item.raw_product_name || 'line item'}`}
                          onClick={() => onRemoveItem(item._localKey)}
                          className="rounded p-1 text-[#64748b] transition hover:bg-[#fff0ee] hover:text-[#b84737]"
                          title="Remove line item"
                        >
                          <Trash2 size={15} />
                        </button>
                      </td>
                    )}
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>

        <div className="flex flex-col justify-between gap-4 border-t border-[#e5ece8] bg-[#f8fbf9] p-4 sm:flex-row sm:items-center">
          <div className="text-xs text-[#52645c]">
            <span>
              Items count: <b className="text-[#17382e]">{items.length}</b>
            </span>
            <span className="mx-2" aria-hidden="true">
              •
            </span>
            <span>
              AI Confidence: <b className="text-[#147252]">{activeImport.ai_confidence}%</b>
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-6 text-sm">
            <div>
              <span className="text-[#52645c]">Subtotal: </span>
              <span className="font-mono font-medium text-[#17382e]">
                {formatINR(computedSubtotal)}
              </span>
            </div>
            <div>
              <span className="text-[#52645c]">GST: </span>
              <span className="font-mono font-medium text-[#17382e]">
                {formatINR(computedGst)}
              </span>
            </div>
            <div className="text-base">
              <span className="text-[#52645c]">Grand Total: </span>
              <span className="font-mono font-bold text-[#147252]">
                {formatINR(computedGrandTotal)}
              </span>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
