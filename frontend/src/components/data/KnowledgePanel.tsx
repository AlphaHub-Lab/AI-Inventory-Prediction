import type { FormEvent } from 'react'
import { X } from 'lucide-react'
import Modal from '../Modal'

interface AddDocumentModalProps {
  open: boolean
  actionLoading: boolean
  onClose: () => void
  onSubmit: (event: FormEvent<HTMLFormElement>) => void
}

export function AddDocumentModal({ open, actionLoading, onClose, onSubmit }: AddDocumentModalProps) {
  return (
    <Modal
      open={open}
      onClose={() => {
        if (!actionLoading) onClose()
      }}
      closeOnBackdrop={!actionLoading}
      titleId="add-doc-heading"
      backdropClassName="modal-backdrop"
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '1rem' }}>
        <h2 id="add-doc-heading">Add Policy / Knowledge Document</h2>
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
      <form onSubmit={onSubmit} style={{ display: 'flex', flexDirection: 'column', gap: '0.75rem' }}>
        <div>
          <label style={{ display: 'block', fontSize: 12, fontWeight: 600, marginBottom: 4 }}>Document Title</label>
          <input
            name="title"
            required
            maxLength={180}
            placeholder="e.g. Returned Goods Inspection Standard"
            style={{ width: '100%', padding: '6px 10px', borderRadius: 6, border: '1px solid #cbd5e1' }}
          />
        </div>
        <div>
          <label style={{ display: 'block', fontSize: 12, fontWeight: 600, marginBottom: 4 }}>Policy Body</label>
          <textarea
            name="body"
            required
            rows={5}
            placeholder="Full policy description to be chunked and indexed for grounded chatbot answers..."
            style={{ width: '100%', padding: '6px 10px', borderRadius: 6, border: '1px solid #cbd5e1' }}
          />
        </div>
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: '0.5rem' }}>
          <button type="button" className="secondary-button" disabled={actionLoading} onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="primary-button" disabled={actionLoading}>
            {actionLoading ? 'Saving…' : 'Save & Index Document'}
          </button>
        </div>
      </form>
    </Modal>
  )
}
