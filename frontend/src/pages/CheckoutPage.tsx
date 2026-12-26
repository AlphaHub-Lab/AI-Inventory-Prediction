import { parseApiDate } from '../lib/format'
import { useEffect, useMemo, useRef, useState } from 'react'
import { CheckCircle2, Download, Minus, Plus, Printer, Search, ShoppingBag, Trash2, X } from 'lucide-react'
import { api } from '../lib/api'
import type { User } from '../types'

type Product = { id: number; name: string; sku: string; price: number; stock: number; expiry_date: string | null; batch_number: string | null; category_is_grocery: boolean; is_weight_based: boolean; weight_unit: 'kg' | 'g'; default_weight_g: number; weight_increment_g: number; minimum_weight_g: number; maximum_weight_g: number; weight_stock_g: number | null }
type CartLine = { product: Product; quantity: number; sellingPrice: number; selectedWeightG?: number; weightUnit?: 'kg' | 'g'; weightDraft?: string; weightError?: string }
type Invoice = { invoice_id: string; customer: { name: string; phone: string | null; customer_id: string | null; prescribed_by?: string | null; address?: string | null }; business: { name: string; address: string | null; phone: string | null; email: string | null }; items: { product_id: number; name: string; sku: string; quantity: number; unit_price: number; total: number; selected_weight_g?: number | null; weight_unit?: 'kg' | 'g' | null }[]; subtotal: number; discount: number; tax: number; total: number; payment_method: string; payment_status: string; created_at: string }
type CustomerHistory = { invoice_id: string; customer_name: string; created_at: string; total: number; items: { name: string; quantity: number; total: number }[] }
const money = (value: number) => new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 2 }).format(value)
const toPaise = (rupees: number) => Math.round((Number.isFinite(rupees) ? rupees : 0) * 100)
const formatWeight = (grams: number, unit: 'kg' | 'g') => unit === 'kg' ? String(Number((grams / 1000).toFixed(3))) : String(grams)
const toGrams = (value: number, unit: 'kg' | 'g') => Math.round(value * (unit === 'kg' ? 1000 : 1))
const weightedTotalPaise = (pricePerKg: number, grams: number) => Math.round((toPaise(pricePerKg) * grams) / 1000)
function getSavedCart(): CartLine[] {
  try {
    const value: unknown = JSON.parse(sessionStorage.getItem('inventory_checkout_cart') || '[]')
    if (!Array.isArray(value)) return []
    const seen = new Set<number>()
    const clean: CartLine[] = []
    for (const raw of value) {
      if (!raw || typeof raw !== 'object') continue
      const line = raw as Partial<CartLine> & { product?: Partial<Product> }
      const prod = line.product
      if (
        !prod ||
        typeof prod.id !== 'number' ||
        !Number.isFinite(prod.id) ||
        typeof prod.name !== 'string' ||
        !prod.name.trim() ||
        typeof prod.price !== 'number' ||
        !Number.isFinite(prod.price) ||
        prod.price < 0 ||
        seen.has(prod.id)
      ) continue
      const isWeight = Boolean(prod.is_weight_based)
      const quantity = Number(line.quantity)
      if (!Number.isFinite(quantity) || quantity <= 0 || !Number.isInteger(quantity)) continue
      if (isWeight) {
        if (typeof line.selectedWeightG !== 'number' || !Number.isFinite(line.selectedWeightG) || line.selectedWeightG <= 0) continue
      } else if (typeof prod.stock !== 'number' || !Number.isFinite(prod.stock) || prod.stock < 0) {
        continue
      }
      const rawSellingPrice = Number(line.sellingPrice)
      const sellingPrice = Number.isFinite(rawSellingPrice) && rawSellingPrice >= 0 ? rawSellingPrice : prod.price
      seen.add(prod.id)
      clean.push({ ...(line as CartLine), quantity, sellingPrice })
    }
    return clean
  } catch { return [] }
}

