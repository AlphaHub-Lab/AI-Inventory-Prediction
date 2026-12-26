import { FormEvent, useEffect, useRef, useState } from 'react'
import { Download, Search, X } from 'lucide-react'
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
  const [importStock, setImportStock] = useState<number>(20)
  const [importReorderLevel, setImportReorderLevel] = useState<number>(10)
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

  async function executeImport(e: FormEvent) {
    e.preventDefault()
    if (!importingProduct || busy) return
    setImportError('')
    setBusy(true)
    onError('')
    try {
      await api('/api/catalog/import', {
        method: 'POST',
        body: JSON.stringify({
          master_product_id: importingProduct.master_id,
          selling_price: importSellingPrice,
          purchase_price: importPurchasePrice,
          initial_stock: importStock,
          reorder_level: importReorderLevel,
          supplier_id: importSupplierId
        })
      })
      const importedName = importingProduct.product_name
      setImportingProduct(null)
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
        <div className="table-toolbar">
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
          <span style={{ fontSize: 13, color: '#64748b' }}>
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
                  <td colSpan={6} style={{ textAlign: 'center', padding: 30, color: '#64748b' }}>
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
                      {mp.description && (
                        <small style={{ display: 'block', color: '#64748b' }}>
                          {mp.description}
                        </small>
                      )}
                    </td>
                    <td>
                      <span style={{ fontFamily: 'monospace', fontSize: 12 }}>{mp.sku}</span>
                    </td>
                    <td>{mp.brand || 'Generic'}</td>
                    <td>{mp.category || 'General'}</td>
                    <td>
                      {mp.already_imported ? (
                        <span className="badge" style={{ background: '#e0f2fe', color: '#0369a1' }}>
                          ✓ In Store
                        </span>
                      ) : (
                        <span className="badge" style={{ background: '#f1f5f9', color: '#475569' }}>
                          Available to Import
                        </span>
                      )}
                    </td>
                    <td style={{ textAlign: 'right' }}>
                      {mp.already_imported ? (
                        <span style={{ fontSize: 12, color: '#94a3b8' }}>Imported</span>
                      ) : (
                        <button
                          type="button"
                          className="primary-button"
                          onClick={() => {
                            setImportingProduct(mp)
                            setImportSellingPrice(120)
                            setImportPurchasePrice(90)
                            setImportStock(25)
                            setImportReorderLevel(10)
                          }}
                          style={{ minHeight: 28, padding: '0 10px', fontSize: 12 }}
                        >
                          <Download size={13} style={{ marginRight: 4 }} />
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
          if (!busy) { setImportingProduct(null); setImportError('') }
        }}
        closeOnBackdrop={!busy}
        titleId="import-product-heading"
        className="max-w-[540px]!"
      >
        {importingProduct && (
          <>
            <div className="modal-header">
              <div>
                <p className="eyebrow">MASTER CATALOG IMPORT</p>
                <h2 id="import-product-heading">Import to Local Store</h2>
              </div>
              <button
                type="button"
                className="icon-button"
                aria-label="Close import modal"
                disabled={busy}
                onClick={() => setImportingProduct(null)}
              >
                <X size={17} />
              </button>
            </div>
            <form onSubmit={executeImport} style={{ display: 'grid', gap: 12 }}>
              <div
                style={{
                  background: '#f8fafc',
                  padding: 12,
                  borderRadius: 8,
                  border: '1px solid #e2e8f0'
                }}
              >
                <strong style={{ fontSize: 15, color: '#1e293b' }}>
                  {importingProduct.product_name}
                </strong>
                <div style={{ fontSize: 12, color: '#64748b', marginTop: 4 }}>
                  SKU: {importingProduct.sku} • Category: {importingProduct.category || 'General'}
                </div>
              </div>

              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
                <label>
                  Selling Price (₹)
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
                  Purchase / Cost Price (₹)
                  <input
                    type="number"
                    step="0.01"
                    min="0"
                    required
                    value={importPurchasePrice}
                    onChange={(e) => setImportPurchasePrice(Number(e.target.value))}
                  />
                </label>
              </div>

              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
                <label>
                  Initial Stock Quantity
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
                  Reorder Level Threshold
                  <input
                    type="number"
                    min="1"
                    required
                    value={importReorderLevel}
                    onChange={(e) => setImportReorderLevel(Number(e.target.value))}
                  />
                </label>
              </div>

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

              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 10 }}>
                <button
                  type="button"
                  className="secondary-button"
                  disabled={busy}
                  onClick={() => setImportingProduct(null)}
                >
                  Cancel
                </button>
                <button type="submit" className="primary-button" disabled={busy}>
                  {busy ? 'Importing…' : 'Confirm Import to Store'}
                </button>
              </div>
            </form>
          </>
        )}
      </Modal>
    </>
  )
}
