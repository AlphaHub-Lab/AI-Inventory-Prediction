import { FormEvent, useEffect, useState } from 'react'
import { PackagePlus, SlidersHorizontal, X } from 'lucide-react'
import Modal from '../Modal'
import { StatusBadge } from '../StatusBadge'
import { api } from '../../lib/api'
import { formatINR, formatWeightGrams, parseApiDate, safeDateLabel } from '../../lib/format'
import type { InventoryBatch, Product } from '../../types'

type ProductDetail = Product & {
  barcode?: string | null
  brand?: string | null
  gst_percentage?: number | null
  manufacturing_date?: string | null
  description?: string | null
}

interface ProductDetailModalProps {
  product: Product | null
  batches: InventoryBatch[]
  loadingBatches: boolean
  batchesError: string
  busy: boolean
  setBusy: (busy: boolean) => void
  onClose: () => void
  onProductUpdated: (product: Product) => void
  onAdjusted: (message: string) => void | Promise<void>
  onError: (message: string) => void
  onReceiveBatch?: (product: Product) => void
}

function getExpiryBadgeClass(expiry?: string | null): 'expired' | 'medium' | null {
  if (!expiry) return null
  const date = parseApiDate(expiry)
  if (Number.isNaN(date.getTime())) return null
  const now = new Date()
  const startToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime()
  const target = new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime()
  const diffDays = Math.round((target - startToday) / 86_400_000)
  if (diffDays < 0) return 'expired'
  if (diffDays <= 30) return 'medium'
  return null
}

function renderExpiryValue(expiry?: string | null) {
  if (!expiry) return '—'
  const label = safeDateLabel(expiry)
  if (label === '—') return '—'
  const tone = getExpiryBadgeClass(expiry)
  if (tone) {
    return (
      <span className={`badge ${tone}`}>
        {label}
        {tone === 'expired' ? ' · Expired' : ''}
      </span>
    )
  }
  return label
}

