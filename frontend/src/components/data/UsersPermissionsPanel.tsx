import type { FormEvent } from 'react'
import { X } from 'lucide-react'
import Modal from '../Modal'
import type { User } from '../../types'

export const associatePermissions = [
  'inventory.view',
  'inventory.create',
  'inventory.update',
  'sales.view',
  'sales.create',
  'orders.view',
  'orders.create',
  'customers.view',
  'suppliers.view',
  'reports.view',
  'reorder.view',
  'reorder.create',
  'reorder.update',
  'receipt.scan',
  'receipt.extract',
  'receipt.review',
  'receipt.import'
]

interface AssociatePermissionsCellProps {
  userId: string
  role: unknown
  permissionDrafts: Record<string, string[]>
  setPermissionDrafts: React.Dispatch<React.SetStateAction<Record<string, string[]>>>
  actionLoading: boolean
  onSave: (userId: string) => void
}

export function AssociatePermissionsCell({
  userId,
  role,
  permissionDrafts,
  setPermissionDrafts,
  actionLoading,
  onSave
}: AssociatePermissionsCellProps) {
  if (role !== 'associate') return <span>—</span>
  return (
    <details>
      <summary>Edit grants</summary>
      <div className="associate-permission-list">
        {associatePermissions.map((permission) => (
          <label key={permission}>
            <input
              type="checkbox"
              checked={(permissionDrafts[userId] || []).includes(permission)}
              onChange={(event) =>
                setPermissionDrafts((prev) => {
                  const existing = prev[userId] || []
                  return {
                    ...prev,
                    [userId]: event.target.checked
                      ? [...existing, permission]
                      : existing.filter((value) => value !== permission)
                  }
                })
              }
            />
            {permission}
          </label>
        ))}
        <button type="button" className="row-action" disabled={actionLoading} onClick={() => onSave(userId)}>
          Save permissions
        </button>
      </div>
    </details>
  )
}

interface CreateUserModalProps {
  open: boolean
  currentUser?: User
  adminBusinesses: Array<{ id: string | number; name: string }>
  actionLoading: boolean
  onClose: () => void
  onSubmit: (event: FormEvent<HTMLFormElement>) => void
}

export function CreateUserModal({
  open,
  currentUser,
  adminBusinesses,
  actionLoading,
  onClose,
  onSubmit
}: CreateUserModalProps) {
  return (
    <Modal
      open={open}
      onClose={() => {
        if (!actionLoading) onClose()
      }}
      closeOnBackdrop={!actionLoading}
      titleId="create-user-heading"
      backdropClassName="modal-backdrop"
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '1rem' }}>
        <h2 id="create-user-heading">Create New Application User</h2>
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
          <label style={{ display: 'block', fontSize: 12, fontWeight: 600, marginBottom: 4 }}>Full Name</label>
          <input name="full_name" required minLength={2} maxLength={120} placeholder="Jane Doe" style={{ width: '100%', padding: '6px 10px', borderRadius: 6, border: '1px solid #cbd5e1' }} />
        </div>
        <div>
          <label style={{ display: 'block', fontSize: 12, fontWeight: 600, marginBottom: 4 }}>Email</label>
          <input name="email" type="email" required placeholder="user@inventory.example.com" style={{ width: '100%', padding: '6px 10px', borderRadius: 6, border: '1px solid #cbd5e1' }} />
        </div>
        <div>
          <label style={{ display: 'block', fontSize: 12, fontWeight: 600, marginBottom: 4 }}>Password</label>
          <input
            name="password"
            type="password"
            required
            minLength={12}
            maxLength={128}
            autoComplete="new-password"
            placeholder="Min. 12 characters"
            style={{ width: '100%', padding: '6px 10px', borderRadius: 6, border: '1px solid #cbd5e1' }}
          />
          <small style={{ display: 'block', marginTop: 4, fontSize: 11, color: '#64748b' }}>
            At least 12 characters with uppercase, lowercase, and a number.
          </small>
        </div>
        <div>
          <label style={{ display: 'block', fontSize: 12, fontWeight: 600, marginBottom: 4 }}>Role</label>
          <select name="role" required style={{ width: '100%', padding: '6px 10px', borderRadius: 6, border: '1px solid #cbd5e1' }}>
            <option value="associate">Associate</option>
            {currentUser?.role === 'admin' && <option value="admin">Administrator</option>}
          </select>
        </div>
        {currentUser?.role === 'admin' && (
          <div>
            <label style={{ display: 'block', fontSize: 12, fontWeight: 600, marginBottom: 4 }}>Business Workspace</label>
            <select name="business_id" style={{ width: '100%', padding: '6px 10px', borderRadius: 6, border: '1px solid #cbd5e1' }}>
              <option value="">Not assigned (Admin)</option>
              {adminBusinesses.map((b) => (
                <option key={String(b.id)} value={String(b.id)}>
                  {b.name}
                </option>
              ))}
            </select>
          </div>
        )}
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: '0.5rem' }}>
          <button type="button" className="secondary-button" disabled={actionLoading} onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="primary-button" disabled={actionLoading}>
            {actionLoading ? 'Creating…' : 'Create User'}
          </button>
        </div>
      </form>
    </Modal>
  )
}
