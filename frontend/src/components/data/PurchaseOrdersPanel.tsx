import { type FormEvent, Fragment, useEffect, useMemo, useState } from 'react'
import { CheckCheck, ChevronDown, ChevronRight, PackageCheck, Plus, Trash2, Truck, X } from 'lucide-react'
import Modal from '../Modal'
import { StatusBadge } from '../StatusBadge'
import { api } from '../../lib/api'
import { formatINR, localDate } from '../../lib/format'
import type { Product, Supplier } from '../../types'
import { formatFieldValue, type Item, type ReceivingOrderState } from './helpers'

export function formatPONumber(po: { id?: unknown; po_number?: unknown }): string {
  const explicit = typeof po.po_number === 'string' && po.po_number.trim() ? po.po_number.trim() : ''
  return explicit || `PO-${String(po.id ?? '').slice(0, 8).toUpperCase()}`
}

interface PurchaseOrdersTableProps {
  items: Item[]
  canManageOrders: boolean
  actionLoading: boolean
  expandedOrders: Record<string, boolean>
  onToggleExpand: (poId: string) => void
  onUpdateStatus: (poId: string, status: string, label?: string) => void
  onOpenReceive: (order: ReceivingOrderState) => void
}

export function PurchaseOrdersTable({
  items,
  canManageOrders,
  actionLoading,
  expandedOrders,
  onToggleExpand,
  onUpdateStatus,
  onOpenReceive
}: PurchaseOrdersTableProps) {
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>PO #</th>
            <th>Supplier</th>
            <th>Status</th>
            <th>Expected Delivery</th>
            <th>Items</th>
            <th>Total Amount (₹)</th>
            <th>Created</th>
            <th>Order Actions</th>
          </tr>
        </thead>
        <tbody>
          {items.map((po) => {
            const poId = String(po.id)
            const poNumber = formatPONumber(po)
            const itemsList =
              (po.items as Array<{
                id: string | number
                product_id: number
                product_name: string
                quantity: number
                received_quantity: number
                unit_price: number
              }>) || []
            const computedTotal =
              typeof po.total_amount === 'number' && Number.isFinite(po.total_amount)
                ? po.total_amount
                : itemsList.reduce(
                    (sum, it) => sum + Number(it.quantity || 0) * Number(it.unit_price || 0),
                    0
                  )
            const isExpanded = Boolean(expandedOrders[poId])
            const currentStatus = String(po.status ?? '')
            const canCancel =
              canManageOrders && (currentStatus === 'draft' || currentStatus === 'approved' || currentStatus === 'ordered')
            return (
              <Fragment key={poId}>
                <tr>
                  <td>
                    <button
                      type="button"
                      className="btn-sm"
                      style={{ background: 'transparent', padding: 0, color: '#17382e' }}
                      aria-expanded={isExpanded}
                      onClick={() => onToggleExpand(poId)}
                    >
                      {isExpanded ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
                      <strong>{poNumber}</strong>
                    </button>
                  </td>
                  <td><strong>{String(po.supplier_name ?? '—')}</strong></td>
                  <td><StatusBadge value={currentStatus} /></td>
                  <td>{formatFieldValue(po.expected_delivery, 'expected_delivery')}</td>
                  <td>{itemsList.length} line item{itemsList.length === 1 ? '' : 's'}</td>
                  <td><strong>{formatINR(computedTotal)}</strong></td>
                  <td>{formatFieldValue(po.created_at, 'created_at')}</td>
                  <td>
                    <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                      {canManageOrders && currentStatus === 'draft' && (
                        <button
                          type="button"
                          className="btn-sm btn-approve"
                          disabled={actionLoading}
                          onClick={() => onUpdateStatus(poId, 'approved', poNumber)}
                        >
                          <CheckCheck size={14} /> Approve PO
                        </button>
                      )}
                      {canManageOrders && currentStatus === 'approved' && (
                        <button
                          type="button"
                          className="btn-sm btn-action"
                          disabled={actionLoading}
                          onClick={() => onUpdateStatus(poId, 'ordered', poNumber)}
                        >
                          <Truck size={14} /> Mark Ordered
                        </button>
                      )}
                      {canManageOrders && (currentStatus === 'ordered' || currentStatus === 'partially_received') && (
                        <button
                          type="button"
                          className="btn-sm btn-approve"
                          disabled={actionLoading}
                          onClick={() =>
                            onOpenReceive({
                              id: poId,
                              po_number: poNumber,
                              items: itemsList.map((item) => ({
                                id: String(item.id),
                                product_id: item.product_id,
                                product_name: item.product_name,
                                quantity: item.quantity,
                                received_quantity: item.received_quantity || 0
                              }))
                            })
                          }
                        >
                          <PackageCheck size={14} /> Receive Goods
                        </button>
                      )}
                      {canCancel && (
                        <button
                          type="button"
                          className="btn-sm btn-reject"
                          disabled={actionLoading}
                          onClick={() => {
                            if (window.confirm(`Cancel ${poNumber}? This cannot be undone.`)) {
                              onUpdateStatus(poId, 'cancelled', poNumber)
                            }
                          }}
                        >
                          <X size={14} /> Cancel PO
                        </button>
                      )}
                      {!canManageOrders && currentStatus !== 'received' && currentStatus !== 'cancelled' && (
                        <span style={{ fontSize: 12, color: '#52645c' }}>Owner/Admin only</span>
                      )}
                      {currentStatus === 'partially_received' && <span style={{ fontSize: 12, color: '#52645c' }}>Partial delivery</span>}
                      {currentStatus === 'received' && (
                        <span style={{ fontSize: 12, color: '#147252', fontWeight: 600 }}>Fulfilled</span>
                      )}
                      {currentStatus === 'cancelled' && (
                        <span style={{ fontSize: 12, color: '#b84737', fontWeight: 600 }}>Cancelled</span>
                      )}
                    </div>
                  </td>
                </tr>
                {isExpanded && (
                  <tr>
                    <td colSpan={8} style={{ background: '#f8fbf9', padding: '12px 20px', whiteSpace: 'normal' }}>
                      {itemsList.length === 0 ? (
                        <span style={{ fontSize: 12, color: '#52645c' }}>No line items recorded for this purchase order.</span>
                      ) : (
                        <div style={{ display: 'grid', gap: 6 }}>
                          <div style={{ fontSize: 11, fontWeight: 700, textTransform: 'uppercase', letterSpacing: '0.5px', color: '#52645c' }}>
                            Line Items for {poNumber}
                          </div>
                          <div style={{ overflowX: 'auto' }}>
                            <table style={{ background: '#fff', border: '1px solid #e5ece8', borderRadius: 6 }}>
                              <thead>
                                <tr>
                                  <th>Product</th>
                                  <th>Ordered Qty</th>
                                  <th>Received Qty</th>
                                  <th>Unit Price</th>
                                  <th>Line Total</th>
                                </tr>
                              </thead>
                              <tbody>
                                {itemsList.map((it, idx) => (
                                  <tr key={String(it.id ?? `${it.product_id}-${idx}`)}>
                                    <td><strong>{it.product_name}</strong></td>
                                    <td>{Number(it.quantity || 0).toLocaleString('en-IN')}</td>
                                    <td>{Number(it.received_quantity || 0).toLocaleString('en-IN')}</td>
                                    <td>{formatINR(it.unit_price)}</td>
                                    <td><strong>{formatINR(Number(it.quantity || 0) * Number(it.unit_price || 0))}</strong></td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        </div>
                      )}
                    </td>
                  </tr>
                )}
              </Fragment>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

interface ReceivePOModalProps {
  order: ReceivingOrderState | null
  actionLoading: boolean
  onClose: () => void
  onSubmit: (event: FormEvent<HTMLFormElement>) => void
}

export function ReceivePOModal({ order, actionLoading, onClose, onSubmit }: ReceivePOModalProps) {
  const compactDate = localDate().replace(/-/g, '')
  const heading = order ? `Receive ${order.po_number || formatPONumber(order)}` : 'Receive PO'

  return (
    <Modal
      open={Boolean(order)}
      onClose={() => {
        if (!actionLoading) onClose()
      }}
      closeOnBackdrop={!actionLoading}
      title={heading}
      titleId="receive-po-heading"
      className="max-w-3xl!"
    >
      {order && (
        <div>
          <p style={{ margin: '0 0 12px', fontSize: 13, color: '#52645c' }}>
            Record delivered quantities and supplier lot details. Leave quantity at zero for items not delivered yet.
          </p>
          <form onSubmit={onSubmit} style={{ display: 'grid', gap: 12 }}>
            {order.items.map((item) => {
              const remaining = Math.max(0, item.quantity - item.received_quantity)
              const defaultLot = `LOT-${compactDate}-${item.product_id}`
              return (
                <fieldset
                  key={item.id}
                  style={{ border: '1px solid #d9e3de', borderRadius: 8, padding: 12, margin: 0, background: '#f8fbf9' }}
                >
                  <legend style={{ fontSize: 13, fontWeight: 700, color: '#17382e', padding: '0 6px' }}>
                    {item.product_name} — {remaining} remaining
                  </legend>
                  <div className="form-grid" style={{ margin: '8px 0 0' }}>
                    <label>
                      Received Qty *
                      <input
                        name={`quantity-${item.id}`}
                        type="number"
                        min="0"
                        max={remaining}
                        defaultValue={remaining}
                        required
                      />
                    </label>
                    <label>
                      Lot / Batch Number *
                      <input
                        name={`lot-${item.id}`}
                        maxLength={80}
                        defaultValue={defaultLot}
                        required
                        placeholder="Supplier lot number"
                      />
                    </label>
                    <label>
                      Expiry Date (optional)
                      <input name={`expiry-${item.id}`} type="date" />
                    </label>
                  </div>
                </fieldset>
              )
            })}
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
              <button type="button" className="secondary-button" disabled={actionLoading} onClick={onClose}>
                Cancel
              </button>
              <button type="submit" className="primary-button" disabled={actionLoading}>
                {actionLoading ? 'Recording…' : 'Record receipt'}
              </button>
            </div>
          </form>
        </div>
      )}
    </Modal>
  )
}

interface DraftPOLine {
  key: number
  product_id: string
  quantity: string
  unit_price: string
}

interface CreatePOModalProps {
  open: boolean
  onClose: () => void
  onCreated: (message: string) => void
}

export function CreatePOModal({ open, onClose, onCreated }: CreatePOModalProps) {
  const [suppliers, setSuppliers] = useState<Supplier[]>([])
  const [products, setProducts] = useState<Product[]>([])
  const [loadingOptions, setLoadingOptions] = useState(false)
  const [supplierId, setSupplierId] = useState('')
  const [expectedDelivery, setExpectedDelivery] = useState('')
  const [lines, setLines] = useState<DraftPOLine[]>([{ key: 1, product_id: '', quantity: '1', unit_price: '' }])
  const [nextKey, setNextKey] = useState(2)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    setLoadingOptions(true)
    setError('')
    setSupplierId('')
    setExpectedDelivery('')
    setLines([{ key: 1, product_id: '', quantity: '1', unit_price: '' }])
    setNextKey(2)

    Promise.all([
      api<Supplier[]>('/api/suppliers', { signal: controller.signal }),
      api<{ items: Product[] }>('/api/products?page_size=100', { signal: controller.signal })
    ])
      .then(([sups, prodRes]) => {
        if (controller.signal.aborted) return
        setSuppliers(sups)
        setProducts(Array.isArray(prodRes.items) ? prodRes.items : [])
        if (sups.length > 0) {
          setSupplierId(String(sups[0].id))
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setError(err instanceof Error ? err.message : 'Could not load suppliers or products.')
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoadingOptions(false)
      })
    return () => controller.abort()
  }, [open])

  const supplierProducts = useMemo(
    () => products.filter((p) => String(p.supplier_id ?? '') === supplierId),
    [products, supplierId]
  )

  const handleSupplierChange = (newSupplierId: string) => {
    setSupplierId(newSupplierId)
    setLines([{ key: nextKey, product_id: '', quantity: '1', unit_price: '' }])
    setNextKey((k) => k + 1)
  }

  const updateLine = (key: number, patch: Partial<DraftPOLine>) => {
    setLines((prev) => prev.map((line) => (line.key === key ? { ...line, ...patch } : line)))
  }

  const handleSelectProduct = (key: number, prodId: string) => {
    const product = supplierProducts.find((p) => String(p.id) === prodId)
    const defaultCost = product
      ? String(product.purchase_price != null && product.purchase_price > 0 ? product.purchase_price : product.price)
      : ''
    updateLine(key, { product_id: prodId, unit_price: defaultCost })
  }

  const estimatedTotal = useMemo(
    () =>
      lines.reduce((sum, line) => {
        const qty = Number(line.quantity)
        const price = Number(line.unit_price)
        if (!Number.isFinite(qty) || !Number.isFinite(price) || qty <= 0 || price <= 0) return sum
        return sum + qty * price
      }, 0),
    [lines]
  )

  const handleSubmit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    if (saving) return
    if (!supplierId) {
      setError('Select a supplier before creating a purchase order.')
      return
    }
    const parsedItems = lines.map((line) => ({
      product_id: Number(line.product_id),
      quantity: Number(line.quantity),
      unit_price: Number(line.unit_price)
    }))
    if (!parsedItems.length || parsedItems.some((it) => !it.product_id)) {
      setError('Select a product for every line item.')
      return
    }
    if (parsedItems.some((it) => !Number.isInteger(it.quantity) || it.quantity <= 0)) {
      setError('Enter a whole-number quantity of at least 1 for every line.')
      return
    }
    if (parsedItems.some((it) => !Number.isFinite(it.unit_price) || it.unit_price <= 0)) {
      setError('Enter a unit price greater than 0 for every line.')
      return
    }

    setSaving(true)
    setError('')
    try {
      const res = await api<{ id: string | number; po_number?: string }>('/api/purchase-orders', {
        method: 'POST',
        body: JSON.stringify({
          supplier_id: supplierId,
          expected_delivery: expectedDelivery || null,
          items: parsedItems
        })
      })
      onCreated(`Purchase order ${formatPONumber(res)} created.`)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not create purchase order.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <Modal
      open={open}
      onClose={() => {
        if (!saving) onClose()
      }}
      closeOnBackdrop={!saving}
      title="Create Purchase Order"
      titleId="create-po-heading"
      error={error}
      className="max-w-3xl!"
    >
      <p style={{ margin: '0 0 10px', fontSize: 13, color: '#52645c' }}>
        Select a supplier and add one or more products linked to that supplier.
      </p>
      <form onSubmit={(e) => void handleSubmit(e)} style={{ display: 'grid', gap: 14 }}>
        <div className="form-grid" style={{ gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', margin: 0 }}>
          <label>
            Supplier *
            <select
              required
              disabled={loadingOptions}
              value={supplierId}
              onChange={(e) => handleSupplierChange(e.target.value)}
            >
              {!suppliers.length && <option value="">{loadingOptions ? 'Loading suppliers…' : 'No suppliers available'}</option>}
              {suppliers.map((s) => (
                <option key={String(s.id)} value={String(s.id)}>
                  {s.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            Expected Delivery (optional)
            <input
              type="date"
              value={expectedDelivery}
              onChange={(e) => setExpectedDelivery(e.target.value)}
            />
          </label>
        </div>

        <div style={{ border: '1px solid #d9e3de', borderRadius: 8, padding: 12, background: '#f8fbf9', display: 'grid', gap: 10 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <strong style={{ fontSize: 13, color: '#17382e' }}>Order Lines</strong>
            <button
              type="button"
              className="btn-sm btn-approve"
              disabled={!supplierProducts.length}
              onClick={() => {
                setLines((prev) => [...prev, { key: nextKey, product_id: '', quantity: '1', unit_price: '' }])
                setNextKey((k) => k + 1)
              }}
            >
              <Plus size={13} /> Add Line
            </button>
          </div>

          {!loadingOptions && supplierId && supplierProducts.length === 0 && (
            <div style={{ fontSize: 12, color: '#8a560b', background: '#fff7e4', padding: '8px 10px', borderRadius: 6, border: '1px solid #f3dfa8' }}>
              No products are linked to this supplier yet. Assign a product to this supplier first or pick another supplier.
            </div>
          )}

          {lines.map((line) => (
            <div
              key={line.key}
              className="form-grid"
              style={{ gridTemplateColumns: 'minmax(180px, 2fr) minmax(90px, 1fr) minmax(120px, 1fr) auto', alignItems: 'end', margin: 0, gap: 8 }}
            >
              <label>
                Product *
                <select
                  required
                  disabled={!supplierProducts.length}
                  value={line.product_id}
                  onChange={(e) => handleSelectProduct(line.key, e.target.value)}
                >
                  <option value="">Select product…</option>
                  {supplierProducts.map((p) => (
                    <option key={p.id} value={String(p.id)}>
                      {p.name} ({p.sku})
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Qty *
                <input
                  type="number"
                  min={1}
                  step={1}
                  required
                  value={line.quantity}
                  onChange={(e) => updateLine(line.key, { quantity: e.target.value })}
                />
              </label>
              <label>
                Unit Price (₹) *
                <input
                  type="number"
                  min={0.01}
                  step="0.01"
                  required
                  value={line.unit_price}
                  onChange={(e) => updateLine(line.key, { unit_price: e.target.value })}
                  placeholder="0.00"
                />
              </label>
              <button
                type="button"
                className="btn-sm btn-reject"
                style={{ minHeight: 38 }}
                disabled={lines.length === 1}
                aria-label="Remove line"
                onClick={() => setLines((prev) => prev.filter((item) => item.key !== line.key))}
              >
                <Trash2 size={14} />
              </button>
            </div>
          ))}
        </div>

        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
          <span style={{ fontSize: 13, color: '#52645c' }}>
            Estimated Total: <strong style={{ color: '#17382e', fontSize: 15 }}>{formatINR(estimatedTotal)}</strong>
          </span>
          <div style={{ display: 'flex', gap: 8 }}>
            <button type="button" className="secondary-button" disabled={saving} onClick={onClose}>
              Cancel
            </button>
            <button type="submit" className="primary-button" disabled={saving || loadingOptions || !supplierProducts.length}>
              {saving ? 'Creating…' : 'Create PO'}
            </button>
          </div>
        </div>
      </form>
    </Modal>
  )
}
