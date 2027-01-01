import { type FormEvent, useEffect, useState } from 'react'
import { Power, Shield, X } from 'lucide-react'
import Modal from '../Modal'
import { StatusBadge } from '../StatusBadge'
import { api } from '../../lib/api'
import { safeDateLabel } from '../../lib/format'
import type { AssociateUser, User } from '../../types'

export const PERMISSION_LABELS: Record<string, string> = {
  'inventory.view': 'View Inventory',
  'inventory.create': 'Add Products',
  'inventory.update': 'Update Stock & Products',
  'sales.view': 'View Sales',
  'sales.create': 'Record Sales (POS)',
  'orders.view': 'View Purchase Orders',
  'orders.create': 'Create Purchase Orders',
  'customers.view': 'View Customers',
  'suppliers.view': 'View Suppliers',
  'reports.view': 'View Reports',
  'reorder.view': 'View Reorders',
  'reorder.create': 'Create Reorders',
  'reorder.update': 'Update Reorders',
  'receipt.scan': 'Scan Receipts',
  'receipt.extract': 'Extract Receipt Data',
  'receipt.review': 'Review Receipts',
  'receipt.import': 'Import Receipts to Stock'
}

export const PERMISSION_GROUPS: Array<{ label: string; keys: string[] }> = [
  { label: 'Inventory & Catalog', keys: ['inventory.view', 'inventory.create', 'inventory.update'] },
  { label: 'Sales & POS', keys: ['sales.view', 'sales.create', 'customers.view'] },
  { label: 'Suppliers & Purchase Orders', keys: ['suppliers.view', 'orders.view', 'orders.create'] },
  { label: 'Reorders & Reports', keys: ['reorder.view', 'reorder.create', 'reorder.update', 'reports.view'] },
  { label: 'Receipt Intake', keys: ['receipt.scan', 'receipt.extract', 'receipt.review', 'receipt.import'] }
]

export const associatePermissions = Object.keys(PERMISSION_LABELS)

export function formatPermissionLabel(permission: string): string {
  return PERMISSION_LABELS[permission] ?? permission
}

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
      <summary>Edit permissions</summary>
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
            {formatPermissionLabel(permission)}
          </label>
        ))}
        <button type="button" className="row-action" disabled={actionLoading} onClick={() => onSave(userId)}>
          Save permissions
        </button>
      </div>
    </details>
  )
}

interface PermissionCheckboxesProps {
  selected: string[]
  onToggle: (permission: string, checked: boolean) => void
  onSelectAll: () => void
  onClearAll: () => void
}

