import { type FormEvent, useEffect, useState } from 'react'
import Modal from '../Modal'
import { api, invalidateApiCache } from '../../lib/api'
import type { Supplier } from '../../types'

interface SupplierModalProps {
  open: boolean
  supplier: Supplier | null
  onClose: () => void
  onSaved: (message: string) => void
}

export default function SupplierModal({ open, supplier, onClose, onSaved }: SupplierModalProps) {
  const isEdit = Boolean(supplier)
  const [name, setName] = useState('')
  const [phone, setPhone] = useState('')
  const [email, setEmail] = useState('')
  const [gstin, setGstin] = useState('')
  const [leadTimeDays, setLeadTimeDays] = useState('3')
  const [minOrderQty, setMinOrderQty] = useState('1')
  const [reliabilityScore, setReliabilityScore] = useState('0.9')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!open) return
    setName(supplier?.name ?? '')
    setPhone(supplier?.phone ?? '')
    setEmail(supplier?.email ?? '')
    setGstin(supplier?.gstin ?? '')
    setLeadTimeDays(String(supplier?.lead_time_days ?? 3))
    setMinOrderQty(String(supplier?.minimum_order_quantity ?? supplier?.min_order_quantity ?? 1))
    setReliabilityScore(String(supplier?.reliability_score ?? 0.9))
    setError('')
    setSaving(false)
  }, [open, supplier])

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (saving) return

    const trimmedName = name.trim()
    if (trimmedName.length < 2) {
      setError('Supplier name must be at least 2 characters.')
      return
    }

    const parsedLead = Number(leadTimeDays)
    if (!Number.isInteger(parsedLead) || parsedLead < 0 || parsedLead > 365) {
      setError('Lead time must be a whole number between 0 and 365 days.')
      return
    }

    const parsedMoq = Number(minOrderQty)
    if (!Number.isInteger(parsedMoq) || parsedMoq < 1) {
      setError('Minimum order quantity must be a whole number of at least 1.')
      return
    }

    const parsedScore = Number(reliabilityScore)
    if (!Number.isFinite(parsedScore) || parsedScore < 0 || parsedScore > 1) {
      setError('Reliability score must be a number between 0 and 1.')
      return
    }

    const payload = {
      name: trimmedName,
      phone: phone.trim(),
      email: email.trim(),
      gstin: gstin.trim().toUpperCase(),
      lead_time_days: parsedLead,
      minimum_order_quantity: parsedMoq,
      reliability_score: parsedScore
    }

    setSaving(true)
    setError('')
    try {
      if (supplier) {
        await api(`/api/suppliers/${encodeURIComponent(String(supplier.id))}`, {
          method: 'PUT',
          body: JSON.stringify(payload)
        })
      } else {
        await api('/api/suppliers', {
          method: 'POST',
          body: JSON.stringify(payload)
        })
      }
      invalidateApiCache('/api/suppliers')
      onSaved(supplier ? `Supplier "${trimmedName}" updated.` : `Supplier "${trimmedName}" added.`)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save supplier.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <Modal
      open={open}
      onClose={() => {
        if (!saving) onClose()
      }}
      closeOnBackdrop={!saving}
      title={isEdit ? 'Edit Supplier' : 'Add Supplier'}
      titleId="supplier-modal-heading"
      error={error}
      className="max-w-2xl!"
    >
      <p style={{ margin: '0 0 8px', fontSize: 13, color: '#52645c' }}>
        {isEdit
          ? 'Update supplier contact details, GSTIN, and procurement terms.'
          : 'Register a supplier manually for products, purchase orders, and reorder workflows.'}
      </p>
      <form onSubmit={(e) => void handleSubmit(e)}>
        <div className="form-grid" style={{ gridTemplateColumns: 'repeat(2, minmax(0, 1fr))' }}>
          <label style={{ gridColumn: '1 / -1' }}>
            Supplier Name *
            <input
              name="name"
              required
              minLength={2}
              maxLength={150}
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g., FreshHarvest Distributors"
            />
          </label>
          <label>
            Phone
            <input
              name="phone"
              type="tel"
              value={phone}
              onChange={(e) => setPhone(e.target.value)}
              placeholder="+91 98765 43210"
            />
          </label>
          <label>
            Email
            <input
              name="email"
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="orders@supplier.example"
            />
          </label>
          <label>
            GSTIN
            <input
              name="gstin"
              maxLength={20}
              value={gstin}
              onChange={(e) => setGstin(e.target.value)}
              placeholder="27AABCU9603R1ZM"
            />
          </label>
          <label>
            Lead Time (days)
            <input
              name="lead_time_days"
              type="number"
              min={0}
              max={365}
              step={1}
              required
              value={leadTimeDays}
              onChange={(e) => setLeadTimeDays(e.target.value)}
            />
          </label>
          <label>
            Minimum Order Qty
            <input
              name="minimum_order_quantity"
              type="number"
              min={1}
              step={1}
              required
              value={minOrderQty}
              onChange={(e) => setMinOrderQty(e.target.value)}
            />
          </label>
          <label>
            Reliability Score (0–1)
            <input
              name="reliability_score"
              type="number"
              min={0}
              max={1}
              step={0.05}
              required
              value={reliabilityScore}
              onChange={(e) => setReliabilityScore(e.target.value)}
            />
          </label>
        </div>
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 16 }}>
          <button type="button" className="secondary-button" disabled={saving} onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="primary-button" disabled={saving}>
            {saving ? 'Saving…' : isEdit ? 'Save Changes' : 'Add Supplier'}
          </button>
        </div>
      </form>
    </Modal>
  )
}
