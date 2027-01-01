import { handleTabNavigation } from '../../lib/tabNavigation'
import { type FormEvent, useEffect, useRef, useState } from 'react'
import { AlertCircle, Search, X } from 'lucide-react'
import { api } from '../../lib/api'
import { formatINR } from '../../lib/format'
import Modal from '../Modal'
import type {
  CatalogSearchItem,
  DuplicatePromptData,
  StoreCapabilityFlags
} from './types'

interface ManualAddModalProps {
  open: boolean
  flags: StoreCapabilityFlags
  onClose: () => void
  onAdded: (message: string) => Promise<void> | void
  onError: (message: string) => void
}

export default function ManualAddModal({
  open,
  flags,
  onClose,
  onAdded,
  onError: notifyError
}: ManualAddModalProps) {
  const [modalError, setModalError] = useState('')
  function onError(message: string) {
    setModalError(message)
    if (!message) notifyError('')
  }

  const { capability, isClothing, allowDecimals } = flags
  const [manualEntryMode, setManualEntryMode] = useState<'catalog' | 'new'>('catalog')
  const [searchQuery, setSearchQuery] = useState('')
  const [searchResults, setSearchResults] = useState<CatalogSearchItem[]>([])
  const [searchError, setSearchError] = useState('')
  const [searchingCatalog, setSearchingCatalog] = useState(false)
  const [selectedProduct, setSelectedProduct] = useState<CatalogSearchItem | null>(null)
  const [manualAddQty, setManualAddQty] = useState<string>('10')
  const [manualAddReason, setManualAddReason] = useState<string>('Manual replenishment order')
  const [duplicatePrompt, setDuplicatePrompt] = useState<DuplicatePromptData | null>(null)
  const [manualAdding, setManualAdding] = useState(false)
  const searchTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const searchAbortRef = useRef<AbortController | null>(null)
  const searchSeqRef = useRef(0)

  useEffect(() => {
    if (searchTimerRef.current) clearTimeout(searchTimerRef.current)
    searchAbortRef.current?.abort()
    searchSeqRef.current += 1
    setModalError('')
    setSearchError('')
    setSearchingCatalog(false)
    setSelectedProduct(null)
    setDuplicatePrompt(null)
    setSearchQuery('')
    setSearchResults([])
    setManualEntryMode('catalog')
    setManualAddQty('10')
    setManualAddReason('Manual replenishment order')
  }, [open])

  useEffect(() => {
    return () => {
      if (searchTimerRef.current) clearTimeout(searchTimerRef.current)
      searchAbortRef.current?.abort()
    }
  }, [])

  function searchCatalog(query: string) {
    setSearchQuery(query)
    if (searchTimerRef.current) clearTimeout(searchTimerRef.current)
    searchAbortRef.current?.abort()
    const seq = ++searchSeqRef.current
    setSearchError('')
    if (query.trim().length < 1) {
      setSearchResults([])
      setSearchingCatalog(false)
      return
    }
    setSearchingCatalog(true)
    searchTimerRef.current = setTimeout(async () => {
      const controller = new AbortController()
      searchAbortRef.current = controller
      try {
        const results = await api<CatalogSearchItem[]>(
          `/api/reorders/catalog-search?q=${encodeURIComponent(query.trim())}`,
          { signal: controller.signal }
        )
        if (seq !== searchSeqRef.current || controller.signal.aborted) return
        setSearchResults(results)
      } catch (err) {
        if (seq !== searchSeqRef.current || controller.signal.aborted) return
        setSearchResults([])
        setSearchError(err instanceof Error ? err.message : 'Could not search inventory.')
      } finally {
        if (seq === searchSeqRef.current && !controller.signal.aborted) setSearchingCatalog(false)
      }
    }, 250)
  }

  async function handleManualAddSubmit(mode: 'prompt' | 'increase' | 'replace' = 'prompt') {
    if (manualAdding) return
    if (!selectedProduct && !duplicatePrompt) return
    const prodId = selectedProduct?.product_id || duplicatePrompt?.product_id
    const prodName = selectedProduct?.product_name || duplicatePrompt?.product_name
    const qty = duplicatePrompt ? duplicatePrompt.new_quantity : Number(manualAddQty)
    const reason = duplicatePrompt ? duplicatePrompt.reason : manualAddReason

    if (!Number.isFinite(qty) || qty <= 0) {
      onError('Enter a valid quantity greater than zero before adding.')
      return
    }
    if (!allowDecimals && !Number.isInteger(qty)) {
      onError('Enter a whole-number quantity because this store tracks integer units.')
      return
    }

    setManualAdding(true)
    try {
      const res = await api<{
        duplicate?: boolean
        existing_reorder_id?: number
        current_requested_quantity?: number
        already_received_quantity?: number
        status?: string
        message?: string
        reorder_id?: number
      }>('/api/reorders/item', {
        method: 'POST',
        body: JSON.stringify({
          product_id: prodId,
          supplier_id: selectedProduct?.supplier_id,
          suggested_quantity: qty,
          selected_quantity: qty,
          source: 'manual',
          reason: reason || 'Manual store addition',
          mode
        })
      })

      if (res.duplicate && res.existing_reorder_id) {
        setDuplicatePrompt({
          product_id: prodId!,
          product_name: prodName!,
          existing_reorder_id: res.existing_reorder_id,
          current_requested_quantity: res.current_requested_quantity || 0,
          already_received_quantity: res.already_received_quantity || 0,
          status: res.status || 'pending',
          new_quantity: qty,
          reason
        })
        return
      }

      if (searchTimerRef.current) clearTimeout(searchTimerRef.current)
      searchSeqRef.current += 1
      setSelectedProduct(null)
      setDuplicatePrompt(null)
      setSearchQuery('')
      setSearchResults([])
      onClose()
      await onAdded(res.message || `Added "${prodName}" to reorder basket!`)
    } catch (err) {
      onError(err instanceof Error ? err.message : 'Failed to add product')
    } finally {
      setManualAdding(false)
    }
  }

  async function handleAddUnlistedProduct(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (manualAdding) return
    const form = new FormData(event.currentTarget)
    const productName = String(form.get('product_name') || '').trim()
    const quantity = Number(form.get('quantity'))
    const purchasePriceRaw = String(form.get('purchase_price') || '').trim()
    const purchasePrice = purchasePriceRaw === '' ? 0 : Number(purchasePriceRaw)
    const sellingPriceRaw = String(form.get('selling_price') || '').trim()
    const sellingPrice = sellingPriceRaw === '' ? null : Number(sellingPriceRaw)

    if (!Number.isFinite(quantity) || quantity <= 0) {
      onError('Enter a valid quantity greater than zero.')
      return
    }
    if (!allowDecimals && !Number.isInteger(quantity)) {
      onError('Enter a whole-number quantity because this store tracks integer units.')
      return
    }
    if (!Number.isFinite(purchasePrice) || purchasePrice < 0) {
      onError('Purchase price must be zero or greater.')
      return
    }
    if (sellingPrice !== null && (!Number.isFinite(sellingPrice) || sellingPrice < 0)) {
      onError('Selling price must be zero or greater.')
      return
    }

    setManualAdding(true)
    try {
      const payload: Record<string, unknown> = {
        product_name: productName,
        product_unit: String(form.get('unit') || capability.default_unit),
        product_category: String(form.get('category') || '').trim() || null,
        product_size: String(form.get('size') || '').trim() || null,
        product_color: String(form.get('color') || '').trim() || null,
        product_style: String(form.get('style') || '').trim() || null,
        supplier_name: String(form.get('supplier_name') || '').trim() || null,
        purchase_price: purchasePrice,
        suggested_quantity: quantity,
        selected_quantity: quantity,
        source: 'manual',
        reason: String(form.get('reason') || 'Manual replenishment order').trim(),
        notes: 'Item added directly from the reorder page'
      }
      if (sellingPrice !== null && sellingPrice > 0) {
        payload.selling_price = sellingPrice
      }

      const response = await api<{ message?: string }>('/api/reorders/item', {
        method: 'POST',
        body: JSON.stringify(payload)
      })
      setSearchQuery('')
      setSearchResults([])
      onClose()
      await onAdded(response.message || `Added “${productName}” to the reorder basket.`)
    } catch (err) {
      onError(err instanceof Error ? err.message : 'Could not add this product to the reorder basket.')
    } finally {
      setManualAdding(false)
    }
  }

  return (
    <Modal
      open={open}
      error={modalError}
      onClose={() => {
        if (!manualAdding) onClose()
      }}
      closeOnBackdrop={!manualAdding}
      titleId="manual-reorder-heading"
      backdropClassName="modal-backdrop"
      className="max-w-2xl! w-full space-y-4"
    >
      <div className="modal-header mb-0 pb-3 border-b border-[#e5ece8]">
        <div>
          <p className="eyebrow m-0">MANUAL REPLENISHMENT</p>
          <h2 id="manual-reorder-heading" className="mt-1">Add to Reorder Basket</h2>
          <p className="text-[12px] text-[#52645c] m-0 mt-1">Choose a catalog item or enter something new to order.</p>
        </div>
        <button
          type="button"
          className="icon-button"
          aria-label="Close add item modal"
          disabled={manualAdding}
          onClick={onClose}
        >
          <X size={18} />
        </button>
      </div>

      <div className="studio-tabs px-0" role="tablist" onKeyDown={handleTabNavigation} aria-label="Choose reorder item source">
        <button
          type="button"
          role="tab"
          aria-selected={manualEntryMode === 'catalog'}
          onClick={() => {
            setManualEntryMode('catalog')
            setDuplicatePrompt(null)
          }}
          className={`studio-tab ${manualEntryMode === 'catalog' ? 'active' : ''}`}
        >
          From inventory
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={manualEntryMode === 'new'}
          onClick={() => {
            setManualEntryMode('new')
            setSelectedProduct(null)
            setDuplicatePrompt(null)
          }}
          className={`studio-tab ${manualEntryMode === 'new' ? 'active' : ''}`}
        >
          New product
        </button>
      </div>

      {duplicatePrompt && manualEntryMode === 'catalog' && (
        <div
          className="p-4 rounded-[10px] space-y-3"
          style={{ background: '#fff7e4', border: '1px solid #f0dcaa', color: '#8a560b' }}
        >
          <div className="flex items-start gap-2">
            <AlertCircle size={18} className="shrink-0 mt-0.5" />
            <div>
              <strong>Already in the active reorder list</strong>
              <p className="text-[13px] mt-1 mb-0">
                {duplicatePrompt.product_name} is pending with quantity {duplicatePrompt.current_requested_quantity}.
              </p>
            </div>
          </div>
          <div className="flex flex-wrap gap-2 pt-2 border-t border-[#f0dcaa]">
            <button type="button" disabled={manualAdding} onClick={() => void handleManualAddSubmit('increase')} className="primary-button">
              Increase by {duplicatePrompt.new_quantity}
            </button>
            <button type="button" disabled={manualAdding} onClick={() => void handleManualAddSubmit('replace')} className="secondary-button">
              Set to {duplicatePrompt.new_quantity}
            </button>
            <button type="button" disabled={manualAdding} onClick={() => setDuplicatePrompt(null)} className="secondary-button">
              Cancel
            </button>
          </div>
        </div>
      )}

      {manualEntryMode === 'catalog' && !duplicatePrompt && (
        <div className="space-y-4" role="tabpanel" aria-label="Add from inventory">
          <label className="text-[12px] font-semibold text-[#4e6059] grid gap-1.5">
            Search inventory (name, SKU, barcode, or variant)
            <div className="search w-full">
              <Search size={15} />
              <input
                type="search"
                style={{ width: '100%', minHeight: 38 }}
                placeholder={`e.g. ${isClothing ? 'T-Shirt, Black M…' : 'Flour, Paracetamol, Pen…'}`}
                value={searchQuery}
                onChange={(event) => searchCatalog(event.target.value)}
              />
            </div>
          </label>
          {searchingCatalog && <div className="text-[13px] subtle-text py-2">Searching inventory…</div>}
          {searchError && (
            <div
              role="alert"
              className="error-state text-left text-[12px]"
              style={{ padding: '10px 12px', border: '1px solid #f2c6c2' }}
            >
              {searchError}
            </div>
          )}
          {!searchingCatalog && !searchError && searchQuery.trim().length > 0 && !selectedProduct && searchResults.length === 0 && (
            <div className="text-[13px] subtle-text py-2">No matching inventory items found.</div>
          )}
          {searchResults.length > 0 && !selectedProduct && (
            <div className="max-h-56 overflow-y-auto rounded-[10px] border border-[#e3e9e5] divide-y divide-[#edf1ee]">
              {searchResults.map((item) => (
                <button
                  type="button"
                  key={item.product_id}
                  onClick={() => {
                    setSelectedProduct(item)
                    const target = item.target_stock && item.target_stock > 0 ? item.target_stock : item.reorder_level * 2
                    setManualAddQty(String(Math.max(target - item.current_stock, 1)))
                  }}
                  className="w-full p-3 text-left hover:bg-[#f0f8f4] flex items-center justify-between gap-3 transition"
                >
                  <span>
                    <strong className="block text-[#17382e]">
                      {item.product_name}
                      {isClothing && (item.color || item.size) ? ` · ${item.color || ''} ${item.size || ''}` : ''}
                    </strong>
                    <small className="subtle-text sku-cell">
                      {item.sku}
                      {item.barcode ? ` · ${item.barcode}` : ''}
                    </small>
                  </span>
                  <span className="text-right text-[12px] text-[#18352d]">
                    Stock {item.current_stock} {item.unit}
                    <small className="block subtle-text">Cost {formatINR(item.purchase_price)}</small>
                  </span>
                </button>
              ))}
            </div>
          )}
          {selectedProduct && (
            <div className="panel space-y-3" style={{ background: '#f8fbf9' }}>
              <div>
                <strong className="text-[#17382e]">{selectedProduct.product_name}</strong>
                <p className="text-[12px] subtle-text m-0 mt-0.5">
                  Current stock {selectedProduct.current_stock}/{selectedProduct.reorder_level} {selectedProduct.unit || 'units'}
                </p>
              </div>
              <div className="form-grid grid-cols-1 sm:grid-cols-2" style={{ margin: 0 }}>
                <label>
                  Requested quantity
                  <input
                    type="number"
                    step={allowDecimals ? 'any' : '1'}
                    min={allowDecimals ? '0.001' : '1'}
                    value={manualAddQty}
                    onChange={(event) => setManualAddQty(event.target.value)}
                  />
                </label>
                <label>
                  Reason / notes
                  <input
                    value={manualAddReason}
                    onChange={(event) => setManualAddReason(event.target.value)}
                    placeholder="e.g. Expected demand"
                  />
                </label>
              </div>
              <div className="flex justify-end gap-2 pt-2 border-t border-[#e5ece8]">
                <button type="button" className="secondary-button" onClick={() => setSelectedProduct(null)}>
                  Change item
                </button>
                <button
                  type="button"
                  disabled={manualAdding}
                  className="primary-button"
                  onClick={() => void handleManualAddSubmit('prompt')}
                >
                  {manualAdding ? 'Adding…' : 'Add to Reorder Basket'}
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {manualEntryMode === 'new' && (
        <form onSubmit={handleAddUnlistedProduct} className="space-y-4" role="tabpanel" aria-label="Add new product">
          <p className="text-[12px] subtle-text m-0">
            This creates a zero-stock local catalog entry and adds the requested quantity to the reorder basket. Stock is added when delivery is received.
          </p>
          <div className="form-grid grid-cols-1 sm:grid-cols-2" style={{ margin: 0 }}>
            <label>
              Product name
              <input name="product_name" minLength={2} maxLength={180} required placeholder="Enter any item to order" />
            </label>
            <label>
              Category
              <input name="category" maxLength={150} placeholder="Optional category" />
            </label>
            <label>
              Unit
              <select name="unit" defaultValue={capability.default_unit}>
                {capability.units.map((unit) => (
                  <option value={unit} key={unit}>
                    {unit}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Supplier name
              <input name="supplier_name" maxLength={255} placeholder="Optional supplier" />
            </label>
            {isClothing && (
              <>
                <label>
                  Size
                  <input name="size" maxLength={50} placeholder="Optional size" />
                </label>
                <label>
                  Color
                  <input name="color" maxLength={50} placeholder="Optional color" />
                </label>
                <label>
                  Style
                  <input name="style" maxLength={100} placeholder="Optional style" />
                </label>
              </>
            )}
            <label>
              Purchase price (₹)
              <input name="purchase_price" type="number" min="0" step="0.01" defaultValue="0" />
            </label>
            <label>
              Selling Price (₹)
              <input name="selling_price" type="number" min="0" step="0.01" placeholder="Optional" />
              <small className="font-normal text-[#52645c] text-[11px]">
                Leave blank/0 to save as draft until priced.
              </small>
            </label>
            <label>
              Requested quantity
              <input
                name="quantity"
                type="number"
                step={allowDecimals ? 'any' : '1'}
                min={allowDecimals ? '0.001' : '1'}
                required
                defaultValue="10"
              />
            </label>
            <label>
              Reason / notes
              <input name="reason" maxLength={500} defaultValue="Manual replenishment order" />
            </label>
          </div>
          <div className="flex justify-end pt-2 border-t border-[#e5ece8]">
            <button type="submit" disabled={manualAdding} className="primary-button">
              {manualAdding ? 'Creating…' : 'Create item and add to basket'}
            </button>
          </div>
        </form>
      )}
    </Modal>
  )
}
