import type { FormEvent } from 'react'
import { X } from 'lucide-react'
import Modal from '../Modal'
import { SALES_PAGE_SIZE } from './helpers'

interface SalesPaginationProps {
  salesPage: number
  salesTotal: number
  loading: boolean
  onPrev: () => void
  onNext: () => void
}

export function SalesPagination({ salesPage, salesTotal, loading, onPrev, onNext }: SalesPaginationProps) {
  if (salesTotal <= SALES_PAGE_SIZE) return null
  return (
    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '0.75rem 1rem', borderTop: '1px solid #e2e8f0', fontSize: 13 }}>
      <span>
        Page {salesPage} of {Math.max(1, Math.ceil(salesTotal / SALES_PAGE_SIZE))} ({salesTotal.toLocaleString('en-IN')} total records)
      </span>
      <div style={{ display: 'flex', gap: 8 }}>
        <button type="button" className="secondary-button" disabled={salesPage <= 1 || loading} onClick={onPrev}>
          Previous
        </button>
        <button type="button" className="secondary-button" disabled={salesPage * SALES_PAGE_SIZE >= salesTotal || loading} onClick={onNext}>
          Next
        </button>
      </div>
    </div>
  )
}

interface SalesImportModalProps {
  open: boolean
  actionLoading: boolean
  onClose: () => void
  onSubmit: (event: FormEvent<HTMLFormElement>) => void
}

export function SalesImportModal({ open, actionLoading, onClose, onSubmit }: SalesImportModalProps) {
  return (
    <Modal
      open={open}
      onClose={() => {
        if (!actionLoading) onClose()
      }}
      closeOnBackdrop={!actionLoading}
      titleId="import-csv-heading"
      backdropClassName="modal-backdrop"
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '1rem' }}>
        <h2 id="import-csv-heading">Import Sales CSV</h2>
        <button
          type="button"
          className="icon-button"
          aria-label="Close modal"
          disabled={actionLoading}
          onClick={onClose}
        >
          <X size={18} />
        </button>
      </div>
      <p style={{ fontSize: 13, color: '#475569', marginBottom: '1rem' }}>
        Upload a CSV with columns: <code>date, product_id, quantity_sold, unit_price, discount, promotion, holiday, channel, location</code>
      </p>
      <form onSubmit={onSubmit}>
        <input type="file" accept=".csv" required style={{ width: '100%', marginBottom: '1rem' }} />
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <button type="button" className="secondary-button" disabled={actionLoading} onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="primary-button" disabled={actionLoading}>
            {actionLoading ? 'Uploading…' : 'Upload & Import'}
          </button>
        </div>
      </form>
    </Modal>
  )
}
