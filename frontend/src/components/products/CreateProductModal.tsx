import { FormEvent, useEffect, useState } from 'react'
import Modal from '../Modal'
import { api } from '../../lib/api'
import type { Product, Supplier } from '../../types'

export type Category = {
  id: number
  name: string
  is_grocery?: boolean
  default_weight_unit?: 'kg' | 'g'
  default_weight_g?: number
  weight_increment_g?: number
  minimum_weight_g?: number
  maximum_weight_g?: number
}

interface CreateProductModalProps {
  open: boolean
  categories: Category[]
  suppliers: Supplier[]
  busy: boolean
  setBusy: (busy: boolean) => void
  onClose: () => void
  onCreated: (product: Product) => void | Promise<void>
  onError: (message: string) => void
}

const COMMON_UNITS = ['unit', 'pack', 'pcs', 'box', 'strip', 'bottle', 'jar', 'sachet', 'kg', 'g', 'L', 'ml']

export default function CreateProductModal({
  open,
  categories,
  suppliers,
  busy,
  setBusy,
  onClose,
  onCreated,
  onError: notifyError
}: CreateProductModalProps) {
  const [modalError, setModalError] = useState('')
  function onError(message: string) {
    setModalError(message)
    if (!message) notifyError('')
  }

  const [categoryId, setCategoryId] = useState('')
  const [weightBased, setWeightBased] = useState(false)
  const [weightUnit, setWeightUnit] = useState<'kg' | 'g'>('kg')
  const [unitValue, setUnitValue] = useState('unit')
  const [mfgDate, setMfgDate] = useState('')
  const [formKey, setFormKey] = useState(0)

  useEffect(() => {
    if (open) {
      setModalError('')
      setUnitValue('unit')
      setMfgDate('')
      setFormKey((k) => k + 1)
    } else {
      setModalError('')
      setCategoryId('')
      setWeightBased(false)
      setWeightUnit('kg')
      setUnitValue('unit')
      setMfgDate('')
    }
  }, [open])

  const activeCategoryId = categoryId || (categories[0] ? String(categories[0].id) : '')
  const selectedCategory =
    categories.find((c) => String(c.id) === activeCategoryId) || categories[0]
  const canSellByWeight = Boolean(selectedCategory?.is_grocery)

  useEffect(() => {
    if (!canSellByWeight && weightBased) {
      setWeightBased(false)
    }
  }, [canSellByWeight, weightBased])

  const unitDefaultScale = weightUnit === 'kg' ? 1000 : 1
  const defaultWeightVal = selectedCategory?.default_weight_g
    ? selectedCategory.default_weight_g / unitDefaultScale
    : weightUnit === 'kg'
    ? 0.5
    : 500
  const incrementWeightVal = selectedCategory?.weight_increment_g
    ? selectedCategory.weight_increment_g / unitDefaultScale
    : weightUnit === 'kg'
    ? 0.25
    : 250
  const minWeightVal = selectedCategory?.minimum_weight_g
    ? selectedCategory.minimum_weight_g / unitDefaultScale
    : weightUnit === 'kg'
    ? 0.1
    : 100
  const maxWeightVal = selectedCategory?.maximum_weight_g
    ? selectedCategory.maximum_weight_g / unitDefaultScale
    : weightUnit === 'kg'
    ? 50
    : 50000

  function handleRequestClose() {
    if (!busy) onClose()
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    onError('')
    const formElement = event.currentTarget
    const form = new FormData(formElement)
    const unitChoice = String(form.get('weight_unit') || weightUnit) as 'kg' | 'g'
    const factor = unitChoice === 'kg' ? 1000 : 1
    const effectiveWeightBased = weightBased && canSellByWeight

    const purchaseRaw = String(form.get('purchase_price') ?? '').trim()
    const mrpRaw = String(form.get('mrp') ?? '').trim()
    const gstRaw = String(form.get('gst_percentage') ?? '').trim()
    const barcodeRaw = String(form.get('barcode') ?? '').trim()
    const brandRaw = String(form.get('brand') ?? '').trim()
    const mfgRaw = String(form.get('manufacturing_date') ?? '').trim()
    const expiryRaw = String(form.get('expiry_date') ?? '').trim()
    const unitRaw = String(form.get('unit') ?? 'unit').trim() || 'unit'

    if (purchaseRaw !== '') {
      const val = Number(purchaseRaw)
      if (!Number.isFinite(val) || val < 0) {
        onError('Purchase cost must be zero or greater.')
        return
      }
    }
    if (mrpRaw !== '') {
      const val = Number(mrpRaw)
      if (!Number.isFinite(val) || val < 0) {
        onError('MRP must be zero or greater.')
        return
      }
    }
    if (gstRaw !== '') {
      const val = Number(gstRaw)
      if (!Number.isFinite(val) || val < 0 || val > 100) {
        onError('GST % must be between 0 and 100.')
        return
      }
    }
    if (mfgRaw && expiryRaw && expiryRaw < mfgRaw) {
      onError('Expiry date must be on or after the manufacturing date.')
      return
    }

    if (effectiveWeightBased) {
      const minW = Number(form.get('minimum_weight'))
      const defW = Number(form.get('default_weight'))
      const maxW = Number(form.get('maximum_weight'))
      if (
        !Number.isFinite(minW) ||
        !Number.isFinite(defW) ||
        !Number.isFinite(maxW) ||
        minW <= 0 ||
        defW <= 0 ||
        maxW <= 0
      ) {
        onError('Weight bounds must be positive numbers.')
        return
      }
      if (minW > defW || defW > maxW) {
        onError('Weights must satisfy: Minimum sale weight ≤ Default pack weight ≤ Maximum sale weight.')
        return
      }
    }

    setBusy(true)
    const body: Record<string, unknown> = {
      name: String(form.get('name')).trim(),
      category_id: Number(form.get('category')),
      supplier_id: String(form.get('supplier')),
      price: Number(form.get('price')),
      minimum_stock: Number(form.get('minimum') ?? form.get('reorder')),
      maximum_stock: Number(form.get('maximum') ?? form.get('reorder')),
      reorder_point: Number(form.get('reorder')),
      safety_stock: Number(form.get('safety')),
      lead_time_days: Number(form.get('lead')),
      unit: effectiveWeightBased ? unitChoice : unitRaw,
      status: 'active',
      is_weight_based: effectiveWeightBased,
      weight_unit: effectiveWeightBased ? unitChoice : null,
      default_weight_g: effectiveWeightBased ? Math.round(Number(form.get('default_weight')) * factor) : null,
      weight_increment_g: effectiveWeightBased
        ? Math.round(Number(form.get('weight_increment')) * factor)
        : null,
      minimum_weight_g: effectiveWeightBased ? Math.round(Number(form.get('minimum_weight')) * factor) : null,
      maximum_weight_g: effectiveWeightBased ? Math.round(Number(form.get('maximum_weight')) * factor) : null,
      weight_stock_g: effectiveWeightBased ? Math.round(Number(form.get('weight_stock')) * factor) : null,
      current_stock: effectiveWeightBased ? 0 : Number(form.get('stock'))
    }

    if (purchaseRaw !== '') body.purchase_price = Number(purchaseRaw)
    if (mrpRaw !== '') body.mrp = Number(mrpRaw)
    if (gstRaw !== '') body.gst_percentage = Number(gstRaw)
    if (barcodeRaw) body.barcode = barcodeRaw
    if (brandRaw) body.brand = brandRaw
    if (mfgRaw) body.manufacturing_date = mfgRaw
    if (expiryRaw) body.expiry_date = expiryRaw

    try {
      const created = await api<Product>('/api/products', {
        method: 'POST',
        body: JSON.stringify(body)
      })
      formElement.reset()
      setWeightBased(false)
      setMfgDate('')
      await onCreated(created)
    } catch (e) {
      onError(e instanceof Error ? e.message : 'Could not create product')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal
      open={open}
      error={modalError}
      onClose={handleRequestClose}
      closeOnBackdrop={!busy}
      title="Add Product"
      titleId="add-product-heading"
      className="max-w-3xl"
    >
      <p className="subtle-text" style={{ marginTop: -10, marginBottom: 14 }}>
        Add a product directly to your store catalog (use Master Catalog to quickly import standard items).
        The SKU is generated automatically per business. Incoming batches and receipts add to current stock.
      </p>
      <form key={formKey} onSubmit={handleSubmit} style={{ display: 'grid', gap: 12 }}>
        <datalist id="stockwise-unit-options">
          {COMMON_UNITS.map((u) => (
            <option key={u} value={u} />
          ))}
        </datalist>

        <div className="form-grid">
          <label>
            Product Name *
            <input name="name" required minLength={2} maxLength={180} placeholder="e.g. Paracetamol 500mg" />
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
            Category *
            <select
              name="category"
              value={activeCategoryId}
              onChange={(e) => setCategoryId(e.target.value)}
              required
            >
              {categories.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            Supplier *
            <select name="supplier" required>
              {suppliers.map((s) => (
                <option key={String(s.id)} value={String(s.id)}>
                  {s.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            Brand (optional)
            <input name="brand" maxLength={120} placeholder="e.g. Cipla, India Gate" />
          </label>
          <label>
            Barcode (optional)
            <input name="barcode" maxLength={100} placeholder="EAN / UPC barcode" />
          </label>
          <label>
            Unit
            <input
              name="unit"
              list="stockwise-unit-options"
              maxLength={30}
              value={weightBased ? weightUnit : unitValue}
              disabled={weightBased}
              onChange={(e) => setUnitValue(e.target.value)}
              placeholder="unit, pack, box, strip"
            />
          </label>
          <label>
            Selling Price (₹{weightBased ? ` / ${weightUnit}` : ''}) *
            <input name="price" type="number" step="0.01" min="0.01" required placeholder="0.00" />
          </label>
          <label>
            Purchase Cost (₹)
            <input name="purchase_price" type="number" step="0.01" min="0" placeholder="Optional" />
          </label>
          <label>
            MRP (₹)
            <input name="mrp" type="number" step="0.01" min="0" placeholder="Optional" />
          </label>
          <label>
            GST %
            <input name="gst_percentage" type="number" step="0.01" min="0" max="100" placeholder="e.g. 5, 12, 18" />
          </label>
          <label className="weight-product-toggle" style={{ cursor: canSellByWeight ? 'pointer' : 'not-allowed' }}>
            <input
              type="checkbox"
              checked={weightBased && canSellByWeight}
              disabled={!canSellByWeight}
              onChange={(e) => setWeightBased(e.target.checked)}
            />
            <span>
              Sold by weight (loose kg / g)
              {!canSellByWeight && (
                <small style={{ display: 'block', fontWeight: 400, color: '#52645c' }}>
                  Grocery categories only
                </small>
              )}
            </span>
          </label>
          {weightBased ? (
            <>
              <label>
                Weight Unit
                <select
                  name="weight_unit"
                  value={weightUnit}
                  onChange={(e) => setWeightUnit(e.target.value as 'kg' | 'g')}
                >
                  <option value="kg">Kilograms (kg)</option>
                  <option value="g">Grams (g)</option>
                </select>
              </label>
              <label>
                Initial Weight Stock ({weightUnit}) *
                <input
                  name="weight_stock"
                  type="number"
                  step={weightUnit === 'kg' ? '0.001' : '1'}
                  min="0"
                  required
                  defaultValue={weightUnit === 'kg' ? '10' : '10000'}
                />
              </label>
              <label>
                Default Pack Weight ({weightUnit}) *
                <input
                  name="default_weight"
                  type="number"
                  step={weightUnit === 'kg' ? '0.001' : '1'}
                  min={weightUnit === 'kg' ? '0.001' : '1'}
                  required
                  key={`dw-${weightUnit}-${activeCategoryId}`}
                  defaultValue={defaultWeightVal}
                />
              </label>
              <label>
                Weight Increment ({weightUnit}) *
                <input
                  name="weight_increment"
                  type="number"
                  step={weightUnit === 'kg' ? '0.001' : '1'}
                  min={weightUnit === 'kg' ? '0.001' : '1'}
                  required
                  key={`iw-${weightUnit}-${activeCategoryId}`}
                  defaultValue={incrementWeightVal}
                />
              </label>
              <label>
                Minimum Sale Weight ({weightUnit}) *
                <input
                  name="minimum_weight"
                  type="number"
                  step={weightUnit === 'kg' ? '0.001' : '1'}
                  min={weightUnit === 'kg' ? '0.001' : '1'}
                  required
                  key={`minw-${weightUnit}-${activeCategoryId}`}
                  defaultValue={minWeightVal}
                />
              </label>
              <label>
                Maximum Sale Weight ({weightUnit}) *
                <input
                  name="maximum_weight"
                  type="number"
                  step={weightUnit === 'kg' ? '0.001' : '1'}
                  min={weightUnit === 'kg' ? '0.001' : '1'}
                  required
                  key={`maxw-${weightUnit}-${activeCategoryId}`}
                  defaultValue={maxWeightVal}
                />
              </label>
            </>
          ) : (
            <label>
              Initial Stock *
              <input name="stock" type="number" min="0" required defaultValue="10" />
            </label>
          )}
          <label>
            Reorder Threshold *
            <input name="reorder" type="number" min="0" required defaultValue="10" />
          </label>
          <label>
            Minimum Stock *
            <input name="minimum" type="number" min="0" required defaultValue="10" />
          </label>
          <label>
            Maximum Stock *
            <input name="maximum" type="number" min="0" required defaultValue="100" />
          </label>
          <label>
            Safety Stock *
            <input name="safety" type="number" min="0" required defaultValue="5" />
          </label>
          <label>
            Supplier Lead Time (days) *
            <input name="lead" type="number" min="0" required defaultValue="3" />
          </label>
          <label>
            Manufacturing Date (optional)
            <input
              name="manufacturing_date"
              type="date"
              value={mfgDate}
              onChange={(e) => setMfgDate(e.target.value)}
            />
          </label>
          <label>
            Expiry Date (optional)
            <input name="expiry_date" type="date" min={mfgDate || undefined} />
          </label>
        </div>
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 4 }}>
          <button
            type="button"
            className="secondary-button"
            disabled={busy}
            onClick={handleRequestClose}
          >
            Cancel
          </button>
          <button type="submit" className="primary-button" disabled={busy}>
            {busy ? 'Saving…' : 'Save Product'}
          </button>
        </div>
      </form>
    </Modal>
  )
}
