import { FormEvent, useCallback, useEffect, useRef, useState } from 'react'
import { Boxes, PackagePlus, Plus, Search, X } from 'lucide-react'
import { api, cachedGet } from '../lib/api'
import { formatINR, formatWeightGrams, localDate } from '../lib/format'
import type { InventoryBatch, Product, Supplier } from '../types'
import { StatusBadge } from '../components/StatusBadge'
import LoadingState from '../components/LoadingState'
import Modal from '../components/Modal'
import CreateProductModal, { type Category } from '../components/products/CreateProductModal'
import MasterCatalogPanel from '../components/products/MasterCatalogPanel'
import ProductDetailModal from '../components/products/ProductDetailModal'

const PAGE_SIZE = 100

export default function ProductsPage() {
  const [products, setProducts] = useState<Product[]>([])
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
  const [batchLineCount, setBatchLineCount] = useState(1)
  const [batchReceivedDates, setBatchReceivedDates] = useState<Record<number, string>>({})
  const [selectedProduct, setSelectedProduct] = useState<Product | null>(null)
  const [productBatches, setProductBatches] = useState<InventoryBatch[]>([])
  const [batchesError, setBatchesError] = useState('')
  const [loadingProducts, setLoadingProducts] = useState(true)
  const [loadingBatches, setLoadingBatches] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')
  const detailReqRef = useRef(0)
  const detailAbortRef = useRef<AbortController | null>(null)

  useEffect(() => () => {
    detailAbortRef.current?.abort()
  }, [])

  const load = useCallback(
    async (targetPage = page, signal?: AbortSignal) => {
      setLoadingProducts(true)
      setError('')
      try {
        const response = await api<{ items: Product[]; total?: number }>(
          `/api/products?page=${targetPage}&page_size=${PAGE_SIZE}&q=${encodeURIComponent(searchTerm)}`,
          { signal }
        )
        if (signal?.aborted) return
        setProducts(response.items)
        setTotalProducts(
          typeof response.total === 'number' ? response.total : response.items.length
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

  async function openProductDetail(p: Product) {
    detailAbortRef.current?.abort()
    const controller = new AbortController()
    detailAbortRef.current = controller
    const reqId = ++detailReqRef.current
    setSelectedProduct(p)
    setProductBatches([])
    setBatchesError('')
    setLoadingBatches(true)
    try {
      const full = await api<Product & { batches: InventoryBatch[] }>(`/api/products/${p.id}`, {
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

  function closeBatchModal() {
    setShowBatchModal(false)
    setBatchError('')
    setBatchLineCount(1)
    setBatchReceivedDates({})
  }

  async function handleReceiveBatch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    setBusy(true)
    setBatchError('')
    const form = new FormData(event.currentTarget)
    const batches = Array.from({ length: batchLineCount }, (_, index) => ({
      product_id: Number(form.get(`product_id_${index}`)),
      lot_number: String(form.get(`lot_number_${index}`)),
      quantity: Number(form.get(`quantity_${index}`)),
      received_date: String(form.get(`received_date_${index}`) || localDate(new Date())),
      expiry_date: form.get(`expiry_date_${index}`) ? String(form.get(`expiry_date_${index}`)) : null
    }))
    const productId = batches[0]?.product_id
    try {
      await api('/api/inventory/batches', { method: 'POST', body: JSON.stringify({ batches }) })
      setShowBatchModal(false)
      setBatchLineCount(1)
      setBatchReceivedDates({})
      setSuccess(
        `${batches.length} inventory batch(es) received successfully. Stock and batch history updated.`
      )
      await load()
      if (selectedProduct && selectedProduct.id === productId) {
        await openProductDetail(selectedProduct)
      }
    } catch (e) {
      setBatchError(e instanceof Error ? e.message : 'Could not receive batch')
    } finally {
      setBusy(false)
    }
  }

  const shown = products
  const unitProducts = products.filter((p) => !p.is_weight_based)
  const todayStr = localDate(new Date())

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
            onClick={() => setShowBatchModal(true)}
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
            Add Custom Product
          </button>
        </div>
      </header>

      {success && (
        <div className="insight-strip" role="status" style={{ marginBottom: 16 }}>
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
          className="insight-strip"
          role="alert"
          style={{
            marginBottom: 16,
            background: '#faebeb',
            color: '#8c2417',
            borderColor: '#f2c6c2'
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
                  <th>Product</th>
                  <th>Category</th>
                  <th>Supplier</th>
                  <th>Current Stock</th>
                  <th>Reorder Threshold</th>
                  <th>Unit Price</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {loadingProducts ? (
                  <tr>
                    <td colSpan={7}>
                      <LoadingState label="Loading products…" />
                    </td>
                  </tr>
                ) : (
                  shown.map((p) => (
                    <tr
                      key={p.id}
                      className="clickable-row"
                      onClick={() => void openProductDetail(p)}
                      title="Click to view details, active batches and shelf life"
                    >
                      <td>
                        <strong>{p.name}</strong>
                        <small>{p.sku}</small>
                      </td>
                      <td>{p.category_name || p.category || 'General'}</td>
                      <td>{p.supplier_name || 'Primary Supplier'}</td>
                      <td
                        className={
                          p.is_weight_based
                            ? ''
                            : p.reorder_point > 0 && p.current_stock * 5 < p.reorder_point
                            ? 'danger-text'
                            : ''
                        }
                      >
                        {p.is_weight_based
                          ? formatWeightGrams(p.weight_stock_g, p.weight_unit)
                          : `${p.current_stock}/${p.reorder_point} ${p.unit}`}
                      </td>
                      <td>{p.reorder_point}</td>
                      <td>
                        {formatINR(p.price)}
                        {p.is_weight_based ? ` / ${p.weight_unit || 'kg'}` : ''}
                      </td>
                      <td>
                        <StatusBadge
                          value={
                            !p.is_weight_based &&
                            p.reorder_point > 0 &&
                            p.current_stock * 5 < p.reorder_point
                              ? 'LOW'
                              : p.status
                          }
                        />
                      </td>
                    </tr>
                  ))
                )}
                {!loadingProducts && !shown.length && (
                  <tr>
                    <td colSpan={7} className="empty-row">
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
                borderTop: '1px solid #e2e8f0',
                fontSize: 13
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
        title="Receive Inventory Batches"
        titleId="receive-batch-heading"
      >
        <form onSubmit={handleReceiveBatch}>
          {unitProducts.length === 0 && (
            <p className="subtle-text" role="status" style={{ marginBottom: 12 }}>
              No unit-tracked products on this page are eligible for batch receiving. Weight-based items are adjusted from product details.
            </p>
          )}
          {Array.from({ length: batchLineCount }, (_, index) => {
            const receivedVal = batchReceivedDates[index] ?? todayStr
            return (
              <fieldset
                key={index}
                style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8, marginBottom: 12 }}
              >
                <legend>Batch {index + 1}</legend>
                <label>
                  Product
                  <select
                    name={`product_id_${index}`}
                    required
                    defaultValue={
                      selectedProduct && !selectedProduct.is_weight_based
                        ? selectedProduct.id
                        : unitProducts[0]?.id ?? ''
                    }
                  >
                    {unitProducts.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name} ({p.sku})
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Lot / Batch Number
                  <input name={`lot_number_${index}`} required maxLength={80} placeholder="LOT-2026-001" />
                </label>
                <label>
                  Quantity
                  <input name={`quantity_${index}`} type="number" min="1" step="1" required />
                </label>
                <label>
                  Received Date
                  <input
                    name={`received_date_${index}`}
                    type="date"
                    value={receivedVal}
                    onChange={(e) =>
                      setBatchReceivedDates((prev) => ({ ...prev, [index]: e.target.value }))
                    }
                    required
                  />
                </label>
                <label>
                  Expiry Date
                  <input name={`expiry_date_${index}`} type="date" min={receivedVal} />
                </label>
              </fieldset>
            )
          })}
          <button
            type="button"
            className="secondary-button"
            disabled={batchLineCount >= 20 || busy || unitProducts.length === 0}
            onClick={() => setBatchLineCount((count) => Math.min(20, count + 1))}
          >
            Add another batch
          </button>
          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 10 }}>
            <button
              type="button"
              className="secondary-button"
              disabled={busy}
              onClick={closeBatchModal}
            >
              Cancel
            </button>
            <button type="submit" className="primary-button" disabled={busy || unitProducts.length === 0}>
              {busy ? 'Recording…' : `Record ${batchLineCount > 1 ? `${batchLineCount} batches` : 'Batch'}`}
            </button>
          </div>
        </form>
      </Modal>
    </>
  )
}