function validateWeightInput(value: string, unit: 'kg' | 'g', product: Product) {
  const numeric = Number(value)
  const grams = toGrams(numeric, unit)
  const available = product.weight_stock_g || 0
  let weightError = ''
  if (value.trim() === '' || !Number.isFinite(numeric)) weightError = 'Enter a numeric weight.'
  else if (grams <= 0) weightError = 'Weight must be greater than zero.'
  else if (grams < product.minimum_weight_g) weightError = `Minimum is ${product.minimum_weight_g} g.`
  else if (grams > product.maximum_weight_g) weightError = `Maximum is ${product.maximum_weight_g} g.`
  else if (grams > available) weightError = `Only ${available} g is available.`
  return { grams, weightError }
}

export default function CheckoutPage({ currentUser }: { currentUser: User }) {
  const [query, setQuery] = useState('')
  const [products, setProducts] = useState<Product[]>([])
  const [cart, setCart] = useState<CartLine[]>(getSavedCart)
  const [discountRate, setDiscountRate] = useState(0)
  const [customDiscount, setCustomDiscount] = useState('')
  const [taxDraft, setTaxDraft] = useState('0')
  const [customerName, setCustomerName] = useState('')
  const [customerPhone, setCustomerPhone] = useState('')
  const [customerId, setCustomerId] = useState('')
  const [doctor, setDoctor] = useState('')
  const [customerAddress, setCustomerAddress] = useState('')
  const [paymentOpen, setPaymentOpen] = useState(false)
  const [paymentMethod, setPaymentMethod] = useState('cash')
  const [amountReceived, setAmountReceived] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const searchErrorActiveRef = useRef(false)
  const tax = useMemo(() => {
    if (taxDraft.trim() === '') return 0
    const parsed = Number(taxDraft)
    return Number.isFinite(parsed) && parsed >= 0 ? parsed : 0
  }, [taxDraft])
  const [invoice, setInvoice] = useState<Invoice | null>(null)
  const [customerHistory, setCustomerHistory] = useState<CustomerHistory[]>([])
  const [receiptView, setReceiptView] = useState<'consumer' | 'business'>('consumer')
  const isMedical = currentUser.business_type === 'medical'
  const canEditPrice = currentUser.role === 'business_owner' || currentUser.role === 'admin'

  useEffect(() => {
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      api<Product[]>(`/api/checkout/products?q=${encodeURIComponent(query)}`, { signal: controller.signal })
        .then(items => {
          if (controller.signal.aborted) return
          const seen = new Set<number>()
          const uniqueItems = items.filter(p => { if (seen.has(p.id)) return false; seen.add(p.id); return true })
          setProducts(uniqueItems)
          if (searchErrorActiveRef.current) {
            setError('')
            searchErrorActiveRef.current = false
          }
          setCart(current => current.map(line => {
            const fresh = uniqueItems.find(product => product.id === line.product.id)
            if (!fresh) return line
            const next = { ...line, product: fresh }
            if (fresh.is_weight_based && (line.selectedWeightG || 0) > (fresh.weight_stock_g || 0)) {
              next.weightError = `Only ${fresh.weight_stock_g || 0} g is currently available.`
            }
            return next
          }))
        })
        .catch(err => {
          if (!controller.signal.aborted) {
            searchErrorActiveRef.current = true
            setError(err instanceof Error ? err.message : 'Unable to load products.')
          }
        })
    }, query ? 200 : 0)
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [query])

  useEffect(() => {
    const phone = customerPhone.trim()
    if (phone.replace(/\D/g, '').length < 5) { setCustomerHistory([]); return }
    const controller = new AbortController()
    const timer = window.setTimeout(() => api<CustomerHistory[]>(`/api/checkout/customer-history?phone=${encodeURIComponent(phone)}`, { signal: controller.signal })
      .then(rows => { if (!controller.signal.aborted) setCustomerHistory(rows) })
      .catch(() => { if (!controller.signal.aborted) setCustomerHistory([]) }), 350)
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [customerPhone])

  useEffect(() => {
    sessionStorage.setItem('inventory_checkout_cart', JSON.stringify(cart))
  }, [cart])

  useEffect(() => {
    if (!paymentOpen) return
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !busy) setPaymentOpen(false)
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [paymentOpen, busy])

  const filteredProducts = useMemo(
    () => products.filter(p => !query || `${p.name} ${p.sku}`.toLowerCase().includes(query.toLowerCase())),
    [products, query]
  )

  const subtotalPaise = useMemo(() => cart.reduce((sum, line) => sum + (
    line.product.is_weight_based
      ? (line.weightError ? 0 : weightedTotalPaise(line.sellingPrice ?? line.product.price, line.selectedWeightG || 0))
      : toPaise(line.sellingPrice ?? line.product.price) * line.quantity
  ), 0), [cart])
  const discountPaise = Math.min(subtotalPaise, Math.round((subtotalPaise * discountRate) / 100))
  const taxPaise = Math.max(0, toPaise(tax))
  const grandTotalPaise = Math.max(0, subtotalPaise - discountPaise + taxPaise)

  const actualSubtotal = subtotalPaise / 100
  const discount = discountPaise / 100
  const grandTotal = grandTotalPaise / 100

  const amountReceivedPaise = amountReceived.trim() === '' || !Number.isFinite(Number(amountReceived))
    ? NaN
    : Math.round(Number(amountReceived) * 100)
  const changeDuePaise = Number.isFinite(amountReceivedPaise) ? Math.max(0, amountReceivedPaise - grandTotalPaise) : 0
  const hasInvalidWeight = cart.some(line => line.product.is_weight_based && Boolean(line.weightError))

  const setQuantity = (productId: number, quantity: number) => setCart(current => current.map(line => line.product.id === productId ? { ...line, quantity: Math.max(1, Math.min(line.product.stock, quantity)) } : line))
  const addProduct = (product: Product) => {
    setError('')
    searchErrorActiveRef.current = false
    const available = product.is_weight_based ? (product.weight_stock_g || 0) : product.stock
    if (available < 1) { setError(`${product.name} is out of stock.`); return }
    if (product.expiry_date && new Date(`${product.expiry_date}T00:00:00`) < new Date(new Date().toDateString())) { setError(`${product.name} is expired and cannot be sold.`); return }
    if (product.is_weight_based) {
      const existing = cart.find(line => line.product.id === product.id)
      const grams = (existing?.selectedWeightG || 0) + (existing ? product.weight_increment_g : product.default_weight_g)
      const maximum = Math.min(product.maximum_weight_g, available)
      if (grams > maximum) { setError(`Only ${formatWeight(maximum, product.weight_unit)} ${product.weight_unit} is available for ${product.name}.`); return }
      if (grams < product.minimum_weight_g) { setError(`${product.name} must be sold in at least ${formatWeight(product.minimum_weight_g, product.weight_unit)} ${product.weight_unit}.`); return }
      const display = product.weight_unit
      setCart(current => {
        const line = current.find(item => item.product.id === product.id)
        if (line) return current.map(item => item.product.id === product.id ? { ...item, selectedWeightG: grams, weightUnit: display, weightDraft: formatWeight(grams, display), weightError: '' } : item)
        return [...current, { product, quantity: 1, sellingPrice: product.price, selectedWeightG: grams, weightUnit: display, weightDraft: formatWeight(grams, display) }]
      })
      return
    }
    setCart(current => {
      const existing = current.find(line => line.product.id === product.id)
      if (existing) return current.map(line => line.product.id === product.id ? { ...line, quantity: Math.min(product.stock, line.quantity + 1) } : line)
      return [...current, { product, quantity: 1, sellingPrice: product.price }]
    })
  }
  const changeWeight = (productId: number, value: string, unit: 'kg' | 'g') => {
    setCart(current => current.map(line => {
      if (line.product.id !== productId) return line
      const { grams, weightError } = validateWeightInput(value, unit, line.product)
      return { ...line, weightUnit: unit, weightDraft: value, selectedWeightG: weightError ? line.selectedWeightG : grams, weightError }
    }))
  }
  const switchWeightUnit = (productId: number, unit: 'kg' | 'g') => {
    setCart(current => current.map(line => {
      if (line.product.id !== productId) return line
      const oldUnit = line.weightUnit || line.product.weight_unit
      if (oldUnit === unit) return line
      if (line.weightError) {
        const raw = line.weightDraft ?? ''
        const numeric = Number(raw)
        if (raw.trim() !== '' && Number.isFinite(numeric)) {
          const converted = unit === 'kg' ? numeric / 1000 : numeric * 1000
          const convertedDraft = unit === 'kg' ? String(Number(converted.toFixed(3))) : String(Math.round(converted))
          const { grams, weightError } = validateWeightInput(convertedDraft, unit, line.product)
          return { ...line, weightUnit: unit, weightDraft: convertedDraft, selectedWeightG: weightError ? line.selectedWeightG : grams, weightError }
        }
        return { ...line, weightUnit: unit, weightError: line.weightError }
      }
      if (!line.selectedWeightG) {
        return { ...line, weightUnit: unit, weightError: 'Enter a valid weight.' }
      }
      const nextDraft = formatWeight(line.selectedWeightG, unit)
      const { weightError } = validateWeightInput(nextDraft, unit, line.product)
      return { ...line, weightUnit: unit, weightDraft: nextDraft, weightError }
    }))
  }
  const adjustWeight = (line: CartLine, direction: -1 | 1) => {
    const currentGrams = line.selectedWeightG || 0
    const next = currentGrams + direction * line.product.weight_increment_g
    const max = Math.min(line.product.maximum_weight_g, line.product.weight_stock_g || 0)
    if (next < line.product.minimum_weight_g || next > max) return
    setCart(current => current.map(item => item.product.id === line.product.id ? { ...item, selectedWeightG: next, weightDraft: formatWeight(next, item.weightUnit || item.product.weight_unit), weightError: '' } : item))
  }
  async function completeSale() {
    setBusy(true); setError('')
    try {
      const completed = await api<Invoice>('/api/checkout/sales', { method: 'POST', body: JSON.stringify({
        items: cart.map(line => ({ product_id: line.product.id, quantity: line.quantity, ...(canEditPrice ? { unit_price: line.sellingPrice } : {}), ...(line.product.is_weight_based ? { selected_weight_g: line.selectedWeightG, weight_unit: line.weightUnit } : {}) })), discount, tax: taxPaise / 100,
        customer_name: customerName.trim() || 'Walk-in Customer', customer_phone: customerPhone.trim() || null,
        customer_id: customerId.trim() || null, customer_prescribed_by: doctor.trim() || null, customer_address: customerAddress.trim() || null, payment_method: paymentMethod,
        amount_received: paymentMethod === 'cash' ? (amountReceivedPaise / 100) : null,
      }) })
      setInvoice(completed)
      setCart([])
      setProducts(current => current.map(p => {
        const sold = completed.items.find(item => item.product_id === p.id)
        return sold ? (p.is_weight_based ? { ...p, weight_stock_g: Math.max(0, (p.weight_stock_g || 0) - (sold.selected_weight_g || 0)) } : { ...p, stock: Math.max(0, p.stock - sold.quantity) }) : p
      }))
      setCustomerName(''); setCustomerPhone(''); setCustomerId(''); setDoctor(''); setCustomerAddress(''); setCustomerHistory([])
      setDiscountRate(0); setCustomDiscount(''); setTaxDraft('0'); setPaymentMethod('cash'); setAmountReceived(''); setPaymentOpen(false); setQuery('')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to complete the sale. Please try again.')
    } finally { setBusy(false) }
  }

  function downloadInvoice() {
    if (!invoice) return
    const safe = (s: string) => s.replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]!))
    const rows = invoice.items.map(item => `<tr><td>${safe(item.name)}${item.selected_weight_g ? ` (${item.weight_unit === 'kg' ? (item.selected_weight_g / 1000).toFixed(3).replace(/\.?0+$/, '') : item.selected_weight_g} ${safe(item.weight_unit || 'g')})` : ''}</td><td>${safe(item.sku)}</td><td>${item.quantity}</td><td>${money(item.unit_price)}${item.selected_weight_g ? ' / kg' : ''}</td><td>${money(item.total)}</td></tr>`).join('')
    const html = `<!doctype html><html><head><meta charset="utf-8"><title>${safe(invoice.invoice_id)}</title><style>@page{size:A4;margin:18mm}body{font:14px Arial,sans-serif;color:#222;max-width:760px;margin:40px auto;padding:24px}@media print{body{margin:0;max-width:none;padding:0}}h1{text-align:center}table{width:100%;border-collapse:collapse;margin:24px 0}th,td{text-align:left;border-bottom:1px solid #ddd;padding:10px}.totals{margin-left:auto;width:260px}.totals div{display:flex;justify-content:space-between;padding:5px}.grand{font-weight:bold;border-top:2px solid #222}</style></head><body><h1>${safe(invoice.business.name)}</h1><p>${safe(invoice.business.address || '')}${invoice.business.phone ? ` · ${safe(invoice.business.phone)}` : ''}${invoice.business.email ? ` · ${safe(invoice.business.email)}` : ''}</p><p>Invoice: ${safe(invoice.invoice_id)} · ${parseApiDate(invoice.created_at).toLocaleString(undefined, { dateStyle: 'full', timeStyle: 'short' })}</p><p>Customer: ${safe(invoice.customer.name)}${invoice.customer.phone ? ` · ${safe(invoice.customer.phone)}` : ''}${invoice.customer.prescribed_by ? ` · Doctor: ${safe(invoice.customer.prescribed_by)}` : ''}${invoice.customer.address ? ` · ${safe(invoice.customer.address)}` : ''}</p><table><thead><tr><th>Product</th><th>SKU</th><th>Qty</th><th>Price</th><th>Total</th></tr></thead><tbody>${rows}</tbody></table><div class="totals"><div><span>Subtotal</span><span>${money(invoice.subtotal)}</span></div><div><span>Discount</span><span>−${money(invoice.discount)}</span></div><div><span>Tax</span><span>${money(invoice.tax)}</span></div><div class="grand"><span>Total</span><span>${money(invoice.total)}</span></div></div><p>Payment: ${safe(invoice.payment_method.toUpperCase())} · ${safe(invoice.payment_status)}</p><p style="text-align:center;margin-top:36px">Thank you for your purchase!</p></body></html>`
    const url = URL.createObjectURL(new Blob([html], { type: 'text/html' }))
    const link = document.createElement('a'); link.href = url; link.download = `${invoice.invoice_id}.html`; link.click(); window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  }

  return <div className="checkout-page">
    <header className="page-header"><div><p className="eyebrow">POINT OF SALE</p><h1>Checkout</h1><p>Search products, build a bill, and complete a sale.</p></div>{invoice && <button type="button" className="secondary-button" onClick={() => setInvoice(null)}><ShoppingBag size={15}/> New sale</button>}</header>
    {error && <div className="checkout-error" role="alert">{error}</div>}
    {invoice ? <section className="panel checkout-success"><div className="success-title"><CheckCircle2/><div><h2>Payment successful</h2><p>Invoice {invoice.invoice_id} · {money(invoice.total)} paid by {invoice.payment_method.toUpperCase()}</p></div></div><div className="receipt-switch"><button type="button" className={receiptView === 'consumer' ? 'active' : ''} onClick={() => setReceiptView('consumer')}>Customer receipt</button><button type="button" className={receiptView === 'business' ? 'active' : ''} onClick={() => setReceiptView('business')}>Business copy</button></div><Receipt invoice={invoice} variant={receiptView}/><div className="checkout-actions"><button type="button" className="secondary-button" onClick={() => window.print()}><Printer size={15}/> Print {receiptView === 'consumer' ? 'customer receipt' : 'business copy'}</button><button type="button" className="primary-button" onClick={downloadInvoice}><Download size={15}/> Download invoice</button></div></section> : <div className="checkout-grid">
      <section className="panel checkout-products"><div className="panel-heading"><div><h2>Find products</h2><p>Search by product name or SKU.</p></div></div><label className="checkout-search"><Search size={17}/><input value={query} onChange={e => setQuery(e.target.value)} placeholder="Search product..." aria-label="Search product"/></label><div className="checkout-results">{filteredProducts.map(product => { const available = product.is_weight_based ? (product.weight_stock_g || 0) : product.stock; return <article className="checkout-product" key={product.id}><div><strong>{product.name}</strong><small>SKU: {product.sku} · {product.is_weight_based ? `${money(product.price)} / kg · Stock: ${formatWeight(available, product.weight_unit)} ${product.weight_unit}` : `${money(product.price)} · Stock: ${product.stock}`}{product.expiry_date ? ` · Expiry: ${new Date(`${product.expiry_date}T00:00:00`).toLocaleDateString()}` : ''}</small>{available <= 0 && <small className="danger-text">Out of stock</small>}</div><button type="button" className="secondary-button" disabled={available <= 0} onClick={() => addProduct(product)}><Plus size={15}/> Add</button></article>})}{filteredProducts.length === 0 && <p className="checkout-empty">{query ? 'No matching products found.' : 'No active products available.'}</p>}{products.length >= 20 && <p className="subtle-text" style={{ marginTop: 8, fontSize: 12 }}>Showing first 20 matches — refine your search.</p>}</div></section>
      <section className="panel checkout-bill"><div className="panel-heading"><div><h2>Current bill</h2><p>Customer: {customerName.trim() || 'Walk-in Customer'}</p></div><span className="checkout-count">{cart.reduce((n, l) => n + l.quantity, 0)} items</span></div>
        <div className="customer-fields"><input aria-label="Customer name" placeholder="Customer name (optional)" value={customerName} onChange={e => setCustomerName(e.target.value)}/><input aria-label="Phone number" type="tel" placeholder="Customer mobile (optional)" value={customerPhone} onChange={e => setCustomerPhone(e.target.value)}/><input aria-label="Customer ID" placeholder="Customer ID (optional)" value={customerId} onChange={e => setCustomerId(e.target.value)}/>{isMedical && <><input aria-label="Prescribing doctor" placeholder="Prescribed by doctor (optional)" value={doctor} onChange={e => setDoctor(e.target.value)}/><input aria-label="Customer address" placeholder="Customer address (optional)" value={customerAddress} onChange={e => setCustomerAddress(e.target.value)}/></>}</div>
        {customerHistory.length > 0 && <div className="customer-history"><strong>Customer history · {customerHistory.length} recent bills</strong>{customerHistory.map(row => <div key={row.invoice_id}><span>{row.invoice_id} · {new Date(row.created_at).toLocaleDateString()}<small>{row.items.map(item => `${item.name} × ${item.quantity}`).join(', ')}</small></span><strong>{money(row.total)}</strong></div>)}</div>}
        <div className="checkout-cart">{cart.length ? cart.map(line => { const { product, quantity } = line; const available = product.is_weight_based ? (product.weight_stock_g || 0) : product.stock; const unit = line.weightUnit || product.weight_unit; const unitPrice = line.sellingPrice ?? product.price; const lineTotal = (product.is_weight_based ? weightedTotalPaise(unitPrice, line.selectedWeightG || 0) : toPaise(unitPrice) * quantity) / 100; return <div className={`cart-line ${product.is_weight_based ? 'weight-cart-line' : ''}`} key={product.id}><div className="cart-item-name"><strong>{product.name}</strong><small>{product.is_weight_based ? `${money(unitPrice)} / kg · ${formatWeight(available, unit)} ${unit} available` : `${money(unitPrice)} each · ${product.stock} available`}</small>{canEditPrice && <label className="sale-price">Selling price<input aria-label={`Selling price for ${product.name}`} type="number" min="0" step="0.01" value={unitPrice} onChange={e => { const amount = Math.max(0, Number(e.target.value) || 0); setCart(items => items.map(item => item.product.id === product.id ? { ...item, sellingPrice: amount } : item)) }}/>{product.is_weight_based ? ' / kg' : ' each'}</label>}</div>{product.is_weight_based ? <div className="weight-management"><div className="quantity-controls"><button type="button" aria-label={`Decrease ${product.name} weight`} disabled={(line.selectedWeightG || 0) - product.weight_increment_g < product.minimum_weight_g} onClick={() => adjustWeight(line, -1)}><Minus size={13}/></button><span>{formatWeight(line.selectedWeightG || 0, unit)} {unit}</span><button type="button" aria-label={`Increase ${product.name} weight`} disabled={(line.selectedWeightG || 0) + product.weight_increment_g > Math.min(product.maximum_weight_g, available)} onClick={() => adjustWeight(line, 1)}><Plus size={13}/></button></div><label className="weight-custom">Custom weight<input aria-label={`Custom weight for ${product.name}`} type="number" min={unit === 'kg' ? product.minimum_weight_g / 1000 : product.minimum_weight_g} max={unit === 'kg' ? Math.min(product.maximum_weight_g, available) / 1000 : Math.min(product.maximum_weight_g, available)} step={unit === 'kg' ? '0.001' : '1'} value={line.weightDraft || ''} onChange={e => changeWeight(product.id, e.target.value, unit)}/><select aria-label={`Weight unit for ${product.name}`} value={unit} onChange={e => switchWeightUnit(product.id, e.target.value as 'kg' | 'g')}><option value="kg">kg</option><option value="g">g</option></select></label>{line.weightError && <small className="weight-error" role="alert">{line.weightError}</small>}</div> : <div className="quantity-controls"><button type="button" aria-label={`Decrease ${product.name}`} disabled={quantity <= 1} onClick={() => setQuantity(product.id, quantity - 1)}><Minus size={13}/></button><span>{quantity}</span><button type="button" aria-label={`Increase ${product.name}`} disabled={quantity >= product.stock} onClick={() => setQuantity(product.id, quantity + 1)}><Plus size={13}/></button></div>}<strong className="cart-line-total">{product.is_weight_based && line.weightError ? '—' : money(lineTotal)}</strong><button type="button" className="remove-line" aria-label={`Remove ${product.name}`} onClick={() => setCart(items => items.filter(item => item.product.id !== product.id))}><Trash2 size={15}/></button></div>}) : <div className="checkout-empty"><ShoppingBag size={24}/><span>Your bill is empty. Add products to start a sale.</span></div>}</div>
        <div className="checkout-adjustments"><div className="discount-control"><span>Discount</span><div className="discount-presets">{[2, 5, 10, 15, 20].map(rate => <button key={rate} className={discountRate === rate ? 'active' : ''} type="button" aria-pressed={discountRate === rate} onClick={() => { setDiscountRate(rate); setCustomDiscount('') }}>{rate}%</button>)}</div><label>Custom discount %<input type="number" min="0" max="100" step="0.1" value={customDiscount} placeholder="0" onChange={e => { const value = e.target.value; setCustomDiscount(value); setDiscountRate(Math.min(100, Math.max(0, Number(value) || 0))) }}/></label></div><label>Tax (₹)<input type="number" min="0" step="0.01" inputMode="decimal" value={taxDraft} placeholder="0" onChange={e => setTaxDraft(e.target.value)}/></label></div><div className="checkout-totals"><div><span>Subtotal</span><strong>{money(actualSubtotal)}</strong></div><div><span>Discount ({discountRate}%)</span><strong>−{money(discount)}</strong></div><div><span>Tax</span><strong>{money(taxPaise / 100)}</strong></div><div className="total-row"><span>Total</span><strong>{money(grandTotal)}</strong></div></div><button type="button" className="primary-button checkout-pay" disabled={!cart.length || grandTotalPaise <= 0 || hasInvalidWeight} onClick={() => { setPaymentOpen(true); setAmountReceived((grandTotalPaise / 100).toFixed(2)) }}>Pay {money(grandTotal)}</button>
      </section>
    </div>}
    {paymentOpen && <div className="checkout-backdrop" role="presentation" onMouseDown={e => { if (e.target === e.currentTarget && !busy) setPaymentOpen(false) }}><section className="panel payment-modal" role="dialog" aria-modal="true" aria-labelledby="payment-heading"><button type="button" className="payment-close" aria-label="Close payment" disabled={busy} onClick={() => setPaymentOpen(false)}><X size={18}/></button><p className="eyebrow">PAYMENT</p><h2 id="payment-heading">Collect {money(grandTotal)}</h2><p>Choose the payment method to complete the sale.</p><div className="payment-methods">{['cash', 'upi', 'card', 'other'].map(method => <label key={method}><input type="radio" name="payment" value={method} checked={paymentMethod === method} onChange={() => setPaymentMethod(method)}/>{method.toUpperCase()}</label>)}</div>{paymentMethod === 'cash' ? <><label className="payment-amount">Amount received<input type="number" min={grandTotal} step="0.01" value={amountReceived} onChange={e => setAmountReceived(e.target.value)}/></label><div className="change-due">Change due <strong>{money(changeDuePaise / 100)}</strong></div></> : <div className="payment-pending">{paymentMethod === 'other' ? 'Confirm that payment was received before finalizing.' : 'Confirm that UPI/card payment was received before finalizing.'}</div>}{error && <div className="checkout-error" role="alert">{error}</div>}<button type="button" className="primary-button checkout-pay" disabled={busy || (paymentMethod === 'cash' && (!Number.isFinite(amountReceivedPaise) || amountReceivedPaise < grandTotalPaise))} onClick={completeSale}>{busy ? 'Completing sale…' : paymentMethod === 'cash' ? 'Confirm cash payment' : 'Confirm payment'}</button></section></div>}
  </div>
}