export default function ProductDetailModal({
  product,
  batches,
  loadingBatches,
  batchesError,
  busy,
  setBusy,
  onClose,
  onProductUpdated,
  onAdjusted,
  onError: notifyError,
  onReceiveBatch
}: ProductDetailModalProps) {
  const [modalError, setModalError] = useState('')
  function onError(message: string) {
    setModalError(message)
    if (!message) notifyError('')
  }

  useEffect(() => {
    setModalError('')
  }, [product?.id])

  function handleRequestClose() {
    if (!busy) onClose()
  }

  async function handleAdjustStock(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!product || busy) return
    onError('')
    const formElement = event.currentTarget
    const form = new FormData(formElement)
    let delta = Number(form.get('delta'))
    const type = String(form.get('type'))
    const note = String(form.get('note') || '').trim()
    if (!Number.isFinite(delta) || delta === 0) {
      onError('Adjustment delta must be a non-zero number.')
      return
    }
    if (type === 'waste') delta = -Math.abs(delta)
    else if (type === 'receipt') delta = Math.abs(delta)
    setBusy(true)
    try {
      if (product.is_weight_based) {
        const unit = product.weight_unit === 'g' ? 'g' : 'kg'
        const factor = unit === 'kg' ? 1000 : 1
        const result = await api<{ weight_stock_g: number }>(
          `/api/inventory/${product.id}/weight-adjust`,
          {
            method: 'POST',
            body: JSON.stringify({
              weight_delta_g: Math.round(delta * factor),
              transaction_type: type,
              note
            })
          }
        )
        onProductUpdated({ ...product, weight_stock_g: result.weight_stock_g })
        formElement.reset()
        await onAdjusted(
          `Weight stock adjusted. New balance: ${formatWeightGrams(result.weight_stock_g, unit)}`
        )
        return
      }
      const res = await api<{ current_stock: number }>(`/api/inventory/${product.id}/adjust`, {
        method: 'POST',
        body: JSON.stringify({ quantity_delta: delta, transaction_type: type, note })
      })
      onProductUpdated({ ...product, current_stock: res.current_stock })
      formElement.reset()
      await onAdjusted(`Stock adjusted. New balance: ${res.current_stock}`)
    } catch (e) {
      onError(e instanceof Error ? e.message : 'Adjustment failed')
    } finally {
      setBusy(false)
    }
  }

  const detailed = product as ProductDetail | null
  const isLowStock = Boolean(
    detailed &&
      !detailed.is_weight_based &&
      detailed.reorder_point > 0 &&
      detailed.current_stock * 5 < detailed.reorder_point
  )

  return (
    <Modal
      open={Boolean(detailed)}
      error={modalError}
      onClose={handleRequestClose}
      closeOnBackdrop={!busy}
      titleId="product-detail-heading"
      className="max-w-[740px]"
    >
      {detailed && (
        <div style={{ display: 'grid', gap: 14 }}>
          <div className="detail-header" style={{ marginBottom: 0 }}>
            <div>
              <p className="eyebrow">PRODUCT DETAILS</p>
              <h2 id="product-detail-heading" style={{ margin: '4px 0 6px', color: '#17382e' }}>
                {detailed.name}
              </h2>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
                <small className="subtle-text" style={{ fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace' }}>
                  SKU: {detailed.sku}
                </small>
                {detailed.barcode && (
                  <small className="subtle-text" style={{ fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace' }}>
                    • Barcode: {detailed.barcode}
                  </small>
                )}
                <StatusBadge value={isLowStock ? 'LOW' : detailed.status} />
              </div>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
              {!detailed.is_weight_based && onReceiveBatch && (
                <button
                  type="button"
                  className="secondary-button"
                  disabled={busy}
                  onClick={() => onReceiveBatch(detailed)}
                >
                  <PackagePlus size={15} />
                  Receive Batch
                </button>
              )}
              <button
                type="button"
                className="icon-button"
                aria-label="Close product details"
                disabled={busy}
                onClick={handleRequestClose}
              >
                <X size={18} />
              </button>
            </div>
          </div>

          <div className="detail-metrics" style={{ margin: 0 }}>
            <div className="detail-card">
              <span className="subtle-text" style={{ display: 'block', fontSize: 11 }}>Current Stock</span>
              <strong
                className={isLowStock ? 'danger-text' : ''}
                style={{ display: 'block', fontSize: 20, marginTop: 4, color: isLowStock ? undefined : '#17382e' }}
              >
                {detailed.is_weight_based
                  ? formatWeightGrams(detailed.weight_stock_g, detailed.weight_unit)
                  : `${detailed.current_stock} ${detailed.unit}`}
              </strong>
              <small className="subtle-text">Reorder level: {detailed.reorder_point}</small>
            </div>
            <div className="detail-card">
              <span className="subtle-text" style={{ display: 'block', fontSize: 11 }}>Selling Price</span>
              <strong style={{ display: 'block', fontSize: 20, marginTop: 4, color: '#17382e' }}>
                {formatINR(detailed.price)}
                {detailed.is_weight_based ? ` / ${detailed.weight_unit || 'kg'}` : ''}
              </strong>
              <small className="subtle-text">
                {detailed.mrp != null ? `MRP ${formatINR(detailed.mrp)}` : 'MRP —'}
              </small>
            </div>
            <div className="detail-card">
              <span className="subtle-text" style={{ display: 'block', fontSize: 11 }}>Purchase Cost</span>
              <strong style={{ display: 'block', fontSize: 20, marginTop: 4, color: '#17382e' }}>
                {detailed.purchase_price != null ? formatINR(detailed.purchase_price) : '—'}
              </strong>
              <small className="subtle-text">
                {detailed.gst_percentage != null ? `GST ${detailed.gst_percentage}%` : 'GST —'}
              </small>
            </div>
          </div>

          <div className="panel" style={{ padding: 15 }}>
            <h3 style={{ margin: '0 0 10px', fontSize: 13, color: '#17382e' }}>Product Information</h3>
            <div
              style={{
                display: 'grid',
                gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))',
                gap: 8
              }}
            >
              <div className="detail-card" style={{ padding: '9px 11px' }}>
                <small className="subtle-text" style={{ display: 'block', fontSize: 11 }}>Category</small>
                <strong style={{ fontSize: 13, color: '#17382e' }}>
                  {detailed.category_name || detailed.category || 'General'}
                </strong>
              </div>
              <div className="detail-card" style={{ padding: '9px 11px' }}>
                <small className="subtle-text" style={{ display: 'block', fontSize: 11 }}>Supplier</small>
                <strong style={{ fontSize: 13, color: '#17382e' }}>
                  {detailed.supplier_name || 'Primary Supplier'}
                </strong>
              </div>
              <div className="detail-card" style={{ padding: '9px 11px' }}>
                <small className="subtle-text" style={{ display: 'block', fontSize: 11 }}>Brand</small>
                <strong style={{ fontSize: 13, color: '#17382e' }}>
                  {detailed.brand || '—'}
                </strong>
              </div>
              <div className="detail-card" style={{ padding: '9px 11px' }}>
                <small className="subtle-text" style={{ display: 'block', fontSize: 11 }}>Barcode</small>
                <strong style={{ fontSize: 12, fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace', color: '#17382e' }}>
                  {detailed.barcode || '—'}
                </strong>
              </div>
              <div className="detail-card" style={{ padding: '9px 11px' }}>
                <small className="subtle-text" style={{ display: 'block', fontSize: 11 }}>Min / Max / Safety / Reorder</small>
                <strong style={{ fontSize: 12, color: '#17382e' }}>
                  {detailed.minimum_stock ?? '—'} / {detailed.maximum_stock ?? '—'} / {detailed.safety_stock ?? '—'} / {detailed.reorder_point}
                </strong>
              </div>
              <div className="detail-card" style={{ padding: '9px 11px' }}>
                <small className="subtle-text" style={{ display: 'block', fontSize: 11 }}>Lead Time</small>
                <strong style={{ fontSize: 13, color: '#17382e' }}>
                  {detailed.lead_time_days != null ? `${detailed.lead_time_days} days` : '—'}
                </strong>
              </div>
              <div className="detail-card" style={{ padding: '9px 11px' }}>
                <small className="subtle-text" style={{ display: 'block', fontSize: 11 }}>Manufacturing Date</small>
                <strong style={{ fontSize: 13, color: '#17382e' }}>
                  {safeDateLabel(detailed.manufacturing_date)}
                </strong>
              </div>
              <div className="detail-card" style={{ padding: '9px 11px' }}>
                <small className="subtle-text" style={{ display: 'block', fontSize: 11 }}>Expiry Date</small>
                <strong style={{ fontSize: 13, color: '#17382e', display: 'block', marginTop: 2 }}>
                  {renderExpiryValue(detailed.expiry_date)}
                </strong>
              </div>
            </div>

            {detailed.is_weight_based && (
              <div
                className="insight-strip"
                style={{ margin: '12px 0 0', flexWrap: 'wrap', gap: '8px 18px', fontSize: 12 }}
              >
                <span>
                  Unit: <strong>{detailed.weight_unit || 'kg'}</strong>
                </span>
                <span>
                  Default Pack: <strong>{formatWeightGrams(detailed.default_weight_g, detailed.weight_unit)}</strong>
                </span>
                <span>
                  Increment: <strong>{formatWeightGrams(detailed.weight_increment_g, detailed.weight_unit)}</strong>
                </span>
                <span>
                  Min / Max Sale:{' '}
                  <strong>
                    {formatWeightGrams(detailed.minimum_weight_g, detailed.weight_unit)} –{' '}
                    {formatWeightGrams(detailed.maximum_weight_g, detailed.weight_unit)}
                  </strong>
                </span>
              </div>
            )}
          </div>

          <div className="panel" style={{ padding: 15 }}>
            <h3 style={{ margin: '0 0 10px', fontSize: 13, color: '#17382e' }}>Batch Traceability</h3>
            {loadingBatches ? (
              <p className="subtle-text" style={{ margin: 0 }}>Loading batches…</p>
            ) : batchesError ? (
              <p role="alert" style={{ color: '#b84232', fontSize: 13, margin: 0 }}>
                {batchesError}
              </p>
            ) : batches.length === 0 ? (
              <p className="subtle-text" style={{ margin: 0 }}>No active batches recorded.</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Lot Number</th>
                      <th>Qty</th>
                      <th>Received</th>
                      <th>Expiry</th>
                    </tr>
                  </thead>
                  <tbody>
                    {batches.map((b) => (
                      <tr key={b.id}>
                        <td>
                          <strong>{b.lot_number}</strong>
                        </td>
                        <td>{b.quantity}</td>
                        <td>{safeDateLabel(b.received_date)}</td>
                        <td>{renderExpiryValue(b.expiry_date)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          <div className="panel" style={{ padding: 15 }}>
            <h3
              style={{
                margin: '0 0 4px',
                fontSize: 13,
                color: '#17382e',
                display: 'flex',
                alignItems: 'center',
                gap: 6
              }}
            >
              <SlidersHorizontal size={15} /> Quick Stock Adjustment
            </h3>
            <p className="subtle-text" style={{ margin: '0 0 10px', fontSize: 12 }}>
              Damaged / Waste always deducts stock; Stock Receipt always adds stock.
            </p>
            <form onSubmit={handleAdjustStock}>
              <div
                className="form-grid"
                style={{ gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', margin: '0 0 10px' }}
              >
                <label>
                  Adjustment Delta ({detailed.is_weight_based ? detailed.weight_unit || 'kg' : detailed.unit || 'units'})
                  <input
                    name="delta"
                    type="number"
                    step={detailed.is_weight_based && detailed.weight_unit !== 'g' ? '0.001' : '1'}
                    required
                    placeholder="+10 or -5"
                  />
                </label>
                <label>
                  Reason
                  <select name="type">
                    <option value="adjustment">Count Adjustment</option>
                    <option value="receipt">Stock Receipt</option>
                    <option value="waste">Damaged / Waste</option>
                    <option value="transfer">Transfer</option>
                  </select>
                </label>
                <label style={{ gridColumn: '1 / -1' }}>
                  Note (optional)
                  <input
                    name="note"
                    type="text"
                    maxLength={500}
                    placeholder="Reason, box reference, or count note"
                  />
                </label>
              </div>
              <button
                type="submit"
                className="primary-button"
                disabled={busy}
                style={{ width: '100%' }}
              >
                {busy ? 'Applying…' : 'Apply Adjustment'}
              </button>
            </form>
          </div>
        </div>
      )}
    </Modal>
  )
}