function PermissionCheckboxes({ selected, onToggle, onSelectAll, onClearAll }: PermissionCheckboxesProps) {
  return (
    <div style={{ border: '1px solid #d9e3de', borderRadius: 8, padding: 12, background: '#f8fbf9' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10, gap: 8, flexWrap: 'wrap' }}>
        <span style={{ fontSize: 12, fontWeight: 700, color: '#17382e' }}>
          Allowed Permissions ({selected.length} selected)
        </span>
        <div style={{ display: 'flex', gap: 6 }}>
          <button type="button" className="row-action" onClick={onSelectAll}>Select all</button>
          <button type="button" className="row-action" onClick={onClearAll}>Clear</button>
        </div>
      </div>
      <div style={{ display: 'grid', gap: 10 }}>
        {PERMISSION_GROUPS.map((group) => (
          <div key={group.label}>
            <div style={{ fontSize: 11, fontWeight: 700, textTransform: 'uppercase', letterSpacing: '0.4px', color: '#52645c', marginBottom: 5 }}>
              {group.label}
            </div>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(185px, 1fr))', gap: 6 }}>
              {group.keys.map((perm) => (
                <label
                  key={perm}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 7,
                    fontSize: 12,
                    color: '#18352d',
                    cursor: 'pointer',
                    padding: '4px 6px',
                    borderRadius: 5,
                    background: selected.includes(perm) ? '#eaf7f0' : 'transparent'
                  }}
                >
                  <input
                    type="checkbox"
                    style={{ accentColor: '#0f766e' }}
                    checked={selected.includes(perm)}
                    onChange={(e) => onToggle(perm, e.target.checked)}
                  />
                  <span>{formatPermissionLabel(perm)}</span>
                </label>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}

interface AssociatesTableProps {
  associates: AssociateUser[]
  actionLoading: boolean
  onEditPermissions: (associate: AssociateUser) => void
  onToggleStatus: (associate: AssociateUser) => void
}

export function AssociatesTable({
  associates,
  actionLoading,
  onEditPermissions,
  onToggleStatus
}: AssociatesTableProps) {
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Associate</th>
            <th>Role</th>
            <th>Status</th>
            <th>Permissions</th>
            <th>Enrolled</th>
            <th>Actions</th>
          </tr>
        </thead>
        <tbody>
          {associates.map((assoc) => {
            const perms = Array.isArray(assoc.permissions) ? assoc.permissions : []
            return (
              <tr key={String(assoc.id)} style={{ verticalAlign: 'top' }}>
                <td>
                  <strong>{assoc.full_name}</strong>
                  <small>{assoc.email}</small>
                </td>
                <td><StatusBadge value={assoc.role} /></td>
                <td><StatusBadge value={assoc.is_active ? 'active' : 'disabled'} /></td>
                <td style={{ whiteSpace: 'normal', maxWidth: 340 }}>
                  {perms.length === 0 ? (
                    <span style={{ fontSize: 12, color: '#52645c' }}>No permissions assigned</span>
                  ) : (
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                      {perms.slice(0, 4).map((perm) => (
                        <span
                          key={perm}
                          style={{
                            fontSize: 11,
                            padding: '2px 7px',
                            borderRadius: 999,
                            background: '#eaf7f0',
                            color: '#147252',
                            border: '1px solid #cce8d8',
                            fontWeight: 600
                          }}
                        >
                          {formatPermissionLabel(perm)}
                        </span>
                      ))}
                      {perms.length > 4 && (
                        <span style={{ fontSize: 11, color: '#52645c', alignSelf: 'center' }}>
                          +{perms.length - 4} more
                        </span>
                      )}
                    </div>
                  )}
                </td>
                <td>{safeDateLabel(assoc.created_at)}</td>
                <td>
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                    <button
                      type="button"
                      className="btn-sm btn-approve"
                      disabled={actionLoading}
                      onClick={() => onEditPermissions(assoc)}
                    >
                      <Shield size={13} /> Edit Permissions
                    </button>
                    <button
                      type="button"
                      className={assoc.is_active ? 'btn-sm btn-reject' : 'btn-sm btn-action'}
                      disabled={actionLoading}
                      onClick={() => onToggleStatus(assoc)}
                    >
                      <Power size={13} /> {assoc.is_active ? 'Disable' : 'Enable'}
                    </button>
                  </div>
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

interface EnrollAssociateModalProps {
  open: boolean
  onClose: () => void
  onEnrolled: (message: string) => void
}

export function EnrollAssociateModal({ open, onClose, onEnrolled }: EnrollAssociateModalProps) {
  const [fullName, setFullName] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [permissions, setPermissions] = useState<string[]>(['inventory.view', 'sales.view', 'sales.create'])
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!open) return
    setFullName('')
    setEmail('')
    setPassword('')
    setPermissions(['inventory.view', 'sales.view', 'sales.create'])
    setError('')
    setSaving(false)
  }, [open])

  const handleToggle = (perm: string, checked: boolean) => {
    setPermissions((prev) =>
      checked ? (prev.includes(perm) ? prev : [...prev, perm]) : prev.filter((p) => p !== perm)
    )
  }

  const handleSubmit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    if (saving) return
    const trimmedName = fullName.trim()
    const trimmedEmail = email.trim().toLowerCase()
    if (trimmedName.length < 2) {
      setError('Full name must be at least 2 characters.')
      return
    }
    if (password.length < 8) {
      setError('Password must be at least 8 characters.')
      return
    }
    setSaving(true)
    setError('')
    try {
      await api('/api/business/associates', {
        method: 'POST',
        body: JSON.stringify({
          full_name: trimmedName,
          email: trimmedEmail,
          password,
          permissions
        })
      })
      onEnrolled(`Associate "${trimmedName}" enrolled successfully.`)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not enroll associate.')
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
      title="Enroll Associate"
      titleId="enroll-associate-heading"
      error={error}
      className="max-w-2xl!"
    >
      <p style={{ margin: '0 0 10px', fontSize: 13, color: '#52645c' }}>
        Create a store associate account scoped to your business. Associates cannot access AI forecasting or chat tools.
      </p>
      <form onSubmit={(e) => void handleSubmit(e)} style={{ display: 'grid', gap: 14 }}>
        <div className="form-grid" style={{ gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', margin: 0 }}>
          <label>
            Full Name *
            <input
              name="full_name"
              required
              minLength={2}
              maxLength={120}
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
              placeholder="e.g., Priya Sharma"
            />
          </label>
          <label>
            Email *
            <input
              name="email"
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="associate@store.example"
            />
          </label>
          <label style={{ gridColumn: '1 / -1' }}>
            Password *
            <input
              name="password"
              type="password"
              required
              minLength={8}
              maxLength={128}
              autoComplete="new-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Min. 8 characters (12+ recommended)"
            />
            <small style={{ fontWeight: 400, color: '#52645c', fontSize: 11 }}>
              Use at least 8 characters (12+ recommended with uppercase, lowercase, and a number).
            </small>
          </label>
        </div>

        <PermissionCheckboxes
          selected={permissions}
          onToggle={handleToggle}
          onSelectAll={() => setPermissions([...associatePermissions])}
          onClearAll={() => setPermissions([])}
        />

        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <button type="button" className="secondary-button" disabled={saving} onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="primary-button" disabled={saving}>
            {saving ? 'Enrolling…' : 'Enroll User'}
          </button>
        </div>
      </form>
    </Modal>
  )
}

interface EditAssociatePermissionsModalProps {
  associate: AssociateUser | null
  onClose: () => void
  onSaved: (message: string) => void
}

export function EditAssociatePermissionsModal({
  associate,
  onClose,
  onSaved
}: EditAssociatePermissionsModalProps) {
  const [permissions, setPermissions] = useState<string[]>([])
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!associate) return
    setPermissions(Array.isArray(associate.permissions) ? [...associate.permissions] : [])
    setError('')
    setSaving(false)
  }, [associate])

  const handleToggle = (perm: string, checked: boolean) => {
    setPermissions((prev) =>
      checked ? (prev.includes(perm) ? prev : [...prev, perm]) : prev.filter((p) => p !== perm)
    )
  }

  const handleSubmit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    if (!associate || saving) return
    setSaving(true)
    setError('')
    try {
      await api(`/api/business/associates/${encodeURIComponent(String(associate.id))}/permissions`, {
        method: 'PUT',
        body: JSON.stringify({ permissions })
      })
      onSaved(`Permissions updated for "${associate.full_name}".`)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not update permissions.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <Modal
      open={Boolean(associate)}
      onClose={() => {
        if (!saving) onClose()
      }}
      closeOnBackdrop={!saving}
      title={associate ? `Edit Permissions — ${associate.full_name}` : 'Edit Permissions'}
      titleId="edit-assoc-perms-heading"
      error={error}
      className="max-w-2xl!"
    >
      {associate && (
        <form onSubmit={(e) => void handleSubmit(e)} style={{ display: 'grid', gap: 14 }}>
          <p style={{ margin: 0, fontSize: 13, color: '#52645c' }}>
            Select which store operations <strong>{associate.email}</strong> can perform. Changes take effect immediately.
          </p>
          <PermissionCheckboxes
            selected={permissions}
            onToggle={handleToggle}
            onSelectAll={() => setPermissions([...associatePermissions])}
            onClearAll={() => setPermissions([])}
          />
          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
            <button type="button" className="secondary-button" disabled={saving} onClick={onClose}>
              Cancel
            </button>
            <button type="submit" className="primary-button" disabled={saving}>
              {saving ? 'Saving…' : 'Save Permissions'}
            </button>
          </div>
        </form>
      )}
    </Modal>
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
          <input name="full_name" required minLength={2} maxLength={120} placeholder="Jane Doe" style={{ width: '100%', padding: '6px 10px', borderRadius: 6, border: '1px solid #d9e3de' }} />
        </div>
        <div>
          <label style={{ display: 'block', fontSize: 12, fontWeight: 600, marginBottom: 4 }}>Email</label>
          <input name="email" type="email" required placeholder="user@inventory.example.com" style={{ width: '100%', padding: '6px 10px', borderRadius: 6, border: '1px solid #d9e3de' }} />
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
            style={{ width: '100%', padding: '6px 10px', borderRadius: 6, border: '1px solid #d9e3de' }}
          />
          <small style={{ display: 'block', marginTop: 4, fontSize: 11, color: '#52645c' }}>
            At least 12 characters with uppercase, lowercase, and a number.
          </small>
        </div>
        <div>
          <label style={{ display: 'block', fontSize: 12, fontWeight: 600, marginBottom: 4 }}>Role</label>
          <select name="role" required style={{ width: '100%', padding: '6px 10px', borderRadius: 6, border: '1px solid #d9e3de' }}>
            <option value="associate">Associate</option>
            {currentUser?.role === 'admin' && <option value="admin">Administrator</option>}
          </select>
        </div>
        {currentUser?.role === 'admin' && (
          <div>
            <label style={{ display: 'block', fontSize: 12, fontWeight: 600, marginBottom: 4 }}>Business Workspace</label>
            <select name="business_id" style={{ width: '100%', padding: '6px 10px', borderRadius: 6, border: '1px solid #d9e3de' }}>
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