function Receipt({ invoice, variant }: { invoice: Invoice; variant: 'consumer' | 'business' }) { return <div className={`checkout-receipt print-target ${variant}`}><h2>{invoice.business.name}</h2>{(invoice.business.address || invoice.business.phone || invoice.business.email) && <p>{[invoice.business.address, invoice.business.phone, invoice.business.email].filter(Boolean).join(' · ')}</p>}<p>Receipt: {invoice.invoice_id}<br/>{parseApiDate(invoice.created_at).toLocaleString(undefined, { dateStyle: 'full', timeStyle: 'short' })}</p><p>Customer: {invoice.customer.name}{invoice.customer.phone ? ` · ${invoice.customer.phone}` : ''}{invoice.customer.customer_id ? ` · ID ${invoice.customer.customer_id}` : ''}{invoice.customer.prescribed_by ? ` · Prescribed by ${invoice.customer.prescribed_by}` : ''}{invoice.customer.address ? ` · ${invoice.customer.address}` : ''}</p><div className="receipt-items">{invoice.items.map((item, idx) => <div key={`${item.product_id}-${item.selected_weight_g ?? 'u'}-${idx}`}><span>{item.name}{variant === 'business' ? ` · SKU ${item.sku}` : ''}{item.selected_weight_g ? ` · ${item.weight_unit === 'kg' ? formatWeight(item.selected_weight_g, 'kg') : item.selected_weight_g} ${item.weight_unit}` : ` × ${item.quantity}`}<small>{money(item.unit_price)}{item.selected_weight_g ? ' / kg' : ' each'}</small></span><strong>{money(item.total)}</strong></div>)}</div><div className="receipt-total"><div><span>Subtotal</span><span>{money(invoice.subtotal)}</span></div><div><span>Discount</span><span>−{money(invoice.discount)}</span></div><div><span>Tax</span><span>{money(invoice.tax)}</span></div><div className="total-row"><strong>Total paid</strong><strong>{money(invoice.total)}</strong></div></div><p className="receipt-thanks">Payment: {invoice.payment_method.toUpperCase()} · {invoice.payment_status}<br/>Thank you for your purchase!</p></div> }
