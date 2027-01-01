import { Barcode, CheckCircle2, Plus } from 'lucide-react'
import { safeDateLabel } from '../../lib/format'
import type { ReorderItem } from '../../types'
import type { StoreCapabilityFlags } from './types'

interface LowStockTabProps {
  items: ReorderItem[]
  flags: StoreCapabilityFlags
  busyItem: number | null
  onAddToReorder: (item: ReorderItem, qty?: number, reason?: string) => void
}

export default function LowStockTab({
  items,
  flags,
  busyItem,
  onAddToReorder
}: LowStockTabProps) {
  const { capability, isClothing } = flags

  return (
    <section className="panel table-panel" role="tabpanel" id="panel-low-stock" aria-labelledby="tab-low-stock">
      <div className="table-toolbar">
        <div>
          <strong className="text-[14px] text-[#17382e] block">Products Below Reorder Threshold</strong>
          <small className="text-[12px] text-[#52645c]">Below 20% of reorder threshold</small>
        </div>
        <span>{items.length} {items.length === 1 ? 'item' : 'items'}</span>
      </div>

      {items.length === 0 ? (
        <div className="empty-state">
          <CheckCircle2 size={36} className="mx-auto text-[#147252] mb-2 opacity-80" />
          <p className="font-semibold text-[#17382e] m-0">All product stock levels are healthy.</p>
          <p className="text-[13px] mt-1 mb-0">No products are currently below 20% of their reorder threshold.</p>
        </div>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Product Details</th>
                <th>Current Stock</th>
                <th>Reorder Level</th>
                <th>Unit</th>
                <th>Last Order</th>
                <th>Supplier</th>
                <th>Suggested Reorder</th>
                <th className="text-right">Action</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <tr key={item.product_id}>
                  <td>
                    <strong>{item.product_name}</strong>
                    <small className="sku-cell flex flex-wrap items-center gap-2">
                      <span>{item.sku}</span>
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
                    </small>
                  </td>
                  <td>
                    <span className="badge low">
                      {item.current_stock}/{item.reorder_level}
                    </span>
                  </td>
                  <td className="font-mono">{item.reorder_level}</td>
                  <td className="font-mono text-[12px]">{item.unit || capability.default_unit}</td>
                  <td>
                    {item.last_order_quantity != null && item.last_order_quantity > 0 ? (
                      <div>
                        <strong>{item.last_order_quantity} {item.unit || 'units'}</strong>
                        <small>{item.last_order_date ? safeDateLabel(item.last_order_date) : 'Past order'}</small>
                      </div>
                    ) : (
                      <span className="text-[#62736b]">—</span>
                    )}
                  </td>
                  <td>{item.supplier_name || 'Unassigned'}</td>
                  <td>
                    <strong className="text-[#147252]">
                      {item.suggested_quantity} {item.unit || 'units'}
                    </strong>
                  </td>
                  <td className="text-right">
                    <button
                      type="button"
                      onClick={() => onAddToReorder(item, item.suggested_quantity, `Low stock: ${item.current_stock} remaining`)}
                      disabled={busyItem === item.product_id}
                      className="btn-sm btn-action disabled:opacity-50"
                    >
                      <Plus size={14} />
                      <span>{busyItem === item.product_id ? 'Adding…' : 'Add to Reorder'}</span>
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
