import { FormEvent, useEffect, useRef, useState } from 'react'
import { Download, Search } from 'lucide-react'
import Modal from '../Modal'
import { api } from '../../lib/api'
import type { MasterCatalogItem, Supplier } from '../../types'

interface MasterCatalogPanelProps {
  suppliers: Supplier[]
  busy: boolean
  setBusy: (busy: boolean) => void
  onImported: (productName: string) => void | Promise<void>
  onError: (message: string) => void
}

export default function MasterCatalogPanel({
  suppliers,
  busy,
  setBusy,
  onImported,
  onError
}: MasterCatalogPanelProps) {
  const [masterQuery, setMasterQuery] = useState('')
  const [masterProducts, setMasterProducts] = useState<MasterCatalogItem[]>([])
  const [searchingMaster, setSearchingMaster] = useState(false)
  const [importError, setImportError] = useState('')
  const [importingProduct, setImportingProduct] = useState<MasterCatalogItem | null>(null)
  const [importSellingPrice, setImportSellingPrice] = useState<number>(100)
  const [importPurchasePrice, setImportPurchasePrice] = useState<number>(75)
  const [importMrp, setImportMrp] = useState<string>('')
  const [importStock, setImportStock] = useState<number>(20)
  const [importReorderLevel, setImportReorderLevel] = useState<number>(10)
  const [importBatchNumber, setImportBatchNumber] = useState<string>('')
  const [importExpiryDate, setImportExpiryDate] = useState<string>('')
  const [importSupplierId, setImportSupplierId] = useState<string | undefined>(undefined)
  const searchAbortRef = useRef<AbortController | null>(null)
  const searchSeqRef = useRef(0)

  useEffect(() => () => {
    searchAbortRef.current?.abort()
  }, [])

  useEffect(() => {
    if (!importSupplierId && suppliers.length > 0) {
      setImportSupplierId(String(suppliers[0].id))
    }
  }, [suppliers, importSupplierId])

  async function searchMasterCatalog(searchTerm: string) {
    const q = searchTerm.trim()
    searchAbortRef.current?.abort()
    const seq = ++searchSeqRef.current
    if (!q) {
      setMasterProducts([])
      setSearchingMaster(false)
      onError('Enter a product name, brand, or SKU to search the master catalog.')
      return
    }
    const controller = new AbortController()
    searchAbortRef.current = controller
    setSearchingMaster(true)
    onError('')
    try {
      const res = await api<{ master_products: MasterCatalogItem[]; master_catalog_available?: boolean }>(
        `/api/catalog/search?q=${encodeURIComponent(q)}`,
        { signal: controller.signal }
      )
      if (seq !== searchSeqRef.current || controller.signal.aborted) return
      setMasterProducts(res.master_products || [])
      if (res.master_catalog_available === false) {
        onError('The master catalog is temporarily unavailable. Please retry your search.')
      }
    } catch (err) {
      if (seq !== searchSeqRef.current || controller.signal.aborted) return
      onError(err instanceof Error ? err.message : 'Could not query master catalog')
    } finally {
      if (seq === searchSeqRef.current && !controller.signal.aborted) {
        setSearchingMaster(false)
      }
    }
  }

  function closeImportModal() {
    setImportingProduct(null)
    setImportError('')
    setImportMrp('')
    setImportBatchNumber('')
    setImportExpiryDate('')
  }

  async function executeImport(e: FormEvent) {
    e.preventDefault()
    if (!importingProduct || busy) return
    setImportError('')

    const mrpTrimmed = importMrp.trim()
    if (mrpTrimmed !== '') {
      const mrpNum = Number(mrpTrimmed)
      if (!Number.isFinite(mrpNum) || mrpNum < 0) {
        setImportError('MRP must be zero or greater.')
        return
      }
    }

    setBusy(true)
    onError('')
    const body: Record<string, unknown> = {
      master_product_id: importingProduct.master_id,
      selling_price: importSellingPrice,
      purchase_price: importPurchasePrice,
      initial_stock: importStock,
      reorder_level: importReorderLevel,
      supplier_id: importSupplierId
    }
    if (mrpTrimmed !== '') body.mrp = Number(mrpTrimmed)
    if (importBatchNumber.trim()) body.batch_number = importBatchNumber.trim()
    if (importExpiryDate) body.expiry_date = importExpiryDate

    try {
      await api('/api/catalog/import', {
        method: 'POST',
        body: JSON.stringify(body)
      })
      const importedName = importingProduct.product_name
      closeImportModal()
      await onImported(importedName)
    } catch (err) {
      setImportError(err instanceof Error ? err.message : 'Import failed')
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <section className="panel table-panel">
        <div className="table-toolbar" style={{ gap: 10, flexWrap: 'wrap' }}>
          <div className="search" style={{ minWidth: 320 }}>
            <Search size={16} />
            <input
              aria-label="Search global master catalog"
              value={masterQuery}
              onChange={(e) => setMasterQuery(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && void searchMasterCatalog(masterQuery)}
              placeholder="Search global master catalog products..."
            />
          </div>
          <button
            type="button"
            className="primary-button"
            onClick={() => void searchMasterCatalog(masterQuery)}
            disabled={searchingMaster || !masterQuery.trim()}
            style={{ minHeight: 34, padding: '0 14px' }}
          >
            {searchingMaster ? 'Searching Master DB…' : 'Search Master'}
          </button>
          <span className="subtle-text" style={{ marginLeft: 'auto' }}>
            {masterProducts.length} items shown
          </span>
        </div>

        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Master Product</th>
                <th>SKU / Barcode</th>
                <th>Brand</th>
                <th>Category</th>
                <th>Store Status</th>
                <th style={{ textAlign: 'right' }}>Action</th>
              </tr>
            </thead>
            <tbody>
              {masterProducts.length === 0 ? (
                <tr>
                  <td colSpan={6} className="empty-row">
                    {searchingMaster
                      ? 'Querying master PostgreSQL database…'
                      : 'Type a product name, brand, or SKU above and click Search Master.'}
                  </td>
                </tr>
              ) : (
                masterProducts.map((mp) => (
                  <tr key={mp.master_id}>
                    <td>
                      <strong>{mp.product_name}</strong>
                      {mp.description && <small>{mp.description}</small>}
                    </td>
                    <td>
                      <span
                        style={{
                          fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace',
                          fontSize: 12,
                          color: '#17382e'
                        }}
                      >
                        {mp.sku}
                      </span>
                      {mp.barcode && (
                        <small
                          style={{
                            fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace'
                          }}
                        >
                          Barcode: {mp.barcode}
                        </small>
                      )}
                    </td>
                    <td>{mp.brand || 'Generic'}</td>
                    <td>
                      <strong>{mp.category || 'General'}</strong>
                      {mp.subcategory && <small>{mp.subcategory}</small>}
                    </td>
                    <td>
                      {mp.already_imported ? (
                        <span className="badge active">✓ In Store</span>
                      ) : (
                        <span className="badge">Available to Import</span>
                      )}
                    </td>
                    <td style={{ textAlign: 'right' }}>
                      {mp.already_imported ? (
                        <span className="subtle-text" style={{ fontSize: 12 }}>
                          Imported
                        </span>
                      ) : (
                        <button
                          type="button"
                          className="primary-button"
                          onClick={() => {
                            setImportingProduct(mp)
                            setImportError('')
                            setImportSellingPrice(120)
                            setImportPurchasePrice(90)
                            setImportMrp('')
                            setImportStock(25)
                            setImportReorderLevel(10)
                            setImportBatchNumber('')
                            setImportExpiryDate('')
                          }}
                          style={{ minHeight: 28, padding: '0 10px', fontSize: 12 }}
                        >
                          <Download size={13} />
                          Import to Store
                        </button>
                      )}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>

      <Modal
        open={Boolean(importingProduct)}
        error={importError}
        onClose={() => {
          if (!busy) closeImportModal()
        }}
        closeOnBackdrop={!busy}
        title="Import to Local Store"
        titleId="import-product-heading"
        className="max-w-[580px]"
      >
        {importingProduct && (
          <form onSubmit={executeImport} style={{ display: 'grid', gap: 12 }}>
            <div
              className="insight-strip"
              style={{ margin: 0, flexDirection: 'column', gap: 4 }}
            >
              <span className="eyebrow" style={{ fontSize: 10 }}>
                MASTER CATALOG IMPORT
              </span>
              <strong style={{ fontSize: 15, color: '#17382e' }}>
                {importingProduct.product_name}
              </strong>
              <div className="subtle-text" style={{ fontSize: 12 }}>
                SKU: {importingProduct.sku}
                {importingProduct.barcode ? ` • Barcode: ${importingProduct.barcode}` : ''}
                {importingProduct.brand ? ` • Brand: ${importingProduct.brand}` : ''}
                {` • Category: ${importingProduct.category || 'General'}`}
                {importingProduct.subcategory ? ` / ${importingProduct.subcategory}` : ''}
              </div>
            </div>

            <div
              className="form-grid"
              style={{ gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', margin: '2px 0' }}
            >
              <label>
                Selling Price (₹) *
                <input
                  type="number"
                  step="0.01"
                  min="0.01"
                  required
                  value={importSellingPrice}
                  onChange={(e) => setImportSellingPrice(Number(e.target.value))}
                />
              </label>
              <label>
                Purchase / Cost Price (₹) *
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  required
                  value={importPurchasePrice}
                  onChange={(e) => setImportPurchasePrice(Number(e.target.value))}
                />
              </label>
              <label>
                MRP (₹) (optional)
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  placeholder="Optional"
                  value={importMrp}
                  onChange={(e) => setImportMrp(e.target.value)}
                />
              </label>
              <label>
                Initial Stock Quantity *
                <input
                  type="number"
                  min="0"
                  step="1"
                  required
                  value={importStock}
                  onChange={(e) => setImportStock(Number(e.target.value))}
                />
              </label>
              <label>
                Reorder Level Threshold *
                <input
                  type="number"
                  min="1"
                  required
                  value={importReorderLevel}
                  onChange={(e) => setImportReorderLevel(Number(e.target.value))}
                />
              </label>
              <label>
                Assigned Supplier
                <select
                  value={importSupplierId || ''}
                  onChange={(e) => setImportSupplierId(e.target.value || undefined)}
                >
                  {suppliers.map((s) => (
                    <option key={String(s.id)} value={String(s.id)}>
                      {s.name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Batch Number (optional)
                <input
                  type="text"
                  maxLength={80}
                  placeholder="Auto-generated if blank"
                  value={importBatchNumber}
                  onChange={(e) => setImportBatchNumber(e.target.value)}
                />
              </label>
              <label>
                Expiry Date (optional)
                <input
                  type="date"
                  value={importExpiryDate}
                  onChange={(e) => setImportExpiryDate(e.target.value)}
                />
              </label>
            </div>

            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 4 }}>
              <button
                type="button"
                className="secondary-button"
                disabled={busy}
                onClick={closeImportModal}
              >
                Cancel
              </button>
              <button type="submit" className="primary-button" disabled={busy}>
                {busy ? 'Importing…' : 'Confirm Import to Store'}
              </button>
            </div>
          </form>
        )}
      </Modal>
    </>
  )
}
