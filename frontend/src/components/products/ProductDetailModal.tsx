import { FormEvent, useEffect, useState } from 'react'
import { SlidersHorizontal, X } from 'lucide-react'
import Modal from '../Modal'
import { api } from '../../lib/api'
import { formatINR, formatWeightGrams } from '../../lib/format'
import type { InventoryBatch, Product } from '../../types'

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
  onError: notifyError
}: ProductDetailModalProps) {
  const [modalError, setModalError] = useState('')
  function onError(message: string) {
    setModalError(message)
    if (!message) notifyError('')
  }

  useEffect(() => { setModalError('') }, [product?.id])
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
    const note = String(form.get('note') || '')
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

  return (
    <Modal
      open={Boolean(product)}
      error={modalError}
      onClose={handleRequestClose}
      closeOnBackdrop={!busy}
      titleId="product-detail-heading"
      className="max-w-[680px]!"
    >
      {product && (
        <>
          <div className="detail-header">
            <div>
              <p className="eyebrow">PRODUCT DETAILS</p>
              <h2 id="product-detail-heading">{product.name}</h2>
              <small className="detail-sku">SKU: {product.sku}</small>
            </div>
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

          <div className="detail-metrics">
            <div className="detail-card">
              <span className="card-label">Current Stock</span>
              <span
                className={`card-value ${
                  !product.is_weight_based &&
                  product.reorder_point > 0 &&
                  product.current_stock * 5 < product.reorder_point
                    ? 'danger-text'
                    : ''
                }`}
              >
                {product.is_weight_based
                  ? formatWeightGrams(product.weight_stock_g, product.weight_unit)
                  : `${product.current_stock}/${product.reorder_point}`}
              </span>
              <small>
                {product.is_weight_based ? product.weight_unit || 'kg' : product.unit}
              </small>
            </div>
            <div className="detail-card">
              <span className="card-label">Reorder Point</span>
              <span className="card-value">{product.reorder_point}</span>
              <small>threshold</small>
            </div>
            <div className="detail-card">
              <span className="card-label">Price</span>
              <span className="card-value">
                {formatINR(product.price)}
                {product.is_weight_based ? ` / ${product.weight_unit || 'kg'}` : ''}
              </span>
              <small>selling</small>
            </div>
          </div>

          <div className="panel" style={{ padding: 16 }}>
            <h3 style={{ margin: '0 0 10px', fontSize: 14 }}>Batch Traceability</h3>
            {loadingBatches ? (
              <p>Loading batches…</p>
            ) : batchesError ? (
              <p role="alert" style={{ color: '#b42318', fontSize: 13 }}>
                {batchesError}
              </p>
            ) : batches.length === 0 ? (
              <p className="subtle-text">No active batches recorded.</p>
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
                        <td>{b.received_date}</td>
                        <td>{b.expiry_date || '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          <div className="panel" style={{ padding: 16 }}>
            <h3
              style={{
                margin: '0 0 10px',
                fontSize: 14,
                display: 'flex',
                alignItems: 'center',
                gap: 6
              }}
            >
              <SlidersHorizontal size={15} /> Quick Stock Adjustment
            </h3>
            <form onSubmit={handleAdjustStock}>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
                <label style={{ fontSize: 12 }}>
                  Adjustment Delta (
                  {product.is_weight_based ? product.weight_unit || 'kg' : 'units'})
                  <input
                    name="delta"
                    type="number"
                    step={product.is_weight_based && product.weight_unit !== 'g' ? '0.001' : '1'}
                    required
                    placeholder="+10 or -5"
                  />
                </label>
                <label style={{ fontSize: 12 }}>
                  Reason
                  <select name="type">
                    <option value="adjustment">Count Adjustment</option>
                    <option value="receipt">Stock Receipt</option>
                    <option value="waste">Damaged / Waste</option>
                    <option value="transfer">Transfer</option>
                  </select>
                </label>
              </div>
              <p style={{ margin: '6px 0 0', fontSize: 11, color: '#64748b' }}>
                Damaged / Waste always deducts stock; Stock Receipt always adds stock.
              </p>
              <button
                type="submit"
                className="primary-button"
                disabled={busy}
                style={{ marginTop: 10, width: '100%' }}
              >
                {busy ? 'Applying…' : 'Apply Adjustment'}
              </button>
            </form>
          </div>
        </>
      )}
    </Modal>
  )
}
