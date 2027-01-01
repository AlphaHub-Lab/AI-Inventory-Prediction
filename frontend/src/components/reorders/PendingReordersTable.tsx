import type { CSSProperties } from 'react'
import {
  Barcode,
  CheckCircle2,
  CheckSquare,
  Download,
  Edit2,
  FileCheck2,
  Plus,
  ShoppingCart,
  Square,
  Trash2,
  Truck,
  X
} from 'lucide-react'
import { formatINR, safeDateLabel } from '../../lib/format'
import type { PendingFilterMode, PendingReorderRow, StoreCapabilityFlags } from './types'

interface SupplierOption {
  id: string
  name: string
}

interface PendingReordersTableProps {
  items: PendingReorderRow[]
  totalItemsCount: number
  pendingFilter: PendingFilterMode
  onClearFilter: () => void
  pendingTotal: number
  expiryByProductId: Map<number, string>
  selectedItemIds: number[]
  isAllSelected: boolean
  flags: StoreCapabilityFlags
  editingItemId: number | null
  editQty: string
  savingItemId?: number | null
  deletingItemId?: number | null
  setEditingItemId: (id: number | null) => void
  setEditQty: (val: string) => void
  onUpdateQty: (id: number) => void
  onRemoveItem: (id: number, productName: string) => void
  onToggleSelectAll: () => void
  onToggleSelectItem: (id: number) => void
  onClearSelection: () => void
  onExportCSV: () => void
  onReceiveSelected: () => void
  onReceiveSingle: (item: PendingReorderRow) => void
  onOpenAddModal: () => void
  onCreatePO: () => void
  creatingPO: boolean
  targetPOItemsCount: number
  unassignedTargetCount: number
  distinctTargetSuppliersCount: number
  supplierOptions: SupplierOption[]
  selectedSupplierId: string
  onSelectSupplierId: (id: string) => void
}

function pendingStatusStyle(status: string): CSSProperties {
  switch (status.toLowerCase()) {
    case 'received':
      return { background: '#d7f2e5', color: '#0b392f', border: '1px solid #9fd8bc' }
    case 'partially_received':
      return { background: '#fff3e9', color: '#a45c21', border: '1px solid #f0d3b8' }
    case 'ordered':
      return { background: '#e4f3f1', color: '#0f766e', border: '1px solid #b5ded9' }
    default:
      return { background: '#e7f7ef', color: '#147252', border: '1px solid #bde6cf' }
  }
}

function reasonBadgeStyle(source?: string): CSSProperties {
  if (source === 'expired_stock' || source === 'expired_and_low') {
    return { background: '#fff7e4', color: '#8a560b', border: '1px solid #f0dcaa' }
  }
  if (source === 'manual') {
    return { background: '#e4f3f1', color: '#0f766e', border: '1px solid #b5ded9' }
  }
  return { background: '#fff0ee', color: '#b84737', border: '1px solid #f5c6c0' }
}

const FILTER_LABELS: Record<Exclude<PendingFilterMode, 'all'>, string> = {
  manual: 'Manual Reorders',
  partially_received: 'Partially Received'
}

