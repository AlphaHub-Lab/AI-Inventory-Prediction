import { handleTabNavigation } from '../lib/tabNavigation'
import { DragEvent, FormEvent, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  ArrowDownToLine,
  CheckCircle2,
  Download,
  FileUp,
  PackagePlus,
  Plus,
  Search,
  ShoppingCart,
  SlidersHorizontal,
  Trash2,
  Upload,
  X
} from 'lucide-react'
import { api } from '../lib/api'
import { escapeCsvCell, formatINR, localDate, safeDateLabel } from '../lib/format'
import Modal from '../components/Modal'
import { StatusBadge } from '../components/StatusBadge'
import type { Product, Supplier } from '../types'

type Category = { id: number; name: string }
type Tab = 'product' | 'sale' | 'adjust' | 'bulk'
const tabs: { key: Tab; label: string; icon: typeof PackagePlus }[] = [
  { key: 'product', label: 'Add product', icon: PackagePlus },
  { key: 'sale', label: 'Record sale', icon: ShoppingCart },
  { key: 'adjust', label: 'Stock adjustment', icon: SlidersHorizontal },
  { key: 'bulk', label: 'Bulk import', icon: FileUp }
]

const MAX_BULK_FILE_BYTES = 5 * 1024 * 1024
const HEADER_KEYWORDS = new Set([
  'sku',
  'product name',
  'product',
  'name',
  'category',
  'stock',
  'quantity',
  'selling price',
  'price',
  'unit price'
])

function detectDelimiter(line: string): ',' | '\t' {
  let commas = 0
  let tabs = 0
  let inQuotes = false
  for (let i = 0; i < line.length; i++) {
    const ch = line[i]
    if (inQuotes) {
      if (ch === '"') {
        if (line[i + 1] === '"') i++
        else inQuotes = false
      }
    } else if (ch === '"') {
      inQuotes = true
    } else if (ch === '\t') {
      tabs++
    } else if (ch === ',') {
      commas++
    }
  }
  return tabs > commas ? '\t' : ','
}

function parseDelimitedLine(line: string, delimiter: ',' | '\t'): string[] {
  const fields: string[] = []
  let current = ''
  let inQuotes = false
  for (let i = 0; i < line.length; i++) {
    const ch = line[i]
    if (inQuotes) {
      if (ch === '"') {
        if (line[i + 1] === '"') {
          current += '"'
          i++
        } else {
          inQuotes = false
        }
      } else {
        current += ch
      }
    } else if (ch === '"') {
      inQuotes = true
    } else if (ch === delimiter) {
      fields.push(current.trim())
      current = ''
    } else {
      current += ch
    }
  }
  fields.push(current.trim())
  return fields
}

type ParsedBulkRow = {
  rowNum: number
  productName: string
  categoryName: string
  categoryId: number | null
  stockRaw: string
  stock: number
  priceRaw: string
  price: number
  errors: string[]
  valid: boolean
}

function parseBulkText(rawText: string, categories: Category[]) {
  const rawLines = rawText
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)

  if (!rawLines.length) {
    return {
      delimiter: ',' as ',' | '\t',
      hasHeader: false,
      hasSkuColumn: false,
      rows: [] as ParsedBulkRow[],
      validCount: 0,
      invalidCount: 0
    }
  }

  const delimiter = detectDelimiter(rawLines[0])
  const splitRows = rawLines.map((line) => parseDelimitedLine(line, delimiter))
  const firstRowLower = splitRows[0].map((cell) => cell.toLowerCase())
  const headerHits = firstRowLower.filter((cell) => HEADER_KEYWORDS.has(cell)).length
  const hasHeader = headerHits >= 2
  const hasSkuColumn = hasHeader ? firstRowLower[0] === 'sku' : false
  const data = hasHeader ? splitRows.slice(1) : splitRows

  const rows: ParsedBulkRow[] = data.map((row, i) => {
    const rowNum = i + (hasHeader ? 2 : 1)
    const offset = hasSkuColumn ? 1 : 0
    const errors: string[] = []

    if (row.length < offset + 4) {
      return {
        rowNum,
        productName: row[offset] ?? '',
        categoryName: row[offset + 1] ?? '',
        categoryId: null,
        stockRaw: row[offset + 2] ?? '',
        stock: Number.NaN,
        priceRaw: row[offset + 3] ?? '',
        price: Number.NaN,
        errors: ['Expected Product Name, Category, Stock, and Selling Price.'],
        valid: false
      }
    }

    const productName = row[offset].trim()
    const categoryName = row[offset + 1].trim()
    const stockRaw = row[offset + 2].trim()
    const priceRaw = row[offset + 3].trim()
    const stock = stockRaw === '' ? Number.NaN : Number(stockRaw)
    const price = priceRaw === '' ? Number.NaN : Number(priceRaw)

    if (productName.length < 2) errors.push('Product name must be at least 2 characters.')
    const matchedCat = categories.find((c) => c.name.toLowerCase() === categoryName.toLowerCase())
    if (!matchedCat) errors.push(`Unknown category "${categoryName || '—'}".`)
    if (!Number.isFinite(stock) || stock < 0 || !Number.isInteger(stock)) {
      errors.push(`Invalid stock "${stockRaw}".`)
    }
    if (!Number.isFinite(price) || price <= 0) {
      errors.push(`Invalid selling price "${priceRaw}".`)
    }

    return {
      rowNum,
      productName,
      categoryName,
      categoryId: matchedCat ? matchedCat.id : null,
      stockRaw,
      stock,
      priceRaw,
      price,
      errors,
      valid: errors.length === 0
    }
  })

  const validCount = rows.filter((r) => r.valid).length
  return {
    delimiter,
    hasHeader,
    hasSkuColumn,
    rows,
    validCount,
    invalidCount: rows.length - validCount
  }
}

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}

