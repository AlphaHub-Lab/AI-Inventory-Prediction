import { Barcode, Calendar, CheckCircle2, Clock, Plus } from 'lucide-react'
import { safeDateLabel } from '../../lib/format'
import type { ReorderItem } from '../../types'

interface ExpiredStockTabProps {
  items: ReorderItem[]
  busyItem: number | null
  onAddToReorder: (item: ReorderItem, qty?: number, reason?: string) => void
}

export function ExpiredStockTab({ items, busyItem, onAddToReorder }: ExpiredStockTabProps) {
  return (
    <section className="panel table-panel" role="tabpanel" id="panel-expired-stock" aria-labelledby="tab-expired-stock">
      <div className="table-toolbar">
        <div>
          <strong className="text-[14px] text-[#17382e] inline-flex items-center gap-2">
            <Clock size={16} className="text-[#8a560b]" />
            <span>Expired Stock Batches Requiring Reorder</span>
          </strong>
          <small className="text-[12px] text-[#52645c]">
            Inventory batches where Expiry Date is on or before today. Reorders replacement stock without deleting existing records.
          </small>
        </div>
        <span>{items.length} {items.length === 1 ? 'item' : 'items'}</span>
      </div>

      {items.length === 0 ? (
        <div className="empty-state">
          <CheckCircle2 size={36} className="mx-auto text-[#147252] mb-2 opacity-80" />
          <p className="font-semibold text-[#17382e] m-0">No expired stock detected in store batches.</p>
          <p className="text-[13px] mt-1 mb-0">All current inventory batches are active and within safe shelf life dates.</p>
        </div>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Product Details</th>
                <th>Expired Units</th>
                <th>Earliest Expiry</th>
                <th>Expired Batches</th>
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
                    </small>
                  </td>
                  <td>
                    <span className="badge expired">
                      {item.expired_quantity || 0} {item.unit || 'units'} expired
                    </span>
                  </td>
                  <td className="font-mono text-[12px] danger-text">
                    {item.earliest_expiry ? safeDateLabel(item.earliest_expiry) : 'Expired'}
                  </td>
                  <td className="font-mono">{item.expired_batches_count || 1} batch(es)</td>
                  <td>{item.supplier_name || 'Unassigned'}</td>
                  <td>
                    <strong className="text-[#147252]">
                      {item.suggested_quantity} {item.unit || 'units'}
                    </strong>
                  </td>
                  <td className="text-right">
                    <button
                      type="button"
                      onClick={() => onAddToReorder(item, item.suggested_quantity, `Expired stock replacement: ${item.expired_quantity || 0} ${item.unit || 'units'}`)}
                      disabled={busyItem === item.product_id}
                      className="btn-sm btn-action disabled:opacity-50"
                    >
                      <Plus size={14} />
                      <span>{busyItem === item.product_id ? 'Adding…' : 'Reorder Replacement'}</span>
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

interface ExpiringSoonTabProps {
  items: ReorderItem[]
  warningDays: number
  busyItem: number | null
  onAddToReorder: (item: ReorderItem, qty?: number, reason?: string) => void
}

export function ExpiringSoonTab({ items, warningDays, busyItem, onAddToReorder }: ExpiringSoonTabProps) {
  return (
    <section className="panel table-panel" role="tabpanel" id="panel-expiring-soon" aria-labelledby="tab-expiring-soon">
      <div className="table-toolbar">
        <div>
          <strong className="text-[14px] text-[#17382e] inline-flex items-center gap-2">
            <Calendar size={16} className="text-[#8a560b]" />
            <span>Expiring Soon Products (Next {warningDays} Days)</span>
          </strong>
          <small className="text-[12px] text-[#52645c]">
            Proactive warning window helps you replenish before stock expires on the shelf.
          </small>
        </div>
        <span>{items.length} {items.length === 1 ? 'item' : 'items'}</span>
      </div>

      {items.length === 0 ? (
        <div className="empty-state">
          <CheckCircle2 size={36} className="mx-auto text-[#147252] mb-2 opacity-80" />
          <p className="font-semibold text-[#17382e] m-0">No batches expiring within {warningDays} days.</p>
          <p className="text-[13px] mt-1 mb-0">Inventory freshness is well within normal thresholds.</p>
        </div>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Product Details</th>
                <th>Expiring Qty</th>
                <th>Expiry Date</th>
                <th>Current Stock</th>
                <th>Supplier</th>
                <th className="text-right">Action</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => {
                const formattedExpiry = safeDateLabel(item.earliest_expiry)
                return (
                  <tr key={item.product_id}>
                    <td>
                      <strong>{item.product_name}</strong>
                      <small className="sku-cell">{item.sku}</small>
                    </td>
                    <td>
                      <span className="badge medium">
                        {item.expiring_quantity || 0} {item.unit || 'units'}
                      </span>
                    </td>
                    <td className="font-mono text-[12px] text-[#8a560b]">
                      {formattedExpiry}
                    </td>
                    <td className="font-mono">{item.current_stock}</td>
                    <td>{item.supplier_name || 'Unassigned'}</td>
                    <td className="text-right">
                      <button
                        type="button"
                        onClick={() => onAddToReorder(
                          item,
                          item.suggested_quantity,
                          formattedExpiry !== '—' ? `Expiring soon (${formattedExpiry})` : 'Expiring soon warning'
                        )}
                        disabled={busyItem === item.product_id}
                        className="btn-sm btn-action disabled:opacity-50"
                      >
                        <Plus size={14} />
                        <span>{busyItem === item.product_id ? 'Adding…' : 'Reorder Proactively'}</span>
                      </button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
