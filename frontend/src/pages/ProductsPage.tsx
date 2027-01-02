import { FormEvent, useCallback, useEffect, useRef, useState } from 'react'
import { Boxes, PackagePlus, Plus, Search, Trash2, X } from 'lucide-react'
import { api, cachedGet } from '../lib/api'
import { formatINR, formatWeightGrams, parseApiDate, safeDateLabel } from '../lib/format'
import type { InventoryBatch, Product, Supplier } from '../types'
import { StatusBadge } from '../components/StatusBadge'
import LoadingState from '../components/LoadingState'
import Modal from '../components/Modal'
import CreateProductModal, { type Category } from '../components/products/CreateProductModal'
import MasterCatalogPanel from '../components/products/MasterCatalogPanel'
import ProductDetailModal from '../components/products/ProductDetailModal'

const PAGE_SIZE = 100

type ProductRow = Product & {
  barcode?: string | null
  brand?: string | null
  gst_percentage?: number | null
  manufacturing_date?: string | null
}

type BatchLineState = {
  key: number
  productId: string
  lotNumber: string
  quantity: string
  receivedDate: string
  expiryDate: string
}

function todayIST(): string {
  try {
    const parts = new Intl.DateTimeFormat('en-GB', {
      timeZone: 'Asia/Kolkata',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit'
    }).formatToParts(new Date())
    const get = (t: Intl.DateTimeFormatPartTypes) => parts.find((p) => p.type === t)?.value ?? ''
    return `${get('year')}-${get('month')}-${get('day')}`
  } catch {
    const now = new Date()
    return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`
  }
}

function getExpiryStatus(expiry?: string | null): 'expired' | 'soon' | 'ok' | 'none' {
  if (!expiry) return 'none'
  const parsed = parseApiDate(expiry)
  if (Number.isNaN(parsed.getTime())) return 'none'
  const now = new Date()
  const startToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime()
  const target = new Date(parsed.getFullYear(), parsed.getMonth(), parsed.getDate()).getTime()
  const diffDays = Math.round((target - startToday) / 86_400_000)
  if (diffDays < 0) return 'expired'
  if (diffDays <= 30) return 'soon'
  return 'ok'
}

export default function ProductsPage() {
  const [products, setProducts] = useState<ProductRow[]>([])
  const [page, setPage] = useState(1)
  const [totalProducts, setTotalProducts] = useState(0)
  const [categories, setCategories] = useState<Category[]>([])
  const [suppliers, setSuppliers] = useState<Supplier[]>([])
  const [query, setQuery] = useState('')
  const [searchTerm, setSearchTerm] = useState('')
  const [viewMode, setViewMode] = useState<'local' | 'master'>('local')
  const [showProductForm, setShowProductForm] = useState(false)
  const [showBatchModal, setShowBatchModal] = useState(false)
  const [batchError, setBatchError] = useState('')
  const [batchLines, setBatchLines] = useState<BatchLineState[]>([])
  const [preselectedBatchProduct, setPreselectedBatchProduct] = useState<ProductRow | null>(null)
  const [selectedProduct, setSelectedProduct] = useState<ProductRow | null>(null)
  const [productBatches, setProductBatches] = useState<InventoryBatch[]>([])
  const [batchesError, setBatchesError] = useState('')
  const [loadingProducts, setLoadingProducts] = useState(true)
  const [loadingBatches, setLoadingBatches] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')
  const detailReqRef = useRef(0)
  const detailAbortRef = useRef<AbortController | null>(null)
  const batchKeyRef = useRef(1)

  useEffect(() => () => {
    detailAbortRef.current?.abort()
  }, [])

  const load = useCallback(
    async (targetPage = page, signal?: AbortSignal) => {
      setLoadingProducts(true)
      setError('')
      try {
        const response = await api<{ items: ProductRow[]; total?: number }>(
          `/api/products?page=${targetPage}&page_size=${PAGE_SIZE}&q=${encodeURIComponent(searchTerm)}`,
          { signal }
        )
        if (signal?.aborted) return
        const items = Array.isArray(response?.items) ? response.items : []
        setProducts(items)
        setTotalProducts(
          typeof response?.total === 'number' ? response.total : items.length
        )
      } catch (e) {
        if (!signal?.aborted) {
          setError(e instanceof Error ? e.message : 'Could not load products.')
        }
      } finally {
        if (!signal?.aborted) setLoadingProducts(false)
      }
    },
    [page, searchTerm]
  )

  useEffect(() => {
    const timer = setTimeout(() => {
      setSearchTerm(query.trim())
      setPage(1)
    }, 250)
    return () => clearTimeout(timer)
  }, [query])

  useEffect(() => {
    const controller = new AbortController()
    void load(page, controller.signal)
    return () => controller.abort()
  }, [page, load])

  useEffect(() => {
    const controller = new AbortController()
    cachedGet<Category[]>('/api/categories', 30_000, controller.signal)
      .then((rows) => {
        if (!controller.signal.aborted) setCategories(rows)
      })
      .catch((e) => {
        if (!controller.signal.aborted) {
          setError(e instanceof Error ? e.message : 'Could not load categories.')
        }
      })
    cachedGet<Supplier[]>('/api/suppliers', 30_000, controller.signal)
      .then((sups) => {
        if (!controller.signal.aborted) setSuppliers(sups)
      })
      .catch((e) => {
        if (!controller.signal.aborted) {
          setError(e instanceof Error ? e.message : 'Could not load suppliers.')
        }
      })
    return () => controller.abort()
  }, [])

  async function openProductDetail(p: ProductRow) {
    detailAbortRef.current?.abort()
    const controller = new AbortController()
    detailAbortRef.current = controller
    const reqId = ++detailReqRef.current
    setSelectedProduct(p)
    setProductBatches([])
    setBatchesError('')
    setLoadingBatches(true)
    try {
      const full = await api<ProductRow & { batches: InventoryBatch[] }>(`/api/products/${p.id}`, {
        signal: controller.signal
      })
      if (reqId !== detailReqRef.current || controller.signal.aborted) return
      setSelectedProduct(full)
      setProductBatches(full.batches || [])
    } catch (e) {
      if (reqId !== detailReqRef.current || controller.signal.aborted) return
      setProductBatches([])
      setBatchesError(e instanceof Error ? e.message : 'Could not load batch history.')
    } finally {
      if (reqId === detailReqRef.current && !controller.signal.aborted) {
        setLoadingBatches(false)
      }
    }
  }

  function closeProductDetail() {
    detailAbortRef.current?.abort()
    detailAbortRef.current = null
    detailReqRef.current++
    setSelectedProduct(null)
    setLoadingBatches(false)
  }

  const unitProducts = (() => {
    const base = products.filter((p) => !p.is_weight_based)
    if (
      preselectedBatchProduct &&
      !preselectedBatchProduct.is_weight_based &&
      !base.some((p) => p.id === preselectedBatchProduct.id)
    ) {
      return [preselectedBatchProduct, ...base]
    }
    return base
  })()

  function createBatchLine(defaultProductId?: string): BatchLineState {
    const fallbackId =
      defaultProductId ??
      (unitProducts[0] ? String(unitProducts[0].id) : '')
    return {
      key: batchKeyRef.current++,
      productId: fallbackId,
      lotNumber: '',
      quantity: '',
      receivedDate: todayIST(),
      expiryDate: ''
    }
  }

  function openBatchModal(targetProduct?: ProductRow | null) {
    const chosen =
      targetProduct && !targetProduct.is_weight_based ? targetProduct : null
    setPreselectedBatchProduct(chosen)
    setBatchError('')
    const initialProductId = chosen
      ? String(chosen.id)
      : products.find((p) => !p.is_weight_based)?.id != null
      ? String(products.find((p) => !p.is_weight_based)!.id)
      : ''
    setBatchLines([createBatchLine(initialProductId)])
    setShowBatchModal(true)
  }

  function closeBatchModal() {
    setShowBatchModal(false)
    setBatchError('')
    setBatchLines([])
    setPreselectedBatchProduct(null)
  }

  function updateBatchLine<K extends keyof BatchLineState>(
    key: number,
    field: K,
    value: BatchLineState[K]
  ) {
    setBatchLines((prev) =>
      prev.map((line) => (line.key === key ? { ...line, [field]: value } : line))
    )
  }

  function autoFillLotNumber(line: BatchLineState, index: number) {
    const compactDate = (line.receivedDate || todayIST()).replaceAll('-', '')
    const suffix = line.productId ? `P${line.productId}` : `${index + 1}`
    updateBatchLine(line.key, 'lotNumber', `LOT-${compactDate}-${suffix}`)
  }

  async function handleReceiveBatch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    setBatchError('')

    const batches = batchLines.map((line) => ({
      product_id: Number(line.productId),
      lot_number: line.lotNumber.trim(),
      quantity: Number(line.quantity),
      received_date: line.receivedDate || todayIST(),
      expiry_date: line.expiryDate ? line.expiryDate : null
    }))

    if (batches.length === 0) {
      setBatchError('Add at least one batch entry.')
      return
    }
    if (batches.some((b) => !Number.isFinite(b.product_id) || b.product_id <= 0)) {
      setBatchError('Select a product for every batch entry.')
      return
    }
    if (batches.some((b) => !b.lot_number)) {
      setBatchError('Enter a Lot / Batch number for every batch entry (or use Auto-fill).')
      return
    }
    if (batches.some((b) => !Number.isFinite(b.quantity) || b.quantity < 1 || !Number.isInteger(b.quantity))) {
      setBatchError('Quantity received must be a whole number of at least 1.')
      return
    }
    if (batches.some((b) => b.expiry_date && b.expiry_date < b.received_date)) {
      setBatchError('Expiry date must be on or after the received date.')
      return
    }

    setBusy(true)
    const affectedIds = new Set(batches.map((b) => b.product_id))
    try {
      await api('/api/inventory/batches', { method: 'POST', body: JSON.stringify({ batches }) })
      closeBatchModal()
      setSuccess(
        `${batches.length} stock batch${batches.length === 1 ? '' : 'es'} received successfully. Current Stock and batch history updated.`
      )
      await load()
      if (selectedProduct && affectedIds.has(selectedProduct.id)) {
        await openProductDetail(selectedProduct)
      }
    } catch (e) {
      setBatchError(e instanceof Error ? e.message : 'Could not receive batch')
    } finally {
      setBusy(false)
    }
  }

  const shown = products

  return (
    <>
      <header className="page-header">
        <div>
          <p className="eyebrow">CATALOG &amp; INVENTORY</p>
          <h1>Products &amp; Inventory</h1>
          <p>
            Local store inventory, Master catalog synchronization, batch traceability, and stock balance.
          </p>
        </div>
        <div className="header-actions">
          <button
            type="button"
            className="secondary-button"
            onClick={() => openBatchModal(null)}
          >
            <PackagePlus size={17} />
            Receive Batch
          </button>
          <button
            type="button"
            className="secondary-button"
            onClick={() => {
              setViewMode(viewMode === 'local' ? 'master' : 'local')
              setError('')
            }}
          >
            <Boxes size={17} />
            {viewMode === 'local' ? 'Search Master Catalog' : 'View Local Inventory'}
          </button>
          <button
            type="button"
            className="primary-button"
            onClick={() => setShowProductForm(true)}
          >
            <Plus size={17} />
            Add Product
          </button>
        </div>
      </header>

      {success && (
        <div
          className="insight-strip"
          role="status"
          style={{ marginBottom: 16, justifyContent: 'space-between', alignItems: 'center' }}
        >
          <span>{success}</span>
          <button
            type="button"
            className="icon-button"
            aria-label="Dismiss notice"
            onClick={() => setSuccess('')}
          >
            <X size={14} />
          </button>
        </div>
      )}

      {error && (
        <div
          className="error-state"
          role="alert"
          style={{
            marginBottom: 16,
            padding: '12px 16px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            textAlign: 'left',
            border: '1px solid #f2c6c2',
            fontSize: 13
          }}
        >
          <span>{error}</span>
          <button
            type="button"
            className="icon-button"
            aria-label="Dismiss error"
            onClick={() => setError('')}
          >
            <X size={14} />
          </button>
        </div>
      )}

      {viewMode === 'master' ? (
        <MasterCatalogPanel
          suppliers={suppliers}
          busy={busy}
          setBusy={setBusy}
          onError={setError}
          onImported={async (productName) => {
            setSuccess(`Imported "${productName}" into your local inventory!`)
            setViewMode('local')
            await load()
          }}
        />
      ) : (
        <section className="panel table-panel">
          <div className="table-toolbar">
            <div className="search">
              <Search size={16} />
              <input
                aria-label="Search local inventory"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search local store products by name, SKU or category..."
              />
            </div>
            <span>
              {shown.length} local products
              {totalProducts > products.length ? ` (of ${totalProducts})` : ''} (click row to view
              details &amp; batches)
            </span>
          </div>

          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Product (SKU / Barcode)</th>
                  <th>Category</th>
                  <th>Supplier</th>
                  <th>Stock</th>
                  <th>Reorder Level</th>
                  <th>Expiry Date</th>
                  <th>Price / Cost</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {loadingProducts ? (
                  <tr>
                    <td colSpan={8}>
                      <LoadingState label="Loading products…" />
                    </td>
                  </tr>
                ) : (
                  shown.map((p) => {
                    const isLow =
                      !p.is_weight_based &&
                      p.reorder_point > 0 &&
                      p.current_stock * 5 < p.reorder_point
                    const expiryTone = getExpiryStatus(p.expiry_date)
                    const expiryLabel = safeDateLabel(p.expiry_date)
                    const costParts: string[] = []
                    if (p.purchase_price != null) costParts.push(`Cost ${formatINR(p.purchase_price)}`)
                    if (p.mrp != null) costParts.push(`MRP ${formatINR(p.mrp)}`)

                    return (
                      <tr
                        key={p.id}
                        className="clickable-row"
                        tabIndex={0}
                        onClick={() => void openProductDetail(p)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' || e.key === ' ') {
                            e.preventDefault()
                            void openProductDetail(p)
                          }
                        }}
                        aria-label={`View details for ${p.name}`}
                        title="Click to view details, active batches and shelf life"
                      >
                        <td>
                          <strong>{p.name}</strong>
                          <small style={{ fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace' }}>
                            {p.sku}
                            {p.barcode ? ` · ${p.barcode}` : ''}
                          </small>
                        </td>
                        <td>{p.category_name || p.category || 'General'}</td>
                        <td>{p.supplier_name || 'Primary Supplier'}</td>
                        <td className={isLow ? 'danger-text' : ''}>
                          {p.is_weight_based
                            ? formatWeightGrams(p.weight_stock_g, p.weight_unit)
                            : `${p.current_stock} ${p.unit}`}
                        </td>
                        <td>{p.reorder_point}</td>
                        <td>
                          {expiryTone === 'expired' ? (
                            <span className="badge expired">{expiryLabel} · Expired</span>
                          ) : expiryTone === 'soon' ? (
                            <span className="badge medium">{expiryLabel}</span>
                          ) : expiryTone === 'ok' ? (
                            <span>{expiryLabel}</span>
                          ) : (
                            <span className="subtle-text">—</span>
                          )}
                        </td>
                        <td>
                          <strong>
                            {formatINR(p.price)}
                            {p.is_weight_based ? ` / ${p.weight_unit || 'kg'}` : ''}
                          </strong>
                          {costParts.length > 0 && <small>{costParts.join(' · ')}</small>}
                        </td>
                        <td>
                          <StatusBadge value={isLow ? 'LOW' : p.status} />
                        </td>
                      </tr>
                    )
                  })
                )}
                {!loadingProducts && !shown.length && (
                  <tr>
                    <td colSpan={8} className="empty-row">
                      No products match your search.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>

          {totalProducts > PAGE_SIZE && (
            <div
              style={{
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
                padding: '0.75rem 1rem',
                borderTop: '1px solid #e5ece8',
                fontSize: 13,
                color: '#52645c'
              }}
            >
              <span>
                Page {page} of {Math.max(1, Math.ceil(totalProducts / PAGE_SIZE))} (
                {totalProducts.toLocaleString('en-IN')} total products)
              </span>
              <div style={{ display: 'flex', gap: 8 }}>
                <button
                  type="button"
                  className="secondary-button"
                  disabled={page <= 1 || loadingProducts}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                >
                  Previous
                </button>
                <button
                  type="button"
                  className="secondary-button"
                  disabled={page * PAGE_SIZE >= totalProducts || loadingProducts}
                  onClick={() => setPage((p) => p + 1)}
                >
                  Next
                </button>
              </div>
            </div>
          )}
        </section>
      )}

      <CreateProductModal
        open={showProductForm}
        categories={categories}
        suppliers={suppliers}
        busy={busy}
        setBusy={setBusy}
        onClose={() => setShowProductForm(false)}
        onError={setError}
        onCreated={async (created) => {
          setShowProductForm(false)
          setSuccess(`Product created with SKU ${created.sku}.`)
          await load()
        }}
      />

      <ProductDetailModal
        product={selectedProduct}
        batches={productBatches}
        loadingBatches={loadingBatches}
        batchesError={batchesError}
        busy={busy}
        setBusy={setBusy}
        onClose={closeProductDetail}
        onProductUpdated={setSelectedProduct}
        onError={setError}
        onReceiveBatch={(product) => openBatchModal(product)}
        onAdjusted={async (message) => {
          setSuccess(message)
          await load()
        }}
      />

      <Modal
        open={showBatchModal}
        error={batchError}
        onClose={() => {
          if (!busy) closeBatchModal()
        }}
        closeOnBackdrop={!busy}
        title="Receive Stock Batch"
        titleId="receive-batch-heading"
        className="max-w-3xl"
      >
        <div className="insight-strip" style={{ margin: '0 0 14px', lineHeight: 1.5 }}>
          <span>
            Use <strong>Receive Batch</strong> when new stock arrives from a supplier. Each entry adds the
            received quantity to <strong>Current Stock</strong> and records a traceable Lot/Batch number and
            optional Expiry Date.
          </span>
        </div>

        <form onSubmit={handleReceiveBatch} style={{ display: 'grid', gap: 12 }}>
          {unitProducts.length === 0 && (
            <p className="subtle-text" role="status" style={{ margin: 0 }}>
              No unit-tracked products on this page are eligible for batch receiving. Weight-based items are
              adjusted from product details.
            </p>
          )}

          {batchLines.map((line, index) => {
            const matchedProduct = unitProducts.find((p) => String(p.id) === line.productId)
            const currentStock = matchedProduct?.current_stock ?? 0
            const unitLabel = matchedProduct?.unit || 'unit'
            const qtyNum = Number(line.quantity)
            const hasValidQty = line.quantity.trim() !== '' && Number.isFinite(qtyNum) && qtyNum > 0
            const afterStock = hasValidQty ? currentStock + qtyNum : currentStock

            return (
              <div
                key={line.key}
                className="panel"
                style={{ background: '#f8fbf9', border: '1px solid #e5ece8', padding: 14, boxShadow: 'none' }}
              >
                <div
                  style={{
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                    marginBottom: 10
                  }}
                >
                  <strong style={{ fontSize: 13, color: '#17382e' }}>Batch {index + 1}</strong>
                  {batchLines.length > 1 && (
                    <button
                      type="button"
                      className="secondary-button"
                      disabled={busy}
                      onClick={() =>
                        setBatchLines((prev) => prev.filter((item) => item.key !== line.key))
                      }
                      style={{ minHeight: 28, padding: '0 10px', fontSize: 12, color: '#b84232' }}
                    >
                      <Trash2 size={13} />
                      Remove
                    </button>
                  )}
                </div>

                <div
                  className="form-grid"
                  style={{ gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', margin: 0 }}
                >
                  <label style={{ gridColumn: '1 / -1' }}>
                    Product *
                    <select
                      required
                      value={line.productId}
                      onChange={(e) => updateBatchLine(line.key, 'productId', e.target.value)}
                    >
                      {unitProducts.map((p) => (
                        <option key={p.id} value={String(p.id)}>
                          {p.name} (Current: {p.current_stock} {p.unit})
                        </option>
                      ))}
                    </select>
                  </label>

                  <div style={{ display: 'grid', gap: 5 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                      <label htmlFor={`batch-lot-${line.key}`} style={{ color: '#4e6059', fontSize: 12, fontWeight: 600 }}>
                        Lot / Batch Number *
                      </label>
                      <button
                        type="button"
                        className="text-action"
                        style={{ fontSize: 11, padding: 0 }}
                        disabled={busy}
                        onClick={() => autoFillLotNumber(line, index)}
                      >
                        Auto-fill
                      </button>
                    </div>
                    <input
                      id={`batch-lot-${line.key}`}
                      required
                      maxLength={80}
                      placeholder="LOT-2026-01"
                      value={line.lotNumber}
                      onChange={(e) => updateBatchLine(line.key, 'lotNumber', e.target.value)}
                    />
                    <small style={{ fontWeight: 400, color: '#52645c', fontSize: 11 }}>
                      Printed on the box/invoice, e.g. LOT-2026-01
                    </small>
                  </div>

                  <label>
                    Quantity Received * ({unitLabel})
                    <input
                      type="number"
                      min="1"
                      step="1"
                      required
                      placeholder={`e.g. 20 ${unitLabel}`}
                      value={line.quantity}
                      onChange={(e) => updateBatchLine(line.key, 'quantity', e.target.value)}
                    />
                    <small style={{ fontWeight: 600, color: '#147252', fontSize: 11 }}>
                      {matchedProduct
                        ? `Current: ${currentStock} → After receiving: ${afterStock} ${unitLabel}`
                        : 'Select a product to preview updated stock.'}
                    </small>
                  </label>

                  <label>
                    Received Date *
                    <input
                      type="date"
                      required
                      value={line.receivedDate}
                      onChange={(e) => updateBatchLine(line.key, 'receivedDate', e.target.value)}
                    />
                  </label>

                  <label>
                    Expiry Date (optional)
                    <input
                      type="date"
                      min={line.receivedDate || undefined}
                      value={line.expiryDate}
                      onChange={(e) => updateBatchLine(line.key, 'expiryDate', e.target.value)}
                    />
                    <small style={{ fontWeight: 400, color: '#52645c', fontSize: 11 }}>
                      Leave blank for non-perishable items.
                    </small>
                  </label>
                </div>
              </div>
            )
          })}

          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <button
              type="button"
              className="secondary-button"
              disabled={batchLines.length >= 20 || busy || unitProducts.length === 0}
              onClick={() => setBatchLines((prev) => [...prev, createBatchLine()])}
            >
              <Plus size={15} />
              Add another batch
            </button>

            <div style={{ display: 'flex', gap: 8 }}>
              <button
                type="button"
                className="secondary-button"
                disabled={busy}
                onClick={closeBatchModal}
              >
                Cancel
              </button>
              <button
                type="submit"
                className="primary-button"
                disabled={busy || unitProducts.length === 0}
              >
                {busy
                  ? 'Recording…'
                  : `Record ${batchLines.length > 1 ? `${batchLines.length} batches` : 'Batch'}`}
              </button>
            </div>
          </div>
        </form>
      </Modal>
    </>
  )
}