export default function DataInputPage() {
  const [products, setProducts] = useState<Product[]>([])
  const [totalProducts, setTotalProducts] = useState<number>(0)
  const [categories, setCategories] = useState<Category[]>([])
  const [suppliers, setSuppliers] = useState<Supplier[]>([])
  const [tab, setTab] = useState<Tab>('product')
  const [adjustType, setAdjustType] = useState<'receipt' | 'waste' | 'adjustment'>('receipt')
  const [query, setQuery] = useState('')
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  // Bulk import state
  const [paste, setPaste] = useState('')
  const [selectedFileName, setSelectedFileName] = useState('')
  const [selectedFileSize, setSelectedFileSize] = useState(0)
  const [dragOver, setDragOver] = useState(false)
  const fileInputRef = useRef<HTMLInputElement>(null)

  // Edit modal state
  const [editingProduct, setEditingProduct] = useState<Product | null>(null)
  const [editName, setEditName] = useState('')
  const [editPrice, setEditPrice] = useState('')
  const [editServiceLevel, setEditServiceLevel] = useState('95')
  const [editError, setEditError] = useState('')

  async function load(pageSize = 100) {
    const [p, c, s] = await Promise.all([
      api<{ items: Product[]; total?: number }>(`/api/products?page_size=${pageSize}`),
      api<Category[]>('/api/categories'),
      api<Supplier[]>('/api/suppliers')
    ])
    const active = p.items.filter((item) => item.status !== 'archived')
    setProducts(active)
    setTotalProducts(typeof p.total === 'number' ? p.total : p.items.length)
    setCategories(c)
    setSuppliers(s)
  }

  useEffect(() => {
    let alive = true
    Promise.all([
      api<{ items: Product[]; total?: number }>('/api/products?page_size=100'),
      api<Category[]>('/api/categories'),
      api<Supplier[]>('/api/suppliers')
    ])
      .then(([p, c, s]) => {
        if (!alive) return
        setProducts(p.items.filter((item) => item.status !== 'archived'))
        setTotalProducts(typeof p.total === 'number' ? p.total : p.items.length)
        setCategories(c)
        setSuppliers(s)
      })
      .catch((e) => {
        if (alive) setError(e instanceof Error ? e.message : 'Unable to load catalog data.')
      })
    return () => {
      alive = false
    }
  }, [])

  const shown = useMemo(
    () =>
      products.filter((p) =>
        `${p.sku} ${p.name} ${p.category_name || ''} ${p.supplier_name || ''}`
          .toLowerCase()
          .includes(query.toLowerCase())
      ),
    [products, query]
  )

  const parsedBulk = useMemo(() => parseBulkText(paste, categories), [paste, categories])

  function start() {
    setBusy(true)
    setError('')
    setNotice('')
  }
  async function done(message: string) {
    await load()
    setNotice(message)
    setBusy(false)
  }
  function fail(e: unknown) {
    setError(e instanceof Error ? e.message : 'The change could not be saved.')
    setBusy(false)
  }

  async function handleBulkFile(file: File) {
    setError('')
    const lowerName = file.name.toLowerCase()
    if (!lowerName.endsWith('.csv') && !lowerName.endsWith('.tsv') && !lowerName.endsWith('.txt')) {
      setError('Please upload a .csv, .tsv, or .txt file.')
      return
    }
    if (file.size === 0) {
      setError(`File "${file.name}" is empty.`)
      return
    }
    if (file.size > MAX_BULK_FILE_BYTES) {
      setError(`File "${file.name}" exceeds the 5 MB limit.`)
      return
    }
    try {
      const content = await file.text()
      setPaste(content)
      setSelectedFileName(file.name)
      setSelectedFileSize(file.size)
      setNotice(`Loaded "${file.name}". Review the preview below before importing.`)
    } catch {
      setError(`Could not read "${file.name}".`)
    }
  }

  function handleDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault()
    setDragOver(false)
    const file = e.dataTransfer.files?.[0]
    if (file) void handleBulkFile(file)
  }

  function clearBulkFile() {
    setSelectedFileName('')
    setSelectedFileSize(0)
    setPaste('')
    if (fileInputRef.current) fileInputRef.current.value = ''
  }

  function downloadCsvTemplate() {
    const sampleCat1 = categories[0]?.name || 'Grains'
    const sampleCat2 = categories[1]?.name || sampleCat1
    const csvLines = [
      'Product Name,Category,Stock,Selling Price',
      `${escapeCsvCell('Basmati Rice 5kg')},${escapeCsvCell(sampleCat1)},42,185.00`,
      `${escapeCsvCell('Whole Wheat Flour 1kg')},${escapeCsvCell(sampleCat2)},25,58.00`
    ]
    const blob = new Blob([csvLines.join('\n')], { type: 'text/csv;charset=utf-8;' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = 'stockwise-bulk-import-template.csv'
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
    URL.revokeObjectURL(url)
  }

  async function createProduct(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    start()
    const formElement = e.currentTarget
    const f = new FormData(formElement)
    const minimum = Number(f.get('minimum'))
    const serviceLevel = Number(f.get('service_level'))
    const costRaw = String(f.get('cost') ?? '').trim()
    const purchasePrice = costRaw === '' ? undefined : Number(costRaw)
    if (purchasePrice !== undefined && (!Number.isFinite(purchasePrice) || purchasePrice < 0)) {
      fail(new Error('Unit cost price must be a non-negative number.'))
      return
    }
    try {
      const created = await api<{ sku: string }>('/api/products', {
        method: 'POST',
        body: JSON.stringify({
          name: String(f.get('name')).trim(),
          category_id: Number(f.get('category')),
          supplier_id: String(f.get('supplier')),
          price: Number(f.get('price')),
          ...(purchasePrice !== undefined ? { purchase_price: purchasePrice } : {}),
          current_stock: Number(f.get('stock')),
          minimum_stock: minimum,
          maximum_stock: Math.max(200, Number(f.get('stock'))),
          reorder_point: minimum,
          safety_stock: minimum,
          target_service_level: serviceLevel / 100,
          lead_time_days: 3,
          unit: 'unit',
          status: 'active'
        })
      })
      formElement.reset()
      await done(`Product added with SKU ${created.sku}.`)
    } catch (err) {
      fail(err)
    }
  }

  async function recordSale(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    start()
    const formElement = e.currentTarget
    const f = new FormData(formElement)
    try {
      await api('/api/sales', {
        method: 'POST',
        body: JSON.stringify({
          product_id: Number(f.get('product')),
          quantity_sold: Number(f.get('quantity')),
          unit_price: Number(f.get('price')),
          date: f.get('date'),
          channel: f.get('channel'),
          location: 'Main Store'
        })
      })
      formElement.reset()
      await done('Sale recorded. Stock and revenue have been updated.')
    } catch (err) {
      fail(err)
    }
  }

  async function adjustStock(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    start()
    const formElement = e.currentTarget
    const f = new FormData(formElement)
    const type = String(f.get('type'))
    let delta = Number(f.get('delta'))
    if (!Number.isFinite(delta) || delta === 0) {
      fail(new Error('Quantity delta must be a non-zero number.'))
      return
    }
    if (type === 'waste') delta = -Math.abs(delta)
    else if (type === 'receipt') delta = Math.abs(delta)
    try {
      await api(`/api/inventory/${Number(f.get('product'))}/adjust`, {
        method: 'POST',
        body: JSON.stringify({
          quantity_delta: delta,
          transaction_type: type,
          note: String(f.get('notes') || '')
        })
      })
      formElement.reset()
      setAdjustType('receipt')
      await done('Stock adjustment recorded in the audit log.')
    } catch (err) {
      fail(err)
    }
  }

  async function importRows(e: FormEvent) {
    e.preventDefault()
    start()
    if (!paste.trim()) {
      fail(new Error('Upload a CSV/TSV file or paste at least one product row.'))
      return
    }
    if (!parsedBulk.rows.length) {
      fail(new Error('No product rows found after the header row.'))
      return
    }
    if (!categories.length || !suppliers.length) {
      fail(new Error('Add at least one category and supplier before importing products.'))
      return
    }

    let imported = 0
    const rowErrors: string[] = []
    for (const row of parsedBulk.rows) {
      if (!row.valid || row.categoryId === null) {
        rowErrors.push(`Row ${row.rowNum}: ${row.errors.join(' ')}`)
        continue
      }
      try {
        await api('/api/products', {
          method: 'POST',
          body: JSON.stringify({
            name: row.productName,
            category_id: row.categoryId,
            supplier_id: String(suppliers[0].id),
            price: row.price,
            current_stock: row.stock,
            minimum_stock: 10,
            maximum_stock: Math.max(200, row.stock),
            reorder_point: 10,
            safety_stock: 10,
            lead_time_days: 3,
            unit: 'unit',
            status: 'active'
          })
        })
        imported++
      } catch (err) {
        rowErrors.push(`Row ${row.rowNum}: ${err instanceof Error ? err.message : 'failed to save'}.`)
      }
    }

    await load()
    setBusy(false)
    if (imported > 0) {
      setNotice(
        `${imported} product${imported === 1 ? '' : 's'} imported.${rowErrors.length ? ` ${rowErrors.length} row(s) skipped.` : ''}`
      )
    }
    if (rowErrors.length > 0) {
      setError(
        rowErrors.slice(0, 6).join(' ') + (rowErrors.length > 6 ? ` (+${rowErrors.length - 6} more)` : '')
      )
    } else if (imported > 0) {
      clearBulkFile()
    }
  }

  async function quickRestock(product: Product) {
    start()
    try {
      await api(`/api/inventory/${product.id}/adjust`, {
        method: 'POST',
        body: JSON.stringify({ quantity_delta: 10, transaction_type: 'receipt', note: 'Quick +10 restock' })
      })
      await done(`${product.name} restocked by 10 units.`)
    } catch (err) {
      fail(err)
    }
  }

  async function archive(product: Product) {
    if (!window.confirm(`Archive ${product.name}?`)) return
    start()
    try {
      await api(`/api/products/${product.id}`, { method: 'DELETE' })
      await done(`${product.name} archived.`)
    } catch (err) {
      fail(err)
    }
  }

  function openEditModal(product: Product) {
    setEditError('')
    setEditingProduct(product)
    setEditName(product.name)
    setEditPrice(String(product.price))
    setEditServiceLevel(String(Math.round((product.target_service_level ?? 0.95) * 1000) / 10))
  }

  async function saveEditProduct(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    if (!editingProduct || busy) return
    setEditError('')
    const trimmedName = editName.trim()
    const numericPrice = Number(editPrice)
    const numericService = Number(editServiceLevel)
    if (trimmedName.length < 2) {
      setEditError('Product name must be at least 2 characters.')
      return
    }
    if (!Number.isFinite(numericPrice) || numericPrice <= 0) {
      setEditError('Selling price must be greater than zero.')
      return
    }
    if (!Number.isFinite(numericService) || numericService < 50 || numericService > 99.9) {
      setEditError('Target service level must be between 50% and 99.9%.')
      return
    }
    setBusy(true)
    try {
      await api(`/api/products/${editingProduct.id}`, {
        method: 'PUT',
        body: JSON.stringify({
          sku: editingProduct.sku,
          name: trimmedName,
          category_id: editingProduct.category_id,
          supplier_id: editingProduct.supplier_id,
          price: numericPrice,
          ...(editingProduct.purchase_price !== undefined ? { purchase_price: editingProduct.purchase_price } : {}),
          ...(editingProduct.mrp !== undefined ? { mrp: editingProduct.mrp } : {}),
          current_stock: editingProduct.current_stock,
          minimum_stock: editingProduct.minimum_stock ?? 0,
          maximum_stock: editingProduct.maximum_stock ?? 200,
          reorder_point: editingProduct.reorder_point,
          safety_stock: editingProduct.safety_stock ?? 0,
          target_service_level: numericService / 100,
          lead_time_days: editingProduct.lead_time_days ?? 3,
          unit: editingProduct.unit,
          status: editingProduct.status,
          expiry_date: editingProduct.expiry_date ?? null,
          generic_name: editingProduct.generic_name ?? null,
          dosage_form: editingProduct.dosage_form ?? null,
          strength: editingProduct.strength ?? null,
          manufacturer: editingProduct.manufacturer ?? null,
          prescription_required: Boolean(editingProduct.prescription_required),
          is_weight_based: Boolean(editingProduct.is_weight_based),
          weight_unit: editingProduct.is_weight_based ? editingProduct.weight_unit ?? null : null,
          default_weight_g: editingProduct.is_weight_based ? editingProduct.default_weight_g ?? null : null,
          weight_increment_g: editingProduct.is_weight_based ? editingProduct.weight_increment_g ?? null : null,
          minimum_weight_g: editingProduct.is_weight_based ? editingProduct.minimum_weight_g ?? null : null,
          maximum_weight_g: editingProduct.is_weight_based ? editingProduct.maximum_weight_g ?? null : null,
          weight_stock_g: editingProduct.is_weight_based ? editingProduct.weight_stock_g ?? null : null
        })
      })
      setEditingProduct(null)
      setEditError('')
      await done('Product updated.')
    } catch (err) {
      setEditError(err instanceof Error ? err.message : 'The change could not be saved.')
      setBusy(false)
    }
  }

  return (
    <div className="data-studio">
      <header className="page-header">
        <div>
          <p className="eyebrow">CATALOG OPERATIONS</p>
          <h1>Data Input &amp; Management</h1>
          <p>Add products, record sales, and keep every stock movement traceable.</p>
        </div>
      </header>

      {notice && (
        <div
          className="insight-strip"
          role="status"
          style={{ margin: 0, justifyContent: 'space-between', alignItems: 'center' }}
        >
          <span>{notice}</span>
          <button
            type="button"
            className="icon-button"
            aria-label="Dismiss notice"
            onClick={() => setNotice('')}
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

      <section className="studio-workspace">
        <div
          className="studio-tabs"
          role="tablist"
          onKeyDown={handleTabNavigation}
          aria-label="Data actions"
        >
          {tabs.map(({ key, label, icon: Icon }) => (
            <button
              type="button"
              key={key}
              id={`studio-tab-${key}`}
              role="tab"
              aria-selected={tab === key}
              aria-controls={`studio-panel-${key}`}
              className={tab === key ? 'studio-tab active' : 'studio-tab'}
              onClick={() => {
                setTab(key)
                setError('')
                setNotice('')
              }}
            >
              <Icon size={16} />
              <span>{label}</span>
            </button>
          ))}
        </div>

        <div className="studio-form-area">
          {tab === 'product' && (
            <form
              role="tabpanel"
              id="studio-panel-product"
              aria-labelledby="studio-tab-product"
              onSubmit={createProduct}
            >
              <div className="form-title">
                <div>
                  <h2>Add a product</h2>
                  <p>New catalog records are available immediately across Stockwise.</p>
                </div>
              </div>
              <div className="form-grid studio-fields">
                <label>
                  Product name
                  <input name="name" placeholder="e.g. Basmati Rice" required minLength={2} />
                </label>
                <label>
                  SKU
                  <input
                    value="Generated automatically on save"
                    readOnly
                    aria-label="SKU generated automatically"
                  />
                </label>
                <label>
                  Category
                  <select name="category" required>
                    {categories.map((c) => (
                      <option value={c.id} key={c.id}>
                        {c.name}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Supplier
                  <select name="supplier" required>
                    {suppliers.map((s) => (
                      <option value={String(s.id)} key={String(s.id)}>
                        {s.name}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Unit cost price (₹)
                  <input name="cost" type="number" min="0" step="0.01" placeholder="0.00" />
                </label>
                <label>
                  Selling price (₹)
                  <input name="price" type="number" min="0.01" step="0.01" required placeholder="0.00" />
                </label>
                <label>
                  Initial stock quantity
                  <input name="stock" type="number" min="0" required defaultValue="0" />
                </label>
                <label>
                  Minimum reorder threshold
                  <input name="minimum" type="number" min="0" required defaultValue="10" />
                </label>
                <label>
                  Target service level (%)
                  <input
                    name="service_level"
                    type="number"
                    min="50"
                    max="99.9"
                    step="0.1"
                    defaultValue="95"
                    required
                  />
                  <small>
                    Higher targets reserve more safety stock when sales history supports the estimate.
                  </small>
                </label>
              </div>
              <div className="form-footer">
                <span>Fields marked by the browser as required must be completed.</span>
                <button type="submit" className="primary-button" disabled={busy}>
                  <PackagePlus size={16} />
                  {busy ? 'Saving…' : 'Save product'}
                </button>
              </div>
            </form>
          )}

          {tab === 'sale' && (
            <form
              role="tabpanel"
              id="studio-panel-sale"
              aria-labelledby="studio-tab-sale"
              onSubmit={recordSale}
            >
              <div className="form-title">
                <div>
                  <h2>Record a sales transaction</h2>
                  <p>Sale quantities are deducted from available stock automatically.</p>
                </div>
              </div>
              <div className="form-grid studio-fields">
                <label className="field-wide">
                  Product
                  <select name="product" required>
                    {products.map((p) => (
                      <option value={p.id} key={p.id}>
                        {p.name} · {p.current_stock} available
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Quantity sold
                  <input name="quantity" type="number" min="1" required defaultValue="1" />
                </label>
                <label>
                  Unit sale price (₹)
                  <input name="price" type="number" min="0.01" step="0.01" required />
                </label>
                <label>
                  Payment / channel
                  <select name="channel">
                    <option value="store">Retail store</option>
                    <option value="online">Online</option>
                    <option value="wholesale">Wholesale</option>
                    <option value="marketplace">Marketplace</option>
                  </select>
                </label>
                <label>
                  Date
                  <input name="date" type="date" defaultValue={localDate(new Date())} required />
                </label>
              </div>
              <div className="form-footer">
                <span>Revenue and daily sales charts refresh from the saved transaction.</span>
                <button type="submit" className="primary-button" disabled={busy}>
                  <ShoppingCart size={16} />
                  {busy ? 'Saving…' : 'Record sale'}
                </button>
              </div>
            </form>
          )}

          {tab === 'adjust' && (
            <form
              role="tabpanel"
              id="studio-panel-adjust"
              aria-labelledby="studio-tab-adjust"
              onSubmit={adjustStock}
            >
              <div className="form-title">
                <div>
                  <h2>Stock adjustment &amp; audit</h2>
                  <p>Adjustments are saved with a reason and note in the inventory log.</p>
                </div>
              </div>
              <div className="form-grid studio-fields">
                <label className="field-wide">
                  Product
                  <select name="product" required>
                    {products.map((p) => (
                      <option value={p.id} key={p.id}>
                        {p.name} · {p.current_stock} available
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Adjustment type
                  <select
                    name="type"
                    value={adjustType}
                    onChange={(e) => setAdjustType(e.target.value as 'receipt' | 'waste' | 'adjustment')}
                  >
                    <option value="receipt">Received shipment</option>
                    <option value="waste">Damaged / expired</option>
                    <option value="adjustment">Stock count correction</option>
                  </select>
                </label>
                <label>
                  Quantity delta
                  <input
                    name="delta"
                    type="number"
                    min={adjustType === 'adjustment' ? undefined : 1}
                    required
                    placeholder={
                      adjustType === 'adjustment' ? 'e.g. +5 or -3' : 'Quantity to add or remove'
                    }
                  />
                </label>
                <label className="field-wide">
                  Notes
                  <input name="notes" maxLength={500} placeholder="Reason, reference, or audit note" />
                </label>
              </div>
              <div className="form-footer">
                <span>
                  Received adds stock; damaged or expired removes stock; count corrections accept positive
                  or negative non-zero values.
                </span>
                <button type="submit" className="primary-button" disabled={busy}>
                  <SlidersHorizontal size={16} />
                  {busy ? 'Saving…' : 'Save adjustment'}
                </button>
              </div>
            </form>
          )}

          {tab === 'bulk' && (
            <form
              role="tabpanel"
              id="studio-panel-bulk"
              aria-labelledby="studio-tab-bulk"
              onSubmit={importRows}
              style={{ display: 'grid', gap: 14 }}
            >
              <div className="form-title" style={{ marginBottom: 0 }}>
                <div>
                  <h2>Bulk CSV / TSV Import</h2>
                  <p>
                    Upload a CSV or TSV spreadsheet file, or paste rows below. Delimiter (comma or tab) is
                    detected automatically.
                  </p>
                </div>
                <button
                  type="button"
                  className="secondary-button"
                  onClick={downloadCsvTemplate}
                  style={{ minHeight: 34 }}
                >
                  <Download size={15} />
                  Download CSV Template
                </button>
              </div>

              <div
                onDragOver={(e) => {
                  e.preventDefault()
                  setDragOver(true)
                }}
                onDragLeave={() => setDragOver(false)}
                onDrop={handleDrop}
                style={{
                  border: `2px dashed ${dragOver ? '#0f766e' : '#cfdcd5'}`,
                  background: dragOver ? '#eaf7f0' : '#f8fbf9',
                  borderRadius: 10,
                  padding: '20px 18px',
                  display: 'flex',
                  flexWrap: 'wrap',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 12,
                  transition: 'border-color 0.15s ease, background 0.15s ease'
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
                  <span
                    className="kpi-icon"
                    style={{ width: 40, height: 40, background: '#eaf7f0', color: '#0f766e' }}
                  >
                    <Upload size={19} />
                  </span>
                  <div>
                    <strong style={{ display: 'block', fontSize: 13, color: '#17382e' }}>
                      {selectedFileName
                        ? `${selectedFileName} (${formatFileSize(selectedFileSize)})`
                        : 'Drag & drop a CSV / TSV / TXT file here'}
                    </strong>
                    <small className="subtle-text" style={{ fontSize: 12 }}>
                      {selectedFileName
                        ? `Auto-detected ${parsedBulk.delimiter === '\t' ? 'Tab (TSV)' : 'Comma (CSV)'} delimiter · Edit rows below anytime`
                        : 'Max 5 MB · Columns: Product Name, Category, Stock, Selling Price'}
                    </small>
                  </div>
                </div>

                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <input
                    ref={fileInputRef}
                    id="bulk-csv-file-input"
                    type="file"
                    accept=".csv,.tsv,.txt"
                    className="sr-only"
                    onChange={(e) => {
                      const file = e.target.files?.[0]
                      e.target.value = ''
                      if (file) void handleBulkFile(file)
                    }}
                  />
                  <label
                    htmlFor="bulk-csv-file-input"
                    className="secondary-button"
                    style={{ cursor: 'pointer', minHeight: 35 }}
                  >
                    <Upload size={15} />
                    Upload CSV / TSV File
                  </label>
                  {selectedFileName && (
                    <button
                      type="button"
                      className="secondary-button"
                      aria-label="Clear selected file"
                      style={{ minHeight: 35 }}
                      onClick={clearBulkFile}
                    >
                      <X size={14} />
                      Clear
                    </button>
                  )}
                </div>
              </div>

              {parsedBulk.rows.length > 0 && (
                <div className="panel table-panel" style={{ boxShadow: 'none' }}>
                  <div className="table-toolbar" style={{ flexWrap: 'wrap', gap: 8 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                      <strong style={{ color: '#17382e', fontSize: 13 }}>
                        Live Preview (showing first {Math.min(5, parsedBulk.rows.length)} of{' '}
                        {parsedBulk.rows.length} rows)
                      </strong>
                      <span className="badge active" style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                        <CheckCircle2 size={11} />
                        {parsedBulk.validCount} valid
                      </span>
                      {parsedBulk.invalidCount > 0 && (
                        <span className="badge medium" style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                          <AlertTriangle size={11} />
                          {parsedBulk.invalidCount} warning{parsedBulk.invalidCount === 1 ? '' : 's'}
                        </span>
                      )}
                    </div>
                    <span className="subtle-text">
                      Delimiter: {parsedBulk.delimiter === '\t' ? 'Tab (TSV)' : 'Comma (CSV)'}
                      {parsedBulk.hasHeader ? ' · Header detected' : ''}
                    </span>
                  </div>
                  <div className="table-wrap">
                    <table>
                      <thead>
                        <tr>
                          <th>Row</th>
                          <th>Product Name</th>
                          <th>Category</th>
                          <th>Stock</th>
                          <th>Selling Price</th>
                          <th>Check</th>
                        </tr>
                      </thead>
                      <tbody>
                        {parsedBulk.rows.slice(0, 5).map((r) => (
                          <tr key={r.rowNum}>
                            <td>{r.rowNum}</td>
                            <td>
                              <strong>{r.productName || '—'}</strong>
                            </td>
                            <td>{r.categoryName || '—'}</td>
                            <td>{r.stockRaw || '—'}</td>
                            <td>{Number.isFinite(r.price) ? formatINR(r.price) : r.priceRaw || '—'}</td>
                            <td>
                              {r.valid ? (
                                <span className="badge active">Ready</span>
                              ) : (
                                <span className="badge low" title={r.errors.join(' ')}>
                                  {r.errors[0]}
                                </span>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              <label className="bulk-label">
                CSV / TSV data (editable)
                <textarea
                  value={paste}
                  onChange={(e) => setPaste(e.target.value)}
                  rows={6}
                  placeholder={'Product Name,Category,Stock,Selling Price\nBasmati Rice,Grains,42,185.00'}
                  required
                />
              </label>
              <div className="form-footer" style={{ marginTop: 0 }}>
                <span>
                  Column order: Product Name, Category, Stock, Selling Price. Legacy leading SKU column is
                  accepted; SKUs are generated automatically.
                </span>
                <button type="submit" className="primary-button" disabled={busy}>
                  <ArrowDownToLine size={16} />
                  {busy
                    ? 'Importing…'
                    : parsedBulk.validCount > 0
                    ? `Import ${parsedBulk.validCount} Product${parsedBulk.validCount === 1 ? '' : 's'}`
                    : 'Import Products'}
                </button>
              </div>
            </form>
          )}
        </div>
      </section>

      <section className="panel table-panel studio-table-panel">
        <div className="table-toolbar">
          <div>
            <strong>Current inventory</strong>
            <small>
              {shown.length} shown
              {totalProducts > products.length
                ? ` of ${totalProducts} total (load Products page for full pagination)`
                : ' · live catalog'}
            </small>
          </div>
          <label className="search">
            <Search size={16} />
            <input
              aria-label="Search inventory"
              placeholder="Search SKU, product, category, supplier"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </label>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>SKU</th>
                <th>Product name</th>
                <th>Category</th>
                <th>Supplier</th>
                <th>Stock level</th>
                <th>Expiry date</th>
                <th>Status</th>
                <th>Unit price</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((p) => {
                const low =
                  !p.is_weight_based && p.reorder_point > 0 && p.current_stock * 5 < p.reorder_point
                return (
                  <tr key={p.id}>
                    <td className="sku-cell">{p.sku}</td>
                    <td>
                      <strong>{p.name}</strong>
                    </td>
                    <td>{p.category_name || '—'}</td>
                    <td>{p.supplier_name || '—'}</td>
                    <td>
                      {p.current_stock} {p.unit}
                    </td>
                    <td>{safeDateLabel(p.expiry_date)}</td>
                    <td>
                      <StatusBadge value={low ? 'LOW' : p.status} />
                    </td>
                    <td>{formatINR(p.price)}</td>
                    <td>
                      <div className="row-actions">
                        <button
                          type="button"
                          className="row-action"
                          title="Edit product name and selling price"
                          aria-label={`Edit ${p.name}`}
                          onClick={() => openEditModal(p)}
                        >
                          Edit
                        </button>
                        <button
                          type="button"
                          className="row-action restock-action"
                          title="Quick +10 restock"
                          onClick={() => quickRestock(p)}
                          disabled={busy}
                        >
                          <Plus size={13} />
                          +10
                        </button>
                        <button
                          type="button"
                          className="row-action delete-action"
                          title="Archive product"
                          aria-label={`Delete ${p.name}`}
                          onClick={() => archive(p)}
                          disabled={busy}
                        >
                          <Trash2 size={14} />
                        </button>
                      </div>
                    </td>
                  </tr>
                )
              })}
              {!shown.length && (
                <tr>
                  <td colSpan={9} className="empty-row">
                    No matching products.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      <Modal
        open={Boolean(editingProduct)}
        error={editError}
        onClose={() => {
          if (!busy) {
            setEditingProduct(null)
            setEditError('')
          }
        }}
        closeOnBackdrop={!busy}
        title="Edit Product"
        titleId="edit-product-heading"
        className="max-w-[520px]"
      >
        {editingProduct && (
          <form onSubmit={saveEditProduct} style={{ display: 'grid', gap: 12 }}>
            <div
              className="form-grid"
              style={{ gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', margin: '2px 0' }}
            >
              <label style={{ gridColumn: '1 / -1' }}>
                Product name
                <input
                  value={editName}
                  onChange={(e) => setEditName(e.target.value)}
                  required
                  minLength={2}
                />
              </label>
              <label>
                Selling price (₹{editingProduct.is_weight_based ? ` / ${editingProduct.weight_unit || 'kg'}` : ''})
                <input
                  type="number"
                  step="0.01"
                  min="0.01"
                  value={editPrice}
                  onChange={(e) => setEditPrice(e.target.value)}
                  required
                />
              </label>
              <label>
                Target service level (%)
                <input
                  type="number"
                  step="0.1"
                  min="50"
                  max="99.9"
                  value={editServiceLevel}
                  onChange={(e) => setEditServiceLevel(e.target.value)}
                  required
                />
              </label>
            </div>
            <p className="subtle-text" style={{ margin: 0, fontSize: 12 }}>
              SKU ({editingProduct.sku}), stock balance, weight settings, and supplier details will be preserved.
            </p>
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
              <button
                type="button"
                className="secondary-button"
                disabled={busy}
                onClick={() => {
                  setEditingProduct(null)
                  setEditError('')
                }}
              >
                Cancel
              </button>
              <button type="submit" className="primary-button" disabled={busy}>
                {busy ? 'Saving…' : 'Save changes'}
              </button>
            </div>
          </form>
        )}
      </Modal>
    </div>
  )
}