export default function PendingReordersTable({
  items,
  totalItemsCount,
  pendingFilter,
  onClearFilter,
  pendingTotal,
  expiryByProductId,
  selectedItemIds,
  isAllSelected,
  flags,
  editingItemId,
  editQty,
  savingItemId = null,
  deletingItemId = null,
  setEditingItemId,
  setEditQty,
  onUpdateQty,
  onRemoveItem,
  onToggleSelectAll,
  onToggleSelectItem,
  onClearSelection,
  onExportCSV,
  onReceiveSelected,
  onReceiveSingle,
  onOpenAddModal,
  onCreatePO,
  creatingPO,
  targetPOItemsCount,
  unassignedTargetCount,
  distinctTargetSuppliersCount,
  supplierOptions,
  selectedSupplierId,
  onSelectSupplierId
}: PendingReordersTableProps) {
  const { capability, isClothing, supportsPackSize, allowDecimals } = flags

  return (
    <section className="panel table-panel" role="tabpanel" id="panel-pending" aria-labelledby="tab-pending">
      <div className="table-toolbar flex-wrap gap-3">
        <div className="min-w-[220px] max-w-[600px]">
          <div className="flex flex-wrap items-center gap-2">
            <strong className="text-[14px] text-[#17382e] inline-flex items-center gap-2">
              <ShoppingCart size={16} className="text-[#0f766e]" />
              <span>
                Active Reorder List ({items.length}{pendingFilter !== 'all' ? ` of ${totalItemsCount}` : ''})
              </span>
            </strong>
            {pendingFilter !== 'all' && (
              <button
                type="button"
                onClick={onClearFilter}
                className="badge inline-flex items-center gap-1 cursor-pointer hover:opacity-85"
                style={{ background: '#e4f3f1', color: '#0f766e', border: '1px solid #b5ded9' }}
              >
                <span>{FILTER_LABELS[pendingFilter]}</span>
                <X size={11} />
                <span className="underline ml-0.5">Clear filter</span>
              </button>
            )}
          </div>
          <small className="text-[12px] text-[#52645c] block mt-1 whitespace-normal">
            Edit requested quantities, export clean CSV sheets, or receive arriving stock directly into local inventory.
            {distinctTargetSuppliersCount > 1 && ' Selected items span multiple suppliers and will create separate POs per assigned supplier.'}
          </small>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={onExportCSV}
            className="secondary-button"
          >
            <Download size={14} />
            <span>Export CSV ({selectedItemIds.length > 0 ? `${selectedItemIds.length} Selected` : 'All'})</span>
          </button>

          <button
            type="button"
            onClick={onReceiveSelected}
            disabled={selectedItemIds.length === 0}
            className={selectedItemIds.length > 0 ? 'btn-sm btn-approve min-h-[39px] px-3.5 text-[13px]' : 'secondary-button opacity-60 cursor-not-allowed'}
            title="Directly receive real-life arrived stock into local inventory"
          >
            <Truck size={15} />
            <span>Receive Selected ({selectedItemIds.length})</span>
          </button>

          {unassignedTargetCount > 0 && (
            <select
              aria-label="Supplier for unassigned reorder items"
              value={selectedSupplierId}
              onChange={(e) => onSelectSupplierId(e.target.value)}
              className="min-h-[39px] px-3 rounded-[7px] bg-white border border-[#d9e3de] text-[12px] text-[#18352d]"
            >
              <option value="">
                Select supplier for {unassignedTargetCount} unassigned…
              </option>
              {supplierOptions.map((sup) => (
                <option key={sup.id} value={sup.id}>
                  {sup.name}
                </option>
              ))}
            </select>
          )}

          <button
            type="button"
            onClick={onCreatePO}
            disabled={creatingPO || targetPOItemsCount === 0 || (unassignedTargetCount > 0 && !selectedSupplierId)}
            className="primary-button"
          >
            <FileCheck2 size={15} />
            <span>{creatingPO ? 'Creating PO…' : 'Create PO'}</span>
          </button>
        </div>
      </div>

      {items.length === 0 ? (
        <div className="empty-state">
          <CheckCircle2 size={38} className="mx-auto text-[#147252] mb-2 opacity-80" />
          <p className="font-semibold text-[#17382e] text-[15px] m-0">
            {pendingFilter !== 'all'
              ? `No ${FILTER_LABELS[pendingFilter].toLowerCase()} items in the reorder basket.`
              : 'No items currently require reordering.'}
          </p>
          <p className="text-[13px] mt-1 mb-0">
            {pendingFilter !== 'all'
              ? 'Clear the active filter to view all pending reorder requests.'
              : 'Your current stock levels do not require replenishment.'}
          </p>
          <div className="mt-4 flex items-center justify-center gap-2">
            {pendingFilter !== 'all' && (
              <button type="button" onClick={onClearFilter} className="secondary-button">
                Clear filter
              </button>
            )}
            <button type="button" onClick={onOpenAddModal} className="primary-button">
              <Plus size={14} />
              <span>Add Manual Reorder</span>
            </button>
          </div>
        </div>
      ) : (
        <>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th className="w-10 text-center">
                    <button
                      type="button"
                      aria-label={isAllSelected ? 'Deselect all reorder items' : 'Select all reorder items'}
                      onClick={onToggleSelectAll}
                      className="text-[#52645c] hover:text-[#17382e] transition inline-flex"
                      title={isAllSelected ? 'Deselect all' : 'Select all'}
                    >
                      {isAllSelected ? <CheckSquare size={17} className="text-[#0f766e]" /> : <Square size={17} />}
                    </button>
                  </th>
                  <th>Product Details</th>
                  <th>Current Stock</th>
                  <th>Reorder Level</th>
                  <th>Requested Qty</th>
                  <th>Received / Remaining</th>
                  <th>Unit</th>
                  <th>Expiry Date</th>
                  <th>Unit Price (₹)</th>
                  <th>Est. Cost (₹)</th>
                  <th>Supplier</th>
                  <th>Reason</th>
                  <th>Status</th>
                  <th className="text-right">Actions</th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => {
                  const isSelected = selectedItemIds.includes(item.id)
                  const isPartiallyReceived = item.status === 'partially_received'
                  const remainingQty = item.remaining_quantity ?? Math.max(item.selected_quantity - item.received_quantity, 0)
                  const expiryRaw = item.expiry_date ?? item.earliest_expiry ?? expiryByProductId.get(item.product_id)
                  const expiryLabel = safeDateLabel(expiryRaw)
                  const unitPrice = item.purchase_price ?? 0
                  const estCost = item.estimated_cost ?? unitPrice * remainingQty
                  const isCriticallyLow = item.reorder_level > 0 && item.current_stock * 5 < item.reorder_level

                  return (
                    <tr
                      key={item.id}
                      style={isSelected ? { background: '#eef7f2' } : undefined}
                    >
                      <td className="text-center">
                        <button
                          type="button"
                          aria-label={`${isSelected ? 'Deselect' : 'Select'} ${item.product_name}`}
                          onClick={() => onToggleSelectItem(item.id)}
                          className="text-[#52645c] hover:text-[#17382e] transition inline-flex"
                        >
                          {isSelected ? <CheckSquare size={17} className="text-[#0f766e]" /> : <Square size={17} />}
                        </button>
                      </td>
                      <td style={{ maxWidth: 260, whiteSpace: 'normal' }}>
                        <strong>{item.product_name}</strong>
                        <small className="sku-cell flex flex-wrap items-center gap-2">
                          <span>SKU: {item.sku}</span>
                          {item.barcode && (
                            <span className="text-[#0f766e] inline-flex items-center gap-0.5">
                              <Barcode size={12} /> {item.barcode}
                            </span>
                          )}
                          {isClothing && (item.size || item.color) && (
                            <span className="badge medium">
                              {item.color ? `${item.color} / ` : ''}{item.size || ''}
                            </span>
                          )}
                          {supportsPackSize && item.pack_size && (
                            <span className="text-[#52645c]">Pack: {item.pack_size}</span>
                          )}
                        </small>
                      </td>
                      <td className="font-mono font-medium">
                        {isCriticallyLow ? (
                          <span className="badge low">{item.current_stock}</span>
                        ) : (
                          <span>{item.current_stock}</span>
                        )}
                      </td>
                      <td className="font-mono text-[#52645c]">{item.reorder_level}</td>
                      <td>
                        {editingItemId === item.id ? (
                          <div className="flex items-center gap-1.5">
                            <input
                              type="number"
                              aria-label={`Requested quantity for ${item.product_name}`}
                              step={allowDecimals ? 'any' : '1'}
                              min={allowDecimals ? '0.001' : '1'}
                              value={editQty}
                              onChange={(e) => setEditQty(e.target.value)}
                              className="w-20 min-h-[29px] px-2 rounded-[6px] bg-white border border-[#0f766e] text-[#18352d] text-[12px] font-mono"
                            />
                            <button
                              type="button"
                              disabled={savingItemId === item.id || deletingItemId === item.id}
                              onClick={() => onUpdateQty(item.id)}
                              className="btn-sm btn-action disabled:opacity-50"
                            >
                              {savingItemId === item.id ? 'Saving…' : 'Save'}
                            </button>
                            <button
                              type="button"
                              disabled={savingItemId === item.id}
                              onClick={() => setEditingItemId(null)}
                              className="text-action disabled:opacity-50"
                            >
                              Cancel
                            </button>
                          </div>
                        ) : (
                          <div className="flex items-center gap-2">
                            <strong className="font-mono text-[13px]">{item.selected_quantity}</strong>
                            <button
                              type="button"
                              aria-label={`Edit requested quantity for ${item.product_name}`}
                              onClick={() => {
                                setEditingItemId(item.id)
                                setEditQty(String(item.selected_quantity))
                              }}
                              className="p-1 text-[#52645c] hover:text-[#0f766e] transition"
                              title="Edit requested quantity"
                            >
                              <Edit2 size={13} />
                            </button>
                          </div>
                        )}
                      </td>
                      <td>
                        {isPartiallyReceived ? (
                          <div>
                            <strong className="font-mono text-[12px] text-[#a45c21]">
                              {item.received_quantity} received
                            </strong>
                            <small className="font-mono">{remainingQty} remaining</small>
                          </div>
                        ) : (
                          <span className="text-[#62736b]">—</span>
                        )}
                      </td>
                      <td className="font-mono text-[12px]">
                        {item.unit || capability.default_unit}
                      </td>
                      <td className="font-mono text-[12px]" style={expiryLabel !== '—' && (item.source === 'expired_stock' || item.source === 'expired_and_low') ? { color: '#b84737', fontWeight: 600 } : undefined}>
                        {expiryLabel}
                      </td>
                      <td className="font-mono text-[12px]">
                        {formatINR(unitPrice)}
                      </td>
                      <td className="font-mono text-[12px] font-semibold text-[#147252]">
                        {formatINR(estCost)}
                      </td>
                      <td>{item.supplier_name || 'Unassigned'}</td>
                      <td>
                        <span className="badge" style={reasonBadgeStyle(item.source)}>
                          {item.reason || item.source}
                        </span>
                      </td>
                      <td>
                        <span className="badge" style={pendingStatusStyle(item.status)}>
                          {item.status.replaceAll('_', ' ')}
                        </span>
                      </td>
                      <td className="text-right">
                        <div className="inline-flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => onReceiveSingle(item)}
                            className="btn-sm btn-approve"
                            title="Directly receive physical delivery into local stock"
                          >
                            <Truck size={13} />
                            <span>Add to Stock</span>
                          </button>

                          <button
                            type="button"
                            disabled={deletingItemId === item.id || savingItemId === item.id}
                            aria-label={`Remove ${item.product_name} from reorder list`}
                            onClick={() => onRemoveItem(item.id, item.product_name)}
                            className="btn-sm btn-reject disabled:opacity-50"
                            title="Remove from reorder list (does not delete product)"
                          >
                            <Trash2 size={13} />
                          </button>
                        </div>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>

          <div className="table-toolbar flex-wrap gap-3 border-t border-[#e6ece8] border-b-0">
            <div className="text-[12px] text-[#52645c]">
              <span>Selected: <strong className="text-[#17382e]">{selectedItemIds.length}</strong> of {items.length} items</span>
              {selectedItemIds.length > 0 && (
                <button
                  type="button"
                  onClick={onClearSelection}
                  className="text-action ml-3"
                >
                  Clear Selection
                </button>
              )}
            </div>

            <div className="flex items-center gap-3 text-[12px]">
              <span className="text-[#52645c]">
                {pendingFilter !== 'all' ? 'Filtered Estimated Cost:' : 'Total Estimated Basket Cost:'}
              </span>
              <strong className="text-[15px] text-[#147252] font-mono">
                {formatINR(pendingTotal)}
              </strong>
            </div>
          </div>
        </>
      )}
    </section>
  )
}
