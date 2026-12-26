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
  Truck
} from 'lucide-react'
import { formatINR } from '../../lib/format'
import type { PendingReorderItem } from '../../types'
import type { StoreCapabilityFlags } from './types'

interface SupplierOption {
  id: string
  name: string
}

interface PendingReordersTableProps {
  items: PendingReorderItem[]
  pendingTotal: number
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
  onReceiveSingle: (item: PendingReorderItem) => void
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

export default function PendingReordersTable({
  items,
  pendingTotal,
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
    <div className="space-y-4" role="tabpanel" id="panel-pending" aria-labelledby="tab-pending">
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4 p-4 rounded-xl bg-white border border-slate-200 shadow-sm">
        <div>
          <h2 className="text-lg font-bold text-slate-900 flex items-center gap-2">
            <ShoppingCart size={20} className="text-indigo-700" />
            <span>Active Reorder List ({items.length})</span>
          </h2>
          <p className="text-xs text-slate-600 mt-0.5">
            Stores replenishment requests. Edit requested quantities, export clean CSV sheets, or receive arriving stock directly into local inventory.
            {distinctTargetSuppliersCount > 1 && ' Selected items span multiple suppliers and will create separate POs per assigned supplier.'}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <button
            type="button"
            onClick={onExportCSV}
            className="flex items-center gap-1.5 px-3 py-2 rounded-lg bg-slate-50 hover:bg-slate-100 text-slate-800 border border-slate-200 font-medium text-xs transition shadow-sm"
          >
            <Download size={15} />
            <span>Export CSV ({selectedItemIds.length > 0 ? `${selectedItemIds.length} Selected` : 'All'})</span>
          </button>

          <button
            type="button"
            onClick={onReceiveSelected}
            disabled={selectedItemIds.length === 0}
            className={`flex items-center gap-1.5 px-4 py-2 rounded-lg font-semibold text-xs md:text-sm transition shadow-sm ${
              selectedItemIds.length > 0
                ? 'bg-emerald-600 hover:bg-emerald-500 text-white shadow-emerald-600/20'
                : 'bg-slate-50 text-slate-600 cursor-not-allowed border border-slate-200'
            }`}
            title="Directly receive real-life arrived stock into local inventory"
          >
            <Truck size={16} />
            <span>Receive Selected into Stock ({selectedItemIds.length})</span>
          </button>

          {unassignedTargetCount > 0 && (
            <select
              aria-label="Supplier for unassigned reorder items"
              value={selectedSupplierId}
              onChange={(e) => onSelectSupplierId(e.target.value)}
              className="px-3 py-2 rounded-lg bg-white border border-slate-300 text-xs text-slate-800"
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
            className="flex items-center gap-1.5 px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white font-semibold text-xs md:text-sm transition shadow-lg shadow-indigo-600/20"
          >
            <FileCheck2 size={16} />
            <span>{creatingPO ? 'Creating PO…' : 'Create PO'}</span>
          </button>
        </div>
      </div>

      {items.length === 0 ? (
        <div className="p-12 text-center rounded-xl bg-white border border-slate-200 text-slate-600">
          <CheckCircle2 size={40} className="mx-auto text-emerald-700 mb-2 opacity-80" />
          <p className="font-semibold text-slate-900 text-base">No items currently require reordering.</p>
          <p className="text-sm mt-1">Your current stock levels do not require replenishment.</p>
          <button
            type="button"
            onClick={onOpenAddModal}
            className="mt-4 inline-flex items-center gap-2 px-4 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-500 text-white font-medium text-xs transition"
          >
            <Plus size={14} />
            <span>Add Manual Reorder</span>
          </button>
        </div>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
          <table className="w-full text-left text-sm text-slate-700">
            <thead className="bg-slate-50 text-xs uppercase text-slate-600 border-b border-slate-200">
              <tr>
                <th className="py-3 px-3 w-10 text-center">
                  <button
                    type="button"
                    aria-label={isAllSelected ? 'Deselect all reorder items' : 'Select all reorder items'}
                    onClick={onToggleSelectAll}
                    className="text-slate-600 hover:text-slate-900 transition"
                    title={isAllSelected ? 'Deselect all' : 'Select all'}
                  >
                    {isAllSelected ? <CheckSquare size={17} className="text-indigo-700" /> : <Square size={17} />}
                  </button>
                </th>
                <th className="py-3 px-4">Product Details</th>
                <th className="py-3 px-4">Current Stock</th>
                <th className="py-3 px-4">Reorder Level</th>
                <th className="py-3 px-4">Requested Qty</th>
                <th className="py-3 px-4">Received / Remaining</th>
                <th className="py-3 px-4">Unit</th>
                <th className="py-3 px-4">Supplier</th>
                <th className="py-3 px-4">Reason</th>
                <th className="py-3 px-4">Status</th>
                <th className="py-3 px-4 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200">
              {items.map((item) => {
                const isSelected = selectedItemIds.includes(item.id)
                const isPartiallyReceived = item.status === 'partially_received'
                const remainingQty = item.remaining_quantity ?? Math.max(item.selected_quantity - item.received_quantity, 0)

                return (
                  <tr
                    key={item.id}
                    className={`transition ${isSelected ? 'bg-indigo-50' : 'hover:bg-slate-50'}`}
                  >
                    <td className="py-3 px-3 text-center">
                      <button
                        type="button"
                        aria-label={`${isSelected ? 'Deselect' : 'Select'} ${item.product_name}`}
                        onClick={() => onToggleSelectItem(item.id)}
                        className="text-slate-600 hover:text-slate-900 transition"
                      >
                        {isSelected ? <CheckSquare size={17} className="text-indigo-700" /> : <Square size={17} />}
                      </button>
                    </td>
                    <td className="py-3 px-4">
                      <div className="font-semibold text-slate-900">{item.product_name}</div>
                      <div className="text-xs text-slate-600 font-mono flex flex-wrap items-center gap-2 mt-0.5">
                        <span>SKU: {item.sku}</span>
                        {item.barcode && (
                          <span className="text-indigo-700 flex items-center gap-0.5">
                            <Barcode size={12} /> {item.barcode}
                          </span>
                        )}
                        {isClothing && (item.size || item.color) && (
                          <span className="px-1.5 py-0.5 rounded bg-purple-50 text-purple-700 border border-purple-200 text-[10px] font-sans">
                            {item.color ? `${item.color} / ` : ''}{item.size || ''}
                          </span>
                        )}
                        {supportsPackSize && item.pack_size && (
                          <span className="text-slate-600">Pack: {item.pack_size}</span>
                        )}
                      </div>
                    </td>
                    <td className="py-3 px-4 font-mono font-medium">
                      <span
                        className={`px-2 py-0.5 rounded text-xs ${
                          item.reorder_level > 0 && item.current_stock * 5 < item.reorder_level
                            ? 'bg-rose-50 text-rose-700 font-semibold'
                            : 'text-slate-700'
                        }`}
                      >
                        {item.current_stock}
                      </span>
                    </td>
                    <td className="py-3 px-4 font-mono text-slate-600 text-xs">{item.reorder_level}</td>
                    <td className="py-3 px-4">
                      {editingItemId === item.id ? (
                        <div className="flex items-center gap-1.5">
                          <input
                            type="number"
                            aria-label={`Requested quantity for ${item.product_name}`}
                            step={allowDecimals ? 'any' : '1'}
                            min={allowDecimals ? '0.001' : '1'}
                            value={editQty}
                            onChange={(e) => setEditQty(e.target.value)}
                            className="w-20 px-2 py-1 rounded bg-white border border-indigo-500 text-slate-900 text-xs font-mono"
                          />
                          <button
                            type="button"
                            disabled={savingItemId === item.id || deletingItemId === item.id}
                            onClick={() => onUpdateQty(item.id)}
                            className="px-2 py-1 rounded bg-indigo-600 text-white text-xs font-semibold disabled:opacity-50"
                          >
                            {savingItemId === item.id ? 'Saving…' : 'Save'}
                          </button>
                          <button
                            type="button"
                            disabled={savingItemId === item.id}
                            onClick={() => setEditingItemId(null)}
                            className="text-xs text-slate-600 hover:text-slate-900 disabled:opacity-50"
                          >
                            Cancel
                          </button>
                        </div>
                      ) : (
                        <div className="flex items-center gap-2">
                          <span className="font-bold text-slate-900 text-sm font-mono">{item.selected_quantity}</span>
                          <button
                            type="button"
                            aria-label={`Edit requested quantity for ${item.product_name}`}
                            onClick={() => {
                              setEditingItemId(item.id)
                              setEditQty(String(item.selected_quantity))
                            }}
                            className="p-1 text-slate-600 hover:text-indigo-700 transition"
                            title="Edit requested quantity"
                          >
                            <Edit2 size={13} />
                          </button>
                        </div>
                      )}
                    </td>
                    <td className="py-3 px-4">
                      {isPartiallyReceived ? (
                        <div>
                          <span className="font-mono text-xs font-bold text-amber-700">
                            {item.received_quantity} received
                          </span>
                          <div className="text-[11px] text-slate-600 font-mono">
                            ({remainingQty} remaining)
                          </div>
                        </div>
                      ) : (
                        <span className="text-xs text-slate-600">—</span>
                      )}
                    </td>
                    <td className="py-3 px-4 font-mono text-xs text-slate-700">
                      {item.unit || capability.default_unit}
                    </td>
                    <td className="py-3 px-4 text-xs text-slate-700">{item.supplier_name}</td>
                    <td className="py-3 px-4">
                      <span
                        className={`px-2 py-0.5 rounded-full text-xs font-semibold ${
                          item.source === 'expired_stock' || item.source === 'expired_and_low'
                            ? 'bg-amber-50 text-amber-700 border border-amber-200'
                            : item.source === 'manual'
                            ? 'bg-purple-50 text-purple-700 border border-purple-200'
                            : 'bg-rose-50 text-rose-700 border border-rose-200'
                        }`}
                      >
                        {item.reason || item.source}
                      </span>
                    </td>
                    <td className="py-3 px-4">
                      <span
                        className={`px-2.5 py-0.5 rounded-full text-[11px] font-semibold uppercase ${
                          item.status === 'received'
                            ? 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                            : item.status === 'partially_received'
                            ? 'bg-amber-50 text-amber-700 border border-amber-200'
                            : item.status === 'ordered'
                            ? 'bg-blue-50 text-blue-700 border border-blue-200'
                            : 'bg-indigo-50 text-indigo-700 border border-indigo-200'
                        }`}
                      >
                        {item.status.replaceAll('_', ' ')}
                      </span>
                    </td>
                    <td className="py-3 px-4 text-right space-x-1.5 whitespace-nowrap">
                      <button
                        type="button"
                        onClick={() => onReceiveSingle(item)}
                        className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-emerald-50 hover:bg-emerald-600 text-emerald-700 hover:text-white border border-emerald-200 text-xs font-medium transition"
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
                        className="p-1.5 rounded-lg text-slate-600 hover:text-rose-700 hover:bg-rose-500/10 transition inline-flex items-center disabled:opacity-50"
                        title="Remove from reorder list (does not delete product)"
                      >
                        <Trash2 size={15} />
                      </button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>

          <div className="p-4 bg-white border-t border-slate-200 flex flex-col sm:flex-row items-center justify-between gap-3">
            <div className="text-xs text-slate-600">
              <span>Selected: <strong>{selectedItemIds.length}</strong> of {items.length} items</span>
              {selectedItemIds.length > 0 && (
                <button
                  type="button"
                  onClick={onClearSelection}
                  className="ml-3 text-indigo-700 hover:underline"
                >
                  Clear Selection
                </button>
              )}
            </div>

            <div className="flex items-center gap-4 text-xs">
              <span className="text-slate-600">Total Estimated Basket Cost:</span>
              <span className="text-base font-bold text-emerald-700 font-mono">
                {formatINR(pendingTotal)}
              </span>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
