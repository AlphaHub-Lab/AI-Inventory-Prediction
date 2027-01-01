import { AlertTriangle, CheckCircle2, RefreshCw, Truck, X } from 'lucide-react'
import Modal from '../Modal'
import type { ReceiveModalItem, StoreCapabilityFlags } from './types'

interface ReceiveModalProps {
  open: boolean
  items: ReceiveModalItem[]
  setItems: React.Dispatch<React.SetStateAction<ReceiveModalItem[]>>
  generalNote: string
  setGeneralNote: (val: string) => void
  error: string | null
  submitting: boolean
  flags: StoreCapabilityFlags
  onClose: () => void
  onConfirm: () => void
}

export default function ReceiveModal({
  open,
  items,
  setItems,
  generalNote,
  setGeneralNote,
  error,
  submitting,
  flags,
  onClose,
  onConfirm
}: ReceiveModalProps) {
  const { supportsBatch, supportsSerial, supportsExpiry, allowDecimals } = flags

  const totalUnits = Number(
    items
      .reduce((acc, curr) => {
        const q = Number(curr.received_quantity)
        return acc + (Number.isFinite(q) && q > 0 ? q : 0)
      }, 0)
      .toFixed(3)
  )

  return (
    <Modal
      open={open}
      onClose={() => {
        if (!submitting) onClose()
      }}
      closeOnBackdrop={!submitting}
      titleId="receive-modal-title"
      backdropClassName="modal-backdrop"
      className="max-w-5xl! w-full space-y-4"
    >
      <div className="modal-header mb-0 pb-3 border-b border-[#e5ece8]">
        <div>
          <p className="eyebrow m-0">STOCK RECEIVING</p>
          <h2 id="receive-modal-title" className="flex items-center gap-2 mt-1">
            <Truck size={20} className="text-[#0f766e]" />
            <span>Receive Stock into Local Inventory</span>
          </h2>
          <p className="text-[12px] text-[#52645c] m-0 mt-1">
            Enter actual delivered quantities. Supports partial delivery, batch tracking, and optional expiry dates.
          </p>
        </div>
        <button
          type="button"
          className="icon-button"
          aria-label="Close receive stock modal"
          disabled={submitting}
          onClick={onClose}
        >
          <X size={18} />
        </button>
      </div>

      {error && (
        <div
          role="alert"
          className="error-state flex items-center gap-2 text-left text-[12px]"
          style={{ padding: '10px 14px', border: '1px solid #f2c6c2' }}
        >
          <AlertTriangle size={16} className="shrink-0" />
          <span>{error}</span>
        </div>
      )}

      <div className="form-grid" style={{ gridTemplateColumns: '1fr', margin: 0 }}>
        <label htmlFor="general-receive-note">
          Receiving Delivery Reference / Note
          <input
            id="general-receive-note"
            type="text"
            value={generalNote}
            onChange={(e) => setGeneralNote(e.target.value)}
            placeholder="e.g. Shipment delivered via courier, verified by store manager"
          />
        </label>
      </div>

      <div className="table-wrap border border-[#e3e9e5] rounded-[10px] max-h-96">
        <table>
          <thead className="sticky top-0 z-10">
            <tr>
              <th>Product</th>
              <th>Requested</th>
              <th>Received Qty</th>
              <th>Delivery Status</th>
              {supportsBatch && <th>Batch / Lot #</th>}
              {supportsSerial && <th>Serial Number</th>}
              {supportsExpiry && <th>Expiry Date (optional)</th>}
              <th>Cost Price (₹)</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item, idx) => {
              const remainingToReceive = Math.max(
                Number(((item.requested_quantity || 0) - (item.already_received || 0)).toFixed(3)),
                0
              )
              const parsedQty = Number(item.received_quantity)
              const enteredQty = Number.isFinite(parsedQty) && parsedQty > 0 ? parsedQty : 0
              const exceedsRemaining = remainingToReceive > 0 && enteredQty > remainingToReceive + 1e-9
              const isPartial = item.already_received + enteredQty < item.requested_quantity
              const remainingAfter = Math.max(item.requested_quantity - (item.already_received + enteredQty), 0)

              return (
                <tr key={item.reorder_id ?? `${item.product_id}-${idx}`}>
                  <td>
                    <strong>{item.product_name}</strong>
                    <small className="sku-cell">
                      {item.sku}
                      {item.size ? ` · ${item.color || ''} ${item.size}` : ''}
                    </small>
                  </td>
                  <td className="font-mono text-[#52645c]">
                    {item.requested_quantity} {item.unit}
                    {item.already_received > 0 && (
                      <small>({item.already_received} prev)</small>
                    )}
                  </td>
                  <td>
                    <input
                      type="number"
                      aria-label={`Received quantity for ${item.product_name}`}
                      step={allowDecimals ? 'any' : '1'}
                      min={allowDecimals ? '0.001' : '1'}
                      max={remainingToReceive > 0 ? remainingToReceive : undefined}
                      value={item.received_quantity}
                      onChange={(e) => {
                        const val = e.target.value
                        setItems((prev) => prev.map((it, i) => (i === idx ? { ...it, received_quantity: val } : it)))
                      }}
                      className={`w-24 min-h-[32px] px-2 rounded-[6px] bg-white border font-mono text-[12px] font-semibold text-[#18352d] ${
                        exceedsRemaining ? 'border-[#b84737]' : 'border-[#0f766e]'
                      }`}
                    />
                    <small
                      className="font-mono block mt-1"
                      style={{ color: exceedsRemaining ? '#b84737' : '#52645c' }}
                    >
                      {remainingToReceive > 0
                        ? `Max: ${remainingToReceive} ${item.unit}`
                        : `0 ${item.unit} remaining`}
                    </small>
                  </td>
                  <td>
                    {exceedsRemaining ? (
                      <span className="badge low">Exceeds remaining</span>
                    ) : isPartial ? (
                      <span className="badge medium">
                        Partial ({Number(remainingAfter.toFixed(3))} left)
                      </span>
                    ) : (
                      <span className="badge active">Full Delivery</span>
                    )}
                  </td>
                  {supportsBatch && (
                    <td>
                      <input
                        type="text"
                        aria-label={`Batch number for ${item.product_name}`}
                        value={item.batch_number}
                        onChange={(e) => {
                          const val = e.target.value
                          setItems((prev) => prev.map((it, i) => (i === idx ? { ...it, batch_number: val } : it)))
                        }}
                        className="w-28 min-h-[32px] px-2 rounded-[6px] bg-white border border-[#d9e3de] text-[#18352d] font-mono text-[12px]"
                        placeholder="LOT-XXX"
                      />
                    </td>
                  )}
                  {supportsSerial && (
                    <td>
                      <input
                        type="text"
                        aria-label={`Serial number for ${item.product_name}`}
                        value={item.serial_number}
                        onChange={(e) => {
                          const val = e.target.value
                          setItems((prev) => prev.map((it, i) => (i === idx ? { ...it, serial_number: val } : it)))
                        }}
                        className="w-28 min-h-[32px] px-2 rounded-[6px] bg-white border border-[#d9e3de] text-[#18352d] font-mono text-[12px]"
                        placeholder="SN-12345"
                      />
                    </td>
                  )}
                  {supportsExpiry && (
                    <td>
                      <input
                        type="date"
                        aria-label={`Expiry date (optional) for ${item.product_name}`}
                        value={item.expiry_date}
                        onChange={(e) => {
                          const val = e.target.value
                          setItems((prev) => prev.map((it, i) => (i === idx ? { ...it, expiry_date: val } : it)))
                        }}
                        className="w-36 min-h-[32px] px-2 rounded-[6px] bg-white border border-[#d9e3de] text-[#18352d] text-[12px]"
                      />
                    </td>
                  )}
                  <td>
                    <input
                      type="number"
                      aria-label={`Cost price for ${item.product_name}`}
                      min="0"
                      step="0.01"
                      value={item.purchase_price}
                      onChange={(e) => {
                        const val = e.target.value
                        setItems((prev) => prev.map((it, i) => (i === idx ? { ...it, purchase_price: val } : it)))
                      }}
                      className="w-24 min-h-[32px] px-2 rounded-[6px] bg-white border border-[#d9e3de] text-[#18352d] font-mono text-[12px]"
                    />
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>

      <div className="pt-3 border-t border-[#e5ece8] flex flex-col sm:flex-row items-center justify-between gap-3">
        <div className="text-[12px] text-[#52645c]">
          Total Products: <strong className="text-[#17382e]">{items.length}</strong> | Total Units to Add:{' '}
          <strong className="text-[#147252] font-mono">{totalUnits}</strong>
        </div>
        <div className="flex gap-2">
          <button
            type="button"
            disabled={submitting}
            onClick={onClose}
            className="secondary-button"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={onConfirm}
            disabled={submitting || items.length === 0}
            className="primary-button"
          >
            {submitting ? <RefreshCw size={15} className="animate-spin" /> : <CheckCircle2 size={15} />}
            <span>Confirm Receipt &amp; Update Stock</span>
          </button>
        </div>
      </div>
    </Modal>
  )
}
