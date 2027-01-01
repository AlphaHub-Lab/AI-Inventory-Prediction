import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  Clock,
  CreditCard,
  Plus,
  ShoppingCart,
  Trash2,
  Upload
} from 'lucide-react'
import { formatINR, parseApiDate, safeDateLabel } from '../../lib/format'
import type { ReceiptItem } from '../../types'
import type { EditableReceiptItem, ReceiptImportDetail, ReceiptPaymentStatus } from './types'

interface ReceiptReviewPanelProps {
  activeImport: ReceiptImportDetail
  isEditable: boolean
  confirming: boolean
  markingPaid?: boolean
  paymentStatus: ReceiptPaymentStatus
  supplierName: string
  supplierGstin: string
  invoiceNumber: string
  invoiceDate: string
  items: EditableReceiptItem[]
  onPaymentStatusChange: (value: ReceiptPaymentStatus) => void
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
  onMarkPaid?: () => void | Promise<void>
  onGoToCheckout?: () => void
  onUploadAnother?: () => void
  onBackToHistory: () => void
}

const CELL_INPUT_STYLE = {
  border: '1px solid #d9e3de',
  borderRadius: 6,
  padding: '5px 8px',
  fontSize: 12,
  background: '#ffffff',
  color: '#18352d'
}

export default function ReceiptReviewPanel({
  activeImport,
  isEditable,
  confirming,
  markingPaid = false,
  paymentStatus,
  supplierName,
  supplierGstin,
  invoiceNumber,
  invoiceDate,
  items,
  onPaymentStatusChange,
  onSupplierNameChange,
  onSupplierGstinChange,
  onInvoiceNumberChange,
  onInvoiceDateChange,
  onUpdateItem,
  onRemoveItem,
  onAddItem,
  onConfirmImport,
  onMarkPaid,
  onGoToCheckout,
  onUploadAnother,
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

  const isConfirmed =
    activeImport.processing_status === 'imported' || activeImport.processing_status === 'confirmed'
  const resolvedPaymentStatus = (
    activeImport.payment_status || (isConfirmed ? 'PAID' : 'PENDING')
  ).toUpperCase()
  const isPaid = isConfirmed && resolvedPaymentStatus === 'PAID'

  const batchSummaryLabel = (() => {
    if (activeImport.batch_summary) return activeImport.batch_summary
    const unique = Array.from(
      new Set(items.map((i) => (i.batch_number || '').trim()).filter(Boolean))
    )
    return unique.length > 0 ? unique.join(', ') : '—'
  })()

  const earliestExpiryLabel = (() => {
    if (activeImport.earliest_expiry) return safeDateLabel(activeImport.earliest_expiry)
    const dates = items
      .map((i) => (i.expiry_date || '').trim())
      .filter(Boolean)
      .sort()
    return dates.length > 0 ? safeDateLabel(dates[0]) : '—'
  })()

  const trackingSteps = [
    { label: '1. Uploaded', state: 'done' as const },
    { label: '2. Review', state: isConfirmed ? ('done' as const) : ('active' as const) },
    { label: '3. Stock Added', state: isConfirmed ? ('done' as const) : ('pending' as const) },
    {
      label: isConfirmed && !isPaid ? '4. Payment Pending' : '4. Payment Done',
      state: isPaid
        ? ('done' as const)
        : isConfirmed
        ? ('pending-warn' as const)
        : ('pending' as const)
    }
  ]

  function handleCandidateChange(item: EditableReceiptItem, value: string) {
    if (!value) {
      onUpdateItem(item._localKey, 'matched_product_id', null)
      onUpdateItem(item._localKey, 'matched_product_name', null)
      onUpdateItem(item._localKey, 'match_source', 'new_unmatched')
      onUpdateItem(item._localKey, 'review_status', 'not_found')
      onUpdateItem(item._localKey, 'confidence_level', 'LOW')
      return
    }
    const chosenId = Number(value)
    const candidate = item.candidates?.find((c) => c.product_id === chosenId)
    if (!candidate) return
    onUpdateItem(item._localKey, 'matched_product_id', candidate.product_id)
    onUpdateItem(item._localKey, 'matched_product_name', candidate.product_name)
    onUpdateItem(item._localKey, 'match_source', 'local')
    onUpdateItem(item._localKey, 'confidence_score', candidate.score)
    onUpdateItem(
      item._localKey,
      'confidence_level',
      candidate.score >= 92 ? 'HIGH' : candidate.score >= 75 ? 'MEDIUM' : 'LOW'
    )
    onUpdateItem(item._localKey, 'review_status', 'matched')
  }

  return (
    <div style={{ display: 'grid', gap: 16 }} role="tabpanel" aria-label="Receipt review">
      {/* 4-Step Tracking Bar */}
      <div className="panel" style={{ padding: '14px 18px' }}>
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))',
            gap: 10
          }}
        >
          {trackingSteps.map((step) => {
            const styleByState =
              step.state === 'done'
                ? { bg: '#eaf7f0', border: '#c2ebd7', color: '#147252', icon: <CheckCircle2 size={16} /> }
                : step.state === 'active' || step.state === 'pending-warn'
                ? { bg: '#fff7e4', border: '#f0d8a8', color: '#8a560b', icon: <Clock size={16} /> }
                : { bg: '#f8fbf9', border: '#e5ece8', color: '#52645c', icon: <Clock size={16} /> }
            return (
              <div
                key={step.label}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 8,
                  padding: '9px 12px',
                  borderRadius: 8,
                  border: `1px solid ${styleByState.border}`,
                  background: styleByState.bg,
                  color: styleByState.color,
                  fontSize: 12,
                  fontWeight: 700
                }}
              >
                {styleByState.icon}
                <span>{step.label}</span>
              </div>
            )
          })}
        </div>
      </div>

      {/* Duplicate Warning Banner */}
      {activeImport.duplicate_warning && (
        <div
          role="alert"
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 10,
            padding: '12px 16px',
            borderRadius: 9,
            border: '1px solid #f0d8a8',
            background: '#fff7e4',
            color: '#8a560b',
            fontSize: 13
          }}
        >
          <AlertTriangle size={18} style={{ flexShrink: 0 }} />
          <span>
            <strong>Duplicate Warning:</strong> A receipt file with the same content hash was already
            uploaded earlier. Double-check the invoice number before confirming.
          </span>
        </div>
      )}

      {/* Action / Status Banner */}
      {isEditable ? (
        <div
          className="panel"
          style={{
            border: '1px solid #f0d8a8',
            background: '#fff7e4',
            padding: '15px 18px',
            display: 'flex',
            flexWrap: 'wrap',
            justifyContent: 'space-between',
            alignItems: 'center',
            gap: 14
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, maxWidth: 560 }}>
            <AlertCircle size={20} style={{ color: '#8a560b', flexShrink: 0 }} />
            <div>
              <strong style={{ display: 'block', fontSize: 14, color: '#17382e' }}>
                Verification Required Before Database Insertion
              </strong>
              <span style={{ fontSize: 12, color: '#6f4e1a' }}>
                Review supplier details, product matches, quantities, cost prices, and payment status before
                confirming.
              </span>
            </div>
          </div>

          <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 10 }}>
            <label
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 7,
                fontSize: 12,
                fontWeight: 600,
                color: '#17382e'
              }}
            >
              <span>Payment Status</span>
              <select
                aria-label="Payment status"
                value={paymentStatus}
                onChange={(e) => onPaymentStatusChange(e.target.value as ReceiptPaymentStatus)}
                style={{ ...CELL_INPUT_STYLE, minHeight: 36 }}
              >
                <option value="PAID">Paid</option>
                <option value="PENDING">Pending / Pay Later</option>
              </select>
            </label>

            <button
              type="button"
              className="primary-button"
              onClick={() => void onConfirmImport()}
              disabled={confirming || items.length === 0}
            >
              <CheckCircle2 size={16} />
              <span>
                {confirming ? 'Executing Atomic Transaction…' : 'Confirm & Import into Inventory'}
              </span>
            </button>
          </div>
        </div>
      ) : (
        <div className="panel" style={{ display: 'grid', gap: 14 }}>
          <div
            className="insight-strip"
            style={{ margin: 0, justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap' }}
            role="status"
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
              <CheckCircle2 size={20} style={{ color: '#147252', flexShrink: 0 }} />
              <div>
                <strong style={{ display: 'block', color: '#17382e', fontSize: 14 }}>
                  Receipt {activeImport.processing_status.replaceAll('_', ' ').toUpperCase()} — Tracking Summary
                </strong>
                <span style={{ fontSize: 12, color: '#355149' }}>
                  {activeImport.confirmed_by
                    ? `Confirmed by ${activeImport.confirmed_by}${confirmedAtLabel ? ` on ${confirmedAtLabel}` : ''}. `
                    : ''}
                  {isPaid
                    ? 'Stock has been updated and supplier payment is marked complete.'
                    : 'Stock has been added. Mark payment done once supplier payment is settled.'}
                </span>
              </div>
            </div>
            <span className={isPaid ? 'badge active' : 'badge medium'}>
              {resolvedPaymentStatus}
            </span>
          </div>

          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))',
              gap: 10
            }}
          >
            <div className="detail-card" style={{ padding: '10px 12px' }}>
              <small className="subtle-text" style={{ display: 'block', fontSize: 11 }}>Purchase ID</small>
              <strong style={{ fontSize: 13, color: '#17382e', fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace' }}>
                {activeImport.purchase_id != null ? `#${activeImport.purchase_id}` : '—'}
              </strong>
            </div>
            <div className="detail-card" style={{ padding: '10px 12px' }}>
              <small className="subtle-text" style={{ display: 'block', fontSize: 11 }}>Invoice #</small>
              <strong style={{ fontSize: 13, color: '#17382e', fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace' }}>
                {invoiceNumber || `REC-${activeImport.id}`}
              </strong>
            </div>
            <div className="detail-card" style={{ padding: '10px 12px' }}>
              <small className="subtle-text" style={{ display: 'block', fontSize: 11 }}>Invoice Date</small>
              <strong style={{ fontSize: 13, color: '#17382e' }}>{safeDateLabel(invoiceDate)}</strong>
            </div>
            <div className="detail-card" style={{ padding: '10px 12px' }}>
              <small className="subtle-text" style={{ display: 'block', fontSize: 11 }}>Supplier</small>
              <strong style={{ fontSize: 13, color: '#17382e' }}>{supplierName || '—'}</strong>
            </div>
            <div className="detail-card" style={{ padding: '10px 12px' }}>
              <small className="subtle-text" style={{ display: 'block', fontSize: 11 }}>Batch / Lot #</small>
              <strong style={{ fontSize: 12, color: '#17382e', fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace' }}>
                {batchSummaryLabel}
              </strong>
            </div>
            <div className="detail-card" style={{ padding: '10px 12px' }}>
              <small className="subtle-text" style={{ display: 'block', fontSize: 11 }}>Earliest Expiry</small>
              <strong style={{ fontSize: 13, color: '#17382e' }}>{earliestExpiryLabel}</strong>
            </div>
            <div className="detail-card" style={{ padding: '10px 12px' }}>
              <small className="subtle-text" style={{ display: 'block', fontSize: 11 }}>Items Imported</small>
              <strong style={{ fontSize: 13, color: '#17382e' }}>
                {activeImport.items_count ?? items.length}
              </strong>
            </div>
            <div className="detail-card" style={{ padding: '10px 12px' }}>
              <small className="subtle-text" style={{ display: 'block', fontSize: 11 }}>Payment Status</small>
              <div style={{ marginTop: 3 }}>
                <span className={isPaid ? 'badge active' : 'badge medium'}>{resolvedPaymentStatus}</span>
              </div>
            </div>
            <div className="detail-card" style={{ padding: '10px 12px' }}>
              <small className="subtle-text" style={{ display: 'block', fontSize: 11 }}>Confirmed By / At</small>
              <strong style={{ fontSize: 12, color: '#17382e', display: 'block' }}>
                {activeImport.confirmed_by || '—'}
              </strong>
              {confirmedAtLabel && <small className="subtle-text" style={{ fontSize: 10 }}>{confirmedAtLabel}</small>}
            </div>
          </div>

          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10, justifyContent: 'flex-end' }}>
            {!isPaid && isConfirmed && onMarkPaid && (
              <button
                type="button"
                className="secondary-button"
                disabled={markingPaid}
                onClick={() => void onMarkPaid()}
                style={{ borderColor: '#28a371', color: '#147252' }}
              >
                <CreditCard size={15} />
                {markingPaid ? 'Updating…' : 'Mark Payment Done'}
              </button>
            )}
            <button type="button" className="secondary-button" onClick={onBackToHistory}>
              Back to History
            </button>
            {onUploadAnother && (
              <button type="button" className="secondary-button" onClick={onUploadAnother}>
                <Upload size={15} />
                Upload Another Receipt
              </button>
            )}
            {onGoToCheckout && (
              <button type="button" className="primary-button" onClick={onGoToCheckout}>
                <ShoppingCart size={15} />
                Done — Go to Checkout (POS)
              </button>
            )}
          </div>
        </div>
      )}

      {isEditable && items.length === 0 && (
        <div
          role="status"
          style={{
            padding: '12px 16px',
            borderRadius: 9,
            border: '1px solid #f0d8a8',
            background: '#fff7e4',
            color: '#6f4e1a',
            fontSize: 13
          }}
        >
          No line items were extracted from this file. Add the verified invoice items manually before
          confirming the receipt.
        </div>
      )}

      {/* Metadata Panel */}
      <div className="panel">
        <p className="eyebrow" style={{ margin: '0 0 10px' }}>
          INVOICE &amp; SUPPLIER METADATA
        </p>

        <div
          className="form-grid"
          style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(190px, 1fr))', margin: 0 }}
        >
          <label>
            Supplier Name
            {isEditable ? (
              <input
                id="receipt-supplier-name"
                type="text"
                maxLength={150}
                value={supplierName}
                onChange={(e) => onSupplierNameChange(e.target.value)}
                placeholder="Supplier Name"
              />
            ) : (
              <span style={{ fontSize: 14, color: '#17382e', paddingTop: 4 }}>{supplierName || '—'}</span>
            )}
          </label>

          <label>
            Supplier GSTIN
            {isEditable ? (
              <input
                id="receipt-supplier-gstin"
                type="text"
                value={supplierGstin}
                onChange={(e) => onSupplierGstinChange(e.target.value)}
                style={{ fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace' }}
                placeholder="27AABCU9603R1ZM"
              />
            ) : (
              <span style={{ fontSize: 14, color: '#17382e', fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace', paddingTop: 4 }}>
                {supplierGstin || '—'}
              </span>
            )}
          </label>

          <label>
            Invoice Number
            {isEditable ? (
              <input
                id="receipt-invoice-number"
                type="text"
                maxLength={100}
                value={invoiceNumber}
                onChange={(e) => onInvoiceNumberChange(e.target.value)}
                style={{ fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace' }}
                placeholder="INV-10291"
              />
            ) : (
              <span style={{ fontSize: 14, color: '#17382e', fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace', paddingTop: 4 }}>
                {invoiceNumber || `REC-${activeImport.id}`}
              </span>
            )}
          </label>

          <label>
            Invoice Date
            {isEditable ? (
              <input
                id="receipt-invoice-date"
                type="date"
                value={invoiceDate}
                onChange={(e) => onInvoiceDateChange(e.target.value)}
              />
            ) : (
              <span style={{ fontSize: 14, color: '#17382e', paddingTop: 4 }}>
                {safeDateLabel(invoiceDate)}
              </span>
            )}
          </label>
        </div>
      </div>

      {/* Line Items Table Panel */}
      <div className="panel table-panel">
        <div className="table-toolbar" style={{ flexWrap: 'wrap', gap: 10 }}>
          <div>
            <strong style={{ fontSize: 14, color: '#17382e', display: 'block' }}>
              {isEditable ? 'Extracted Line Items' : 'Imported Line Items'} ({items.length})
            </strong>
            <span className="subtle-text" style={{ fontSize: 12 }}>
              {isEditable
                ? 'Edit extracted values or choose a suggested catalog match before confirming.'
                : 'Read-only record of verified line items.'}
            </span>
          </div>
          {isEditable && (
            <button
              type="button"
              className="secondary-button"
              style={{ minHeight: 33, fontSize: 12 }}
              onClick={onAddItem}
            >
              <Plus size={14} />
              Add Product
            </button>
          )}
        </div>

        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Product Name</th>
                <th>Catalog Match</th>
                <th>Qty / Unit</th>
                <th>Unit Cost (₹)</th>
                <th>Selling Price (₹)</th>
                <th>MRP (₹)</th>
                <th>GST %</th>
                <th>Batch &amp; Expiry</th>
                <th>Total (₹)</th>
                {isEditable && <th style={{ textAlign: 'right' }}>Remove</th>}
              </tr>
            </thead>
            <tbody>
              {items.map((item) => {
                const qty = Number.isFinite(item.quantity) ? item.quantity : 0
                const cost = Number.isFinite(item.purchase_price) ? item.purchase_price : 0
                const lineTot = qty * cost
                const confidenceClass =
                  item.confidence_level === 'HIGH'
                    ? 'active'
                    : item.confidence_level === 'MEDIUM'
                    ? 'medium'
                    : 'low'

                return (
                  <tr key={item._localKey}>
                    <td style={{ minWidth: 185 }}>
                      {isEditable ? (
                        <input
                          type="text"
                          aria-label="Product name"
                          maxLength={255}
                          value={item.raw_product_name}
                          onChange={(e) =>
                            onUpdateItem(item._localKey, 'raw_product_name', e.target.value)
                          }
                          style={{ ...CELL_INPUT_STYLE, width: '100%' }}
                        />
                      ) : (
                        <strong>{item.raw_product_name}</strong>
                      )}
                    </td>

                    <td style={{ minWidth: 195 }}>
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
                        <span className={`badge ${confidenceClass}`} style={{ width: 'fit-content' }}>
                          {item.confidence_level === 'HIGH' ? '✓' : '⚠'} {item.confidence_score}% Match
                        </span>

                        {isEditable && item.candidates && item.candidates.length > 0 ? (
                          <select
                            aria-label="Select catalog match"
                            value={item.matched_product_id != null ? String(item.matched_product_id) : ''}
                            onChange={(e) => handleCandidateChange(item, e.target.value)}
                            style={{ ...CELL_INPUT_STYLE, width: '100%', fontSize: 11 }}
                          >
                            <option value="">Create as new product</option>
                            {item.candidates.map((cand) => (
                              <option key={cand.product_id} value={String(cand.product_id)}>
                                {cand.product_name}
                                {cand.sku ? ` (${cand.sku})` : ''} · {cand.score}%
                              </option>
                            ))}
                          </select>
                        ) : (
                          <small className="subtle-text" style={{ marginTop: 0 }}>
                            {item.matched_product_name ||
                              (item.match_source === 'master' ? 'Master Product' : 'New Local Product')}
                          </small>
                        )}
                      </div>
                    </td>

                    <td style={{ minWidth: 120 }}>
                      {isEditable ? (
                        <div style={{ display: 'flex', alignItems: 'center', gap: 5 }}>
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
                            style={{
                              ...CELL_INPUT_STYLE,
                              width: 64,
                              fontWeight: 700,
                              fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace'
                            }}
                          />
                          <input
                            type="text"
                            aria-label="Unit"
                            maxLength={20}
                            value={item.unit || 'unit'}
                            onChange={(e) => onUpdateItem(item._localKey, 'unit', e.target.value)}
                            placeholder="unit"
                            style={{ ...CELL_INPUT_STYLE, width: 52, fontSize: 11 }}
                          />
                        </div>
                      ) : (
                        <strong style={{ fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace' }}>
                          {item.quantity} {item.unit || 'unit'}
                        </strong>
                      )}
                    </td>

                    <td>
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
                          style={{
                            ...CELL_INPUT_STYLE,
                            width: 82,
                            fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace'
                          }}
                        />
                      ) : (
                        <span>{formatINR(cost)}</span>
                      )}
                    </td>

                    <td>
                      {item.match_source === 'local' ? (
                        <span className="subtle-text" style={{ fontSize: 12 }}>
                          {item.selling_price != null ? formatINR(item.selling_price) : 'Catalog price'}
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
                          style={{
                            ...CELL_INPUT_STYLE,
                            width: 82,
                            fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace'
                          }}
                          placeholder="Required"
                        />
                      ) : (
                        <span>{item.selling_price != null ? formatINR(item.selling_price) : '—'}</span>
                      )}
                    </td>

                    <td>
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
                          style={{
                            ...CELL_INPUT_STYLE,
                            width: 78,
                            fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace'
                          }}
                          placeholder="MRP"
                        />
                      ) : (
                        <span>{item.mrp != null ? formatINR(item.mrp) : '—'}</span>
                      )}
                    </td>

                    <td>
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
                          style={{
                            ...CELL_INPUT_STYLE,
                            width: 62,
                            fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace'
                          }}
                        />
                      ) : (
                        <span>{item.gst_percentage != null ? `${item.gst_percentage}%` : '—'}</span>
                      )}
                    </td>

                    <td style={{ minWidth: 155 }}>
                      {isEditable ? (
                        <div style={{ display: 'grid', gap: 4 }}>
                          <input
                            type="text"
                            aria-label="Batch number"
                            value={item.batch_number || ''}
                            onChange={(e) =>
                              onUpdateItem(item._localKey, 'batch_number', e.target.value)
                            }
                            placeholder="Batch # (auto if blank)"
                            style={{
                              ...CELL_INPUT_STYLE,
                              width: '100%',
                              fontSize: 11,
                              fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace'
                            }}
                          />
                          <input
                            type="date"
                            aria-label="Expiry date"
                            value={item.expiry_date || ''}
                            onChange={(e) =>
                              onUpdateItem(item._localKey, 'expiry_date', e.target.value)
                            }
                            style={{ ...CELL_INPUT_STYLE, width: '100%', fontSize: 11 }}
                          />
                        </div>
                      ) : (
                        <div>
                          <strong style={{ fontSize: 12, fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace' }}>
                            {item.batch_number || 'Auto-assigned'}
                          </strong>
                          <small>{safeDateLabel(item.expiry_date)}</small>
                        </div>
                      )}
                    </td>

                    <td>
                      <strong style={{ color: '#17382e', fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace' }}>
                        {formatINR(lineTot)}
                      </strong>
                    </td>

                    {isEditable && (
                      <td style={{ textAlign: 'right' }}>
                        <button
                          type="button"
                          className="row-action delete-action"
                          aria-label={`Remove ${item.raw_product_name || 'line item'}`}
                          onClick={() => onRemoveItem(item._localKey)}
                          title="Remove line item"
                        >
                          <Trash2 size={14} />
                        </button>
                      </td>
                    )}
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>

        <div
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            justifyContent: 'space-between',
            alignItems: 'center',
            gap: 12,
            padding: '14px 17px',
            borderTop: '1px solid #e5ece8',
            background: '#f8fbf9',
            fontSize: 13
          }}
        >
          <span className="subtle-text">
            Items count: <strong style={{ color: '#17382e' }}>{items.length}</strong> · AI Confidence:{' '}
            <strong style={{ color: '#147252' }}>{activeImport.ai_confidence}%</strong>
          </span>

          <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 18 }}>
            <span>
              <span className="subtle-text">Subtotal: </span>
              <strong style={{ color: '#17382e' }}>{formatINR(computedSubtotal)}</strong>
            </span>
            <span>
              <span className="subtle-text">GST: </span>
              <strong style={{ color: '#17382e' }}>{formatINR(computedGst)}</strong>
            </span>
            <span style={{ fontSize: 15 }}>
              <span className="subtle-text">Grand Total: </span>
              <strong style={{ color: '#147252' }}>{formatINR(computedGrandTotal)}</strong>
            </span>
          </div>
        </div>
      </div>
    </div>
  )
}
