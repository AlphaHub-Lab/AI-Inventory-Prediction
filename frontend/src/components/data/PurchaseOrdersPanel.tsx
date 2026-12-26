import type { FormEvent } from 'react'
import { Check, CheckCheck, ChevronDown, ChevronRight, PackageCheck, Truck, X } from 'lucide-react'
import Modal from '../Modal'
import { StatusBadge } from '../StatusBadge'
import { formatINR } from '../../lib/format'
import { formatFieldValue, type Item, type ReceivingOrderState } from './helpers'

interface ReordersRecommendationsTableProps {
  items: Item[]
  actionLoading: boolean
  onAction: (recId: number, status: 'approved' | 'rejected') => void
}

export function ReordersRecommendationsTable({
  items,
  actionLoading,
  onAction
}: ReordersRecommendationsTableProps) {
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Product</th>
            <th>Current Stock</th>
            <th>Reorder Point</th>
            <th>Forecast Demand</th>
            <th>Recommended Qty</th>
            <th>Formula Explanation</th>
            <th>Status</th>
            <th>Actions</th>
          </tr>
        </thead>
        <tbody>
          {items.map((r) => (
            <tr key={String(r.id)}>
              <td><strong>{String(r.product_name ?? '—')}</strong></td>
              <td>{Number(r.current_stock ?? 0).toLocaleString('en-IN')}</td>
              <td>{Number(r.reorder_point ?? 0).toLocaleString('en-IN')}</td>
              <td>{Number(r.forecast_demand ?? 0).toLocaleString('en-IN')}</td>
              <td><strong style={{ color: '#0f766e', fontSize: 14 }}>{Number(r.recommended_quantity ?? 0).toLocaleString('en-IN')}</strong></td>
              <td style={{ maxWidth: 320, whiteSpace: 'normal', fontSize: 12, color: '#556961' }}>{String(r.explanation ?? '—')}</td>
              <td><StatusBadge value={String(r.status ?? '')} /></td>
              <td>
                <div style={{ display: 'flex', gap: 6 }}>
                  {r.status === 'draft' ? (
                    <>
                      <button
                        type="button"
                        className="btn-sm btn-approve"
                        disabled={actionLoading}
                        onClick={() => onAction(Number(r.id), 'approved')}
                        title="Approve recommendation"
                      >
                        <Check size={14} /> Approve
                      </button>
                      <button
                        type="button"
                        className="btn-sm btn-reject"
                        disabled={actionLoading}
                        onClick={() => onAction(Number(r.id), 'rejected')}
                        title="Reject recommendation"
                      >
                        <X size={14} /> Reject
                      </button>
                    </>
                  ) : (
                    <span style={{ fontSize: 12, color: '#889a92' }}>Actioned</span>
                  )}
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

interface PurchaseOrdersTableProps {
  items: Item[]
  canManageOrders: boolean
  actionLoading: boolean
  expandedOrders: Record<string, boolean>
  onToggleExpand: (poId: string) => void
  onUpdateStatus: (poId: string, status: string) => void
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
            <th>Created</th>
            <th>Order Actions</th>
          </tr>
        </thead>
        <tbody>
          {items.map((po) => {
            const poId = String(po.id)
            const itemsList =
              (po.items as Array<{
                id: string | number
                product_id: number
                product_name: string
                quantity: number
                received_quantity: number
                unit_price: number
              }>) || []
            const isExpanded = Boolean(expandedOrders[poId])
            const currentStatus = String(po.status ?? '')
            return (
              <tr key={poId} style={{ verticalAlign: 'top' }}>
                <td>
                  <button
                    type="button"
                    className="btn-sm"
                    style={{ background: 'transparent', padding: 0 }}
                    onClick={() => onToggleExpand(poId)}
                  >
                    {isExpanded ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
                    <strong>PO #{poId}</strong>
                  </button>
                </td>
                <td><strong>{String(po.supplier_name ?? '—')}</strong></td>
                <td><StatusBadge value={currentStatus} /></td>
                <td>{formatFieldValue(po.expected_delivery, 'expected_delivery')}</td>
                <td>
                  <span>{itemsList.length} line item(s)</span>
                  {isExpanded && (
                    <div style={{ marginTop: 6, padding: '6px 10px', background: '#f6f9f7', borderRadius: 6, fontSize: 12 }}>
                      {itemsList.map((it, idx) => (
                        <div key={String(it.id ?? `${it.product_id}-${idx}`)} style={{ margin: '2px 0' }}>
                          • {it.product_name}: <strong>{it.quantity} units</strong> @ {formatINR(it.unit_price)} · {it.received_quantity || 0} received
                        </div>
                      ))}
                    </div>
                  )}
                </td>
                <td>{formatFieldValue(po.created_at, 'created_at')}</td>
                <td>
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                    {canManageOrders && currentStatus === 'draft' && (
                      <button
                        type="button"
                        className="btn-sm btn-approve"
                        disabled={actionLoading}
                        onClick={() => onUpdateStatus(poId, 'approved')}
                      >
                        <CheckCheck size={14} /> Approve PO
                      </button>
                    )}
                    {canManageOrders && currentStatus === 'approved' && (
                      <button
                        type="button"
                        className="btn-sm btn-action"
                        disabled={actionLoading}
                        onClick={() => onUpdateStatus(poId, 'ordered')}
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
                            items: itemsList.map((item) => ({
                              id: String(item.id),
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
                    {!canManageOrders && currentStatus !== 'received' && (
                      <span style={{ fontSize: 12, color: '#889a92' }}>Owner/Admin only</span>
                    )}
                    {currentStatus === 'partially_received' && <span style={{ fontSize: 12 }}>Partial delivery</span>}
                    {currentStatus === 'received' && (
                      <span style={{ fontSize: 12, color: '#147252', fontWeight: 600 }}>Fulfilled</span>
                    )}
                  </div>
                </td>
              </tr>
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
  return (
    <Modal
      open={Boolean(order)}
      onClose={() => {
        if (!actionLoading) onClose()
      }}
      closeOnBackdrop={!actionLoading}
      titleId="receive-po-heading"
      backdropClassName="modal-backdrop"
      className="max-w-3xl!"
    >
      {order && (
        <div>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <h2 id="receive-po-heading">Receive PO #{order.id}</h2>
            <button
              type="button"
              className="icon-button"
              aria-label="Close modal"
              disabled={actionLoading}
              onClick={onClose}
            >
              <X size={18} />
            </button>
          </div>
          <p>Record delivered quantities and the supplier lot details. Leave quantity at zero for items not delivered yet.</p>
          <form onSubmit={onSubmit} style={{ display: 'grid', gap: 12 }}>
            {order.items.map((item) => {
              const remaining = Math.max(0, item.quantity - item.received_quantity)
              return (
                <fieldset
                  key={item.id}
                  style={{ display: 'grid', gridTemplateColumns: '110px 1fr 150px', gap: 8, alignItems: 'end', border: '1px solid #dce5df', borderRadius: 8, padding: 12 }}
                >
                  <legend>
                    {item.product_name} — {remaining} remaining
                  </legend>
                  <label>
                    Received
                    <input name={`quantity-${item.id}`} type="number" min="0" max={remaining} defaultValue={remaining} required />
                  </label>
                  <label>
                    Lot / batch
                    <input name={`lot-${item.id}`} maxLength={80} placeholder="Supplier lot number" />
                  </label>
                  <label>
                    Expiry
                    <input name={`expiry-${item.id}`} type="date" />
                  </label>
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
