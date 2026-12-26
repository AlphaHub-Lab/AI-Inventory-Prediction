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
      backdropClassName="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 overflow-y-auto"
      className="max-w-4xl! bg-white border border-slate-200 rounded-2xl w-full p-6 space-y-5 shadow-2xl my-8"
    >
      <div className="flex items-center justify-between pb-3 border-b border-slate-200">
        <div>
          <h3 id="receive-modal-title" className="text-xl font-bold text-slate-900 flex items-center gap-2">
            <Truck size={22} className="text-emerald-700" />
            <span>Receive Stock into Local Inventory</span>
          </h3>
          <p className="text-xs text-slate-600 mt-1">
            Enter actual delivered quantities (never assumes requested == received). Supports partial delivery and business attributes.
          </p>
        </div>
        <button
          type="button"
          aria-label="Close receive stock modal"
          disabled={submitting}
          onClick={onClose}
          className="text-slate-600 hover:text-slate-900 disabled:opacity-50"
        >
          <X size={20} />
        </button>
      </div>

      {error && (
        <div role="alert" className="p-3 rounded-xl bg-rose-50 border border-rose-200 text-rose-300 text-xs flex items-center gap-2">
          <AlertTriangle size={16} />
          <span>{error}</span>
        </div>
      )}

      <div>
        <label htmlFor="general-receive-note" className="text-xs font-medium text-slate-700 block mb-1">
          Receiving Delivery Reference / Note
        </label>
        <input
          id="general-receive-note"
          type="text"
          value={generalNote}
          onChange={(e) => setGeneralNote(e.target.value)}
          className="w-full px-3 py-2 rounded-xl bg-slate-50 border border-slate-200 text-slate-900 text-sm"
          placeholder="e.g. Shipment delivered via BlueDart Courier, verified by store manager"
        />
      </div>

      <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white max-h-96">
        <table className="w-full text-left text-xs text-slate-700">
          <thead className="bg-slate-50 text-[11px] uppercase text-slate-600 border-b border-slate-200 sticky top-0 z-10">
            <tr>
              <th className="py-2.5 px-3">Product</th>
              <th className="py-2.5 px-3">Requested</th>
              <th className="py-2.5 px-3">Received Qty</th>
              <th className="py-2.5 px-3">Delivery Status</th>
              {supportsBatch && <th className="py-2.5 px-3">Batch / Lot #</th>}
              {supportsSerial && <th className="py-2.5 px-3">Serial Number</th>}
              {supportsExpiry && <th className="py-2.5 px-3">Expiry Date</th>}
              <th className="py-2.5 px-3">Cost Price (₹)</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-200">
            {items.map((item, idx) => {
              const parsedQty = Number(item.received_quantity)
              const enteredQty = Number.isFinite(parsedQty) && parsedQty > 0 ? parsedQty : 0
              const isPartial = item.already_received + enteredQty < item.requested_quantity
              const remaining = Math.max(item.requested_quantity - (item.already_received + enteredQty), 0)

              return (
                <tr key={item.reorder_id ?? `${item.product_id}-${idx}`} className="hover:bg-slate-50">
                  <td className="py-2.5 px-3">
                    <div className="font-semibold text-slate-900 text-xs">{item.product_name}</div>
                    <div className="text-[11px] text-slate-600 font-mono flex items-center gap-1.5">
                      <span>{item.sku}</span>
                      {item.size && <span className="text-purple-700">({item.color} {item.size})</span>}
                    </div>
                  </td>
                  <td className="py-2.5 px-3 font-mono text-slate-700">
                    {item.requested_quantity} {item.unit}
                    {item.already_received > 0 && (
                      <div className="text-[10px] text-slate-600">({item.already_received} prev)</div>
                    )}
                  </td>
                  <td className="py-2.5 px-3">
                    <input
                      type="number"
                      aria-label={`Received quantity for ${item.product_name}`}
                      step={allowDecimals ? 'any' : '1'}
                      min={allowDecimals ? '0.001' : '1'}
                      value={item.received_quantity}
                      onChange={(e) => {
                        const val = e.target.value
                        setItems((prev) => prev.map((it, i) => (i === idx ? { ...it, received_quantity: val } : it)))
                      }}
                      className="w-20 px-2 py-1 rounded bg-white border border-indigo-500 text-slate-900 font-mono text-xs font-bold"
                    />
                  </td>
                  <td className="py-2.5 px-3">
                    {isPartial ? (
                      <span className="px-2 py-0.5 rounded text-[10px] font-semibold bg-amber-50 text-amber-400 border border-amber-200">
                        Partial ({Number(remaining.toFixed(3))} remaining)
                      </span>
                    ) : (
                      <span className="px-2 py-0.5 rounded text-[10px] font-semibold bg-emerald-50 text-emerald-400 border border-emerald-200">
                        Full Delivery
                      </span>
                    )}
                  </td>
                  {supportsBatch && (
                    <td className="py-2.5 px-3">
                      <input
                        type="text"
                        aria-label={`Batch number for ${item.product_name}`}
                        value={item.batch_number}
                        onChange={(e) => {
                          const val = e.target.value
                          setItems((prev) => prev.map((it, i) => (i === idx ? { ...it, batch_number: val } : it)))
                        }}
                        className="w-28 px-2 py-1 rounded bg-white border border-slate-200 text-slate-900 font-mono text-xs"
                        placeholder="LOT-XXX"
                      />
                    </td>
                  )}
                  {supportsSerial && (
                    <td className="py-2.5 px-3">
                      <input
                        type="text"
                        aria-label={`Serial number for ${item.product_name}`}
                        value={item.serial_number}
                        onChange={(e) => {
                          const val = e.target.value
                          setItems((prev) => prev.map((it, i) => (i === idx ? { ...it, serial_number: val } : it)))
                        }}
                        className="w-28 px-2 py-1 rounded bg-white border border-slate-200 text-slate-900 font-mono text-xs"
                        placeholder="SN-12345"
                      />
                    </td>
                  )}
                  {supportsExpiry && (
                    <td className="py-2.5 px-3">
                      <input
                        type="date"
                        aria-label={`Expiry date for ${item.product_name}`}
                        value={item.expiry_date}
                        onChange={(e) => {
                          const val = e.target.value
                          setItems((prev) => prev.map((it, i) => (i === idx ? { ...it, expiry_date: val } : it)))
                        }}
                        className="w-32 px-2 py-1 rounded bg-white border border-slate-200 text-slate-900 text-xs"
                      />
                    </td>
                  )}
                  <td className="py-2.5 px-3">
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
                      className="w-20 px-2 py-1 rounded bg-white border border-slate-200 text-slate-900 font-mono text-xs"
                    />
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>

      <div className="pt-3 border-t border-slate-200 flex flex-col sm:flex-row items-center justify-between gap-3">
        <div className="text-xs text-slate-600">
          Total Products: <strong className="text-slate-900">{items.length}</strong> | Total Units to Add:{' '}
          <strong className="text-emerald-700 font-mono">{totalUnits}</strong>
        </div>
        <div className="flex gap-2">
          <button
            type="button"
            disabled={submitting}
            onClick={onClose}
            className="px-4 py-2 rounded-xl bg-slate-50 hover:bg-slate-100 text-slate-700 text-sm font-medium transition disabled:opacity-50"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={onConfirm}
            disabled={submitting || items.length === 0}
            className="px-5 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white font-semibold text-sm transition shadow-lg shadow-emerald-600/20 flex items-center gap-2"
          >
            {submitting ? <RefreshCw size={16} className="animate-spin" /> : <CheckCircle2 size={16} />}
            <span>Confirm Receipt &amp; Update Stock</span>
          </button>
        </div>
      </div>
    </Modal>
  )
}
