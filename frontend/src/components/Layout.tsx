import { useEffect, useState } from 'react'
import { BarChart3, Bot, Boxes, BrainCircuit, ClipboardList, FileText, LineChart, LogOut, Menu, Package, PanelLeftClose, PanelLeftOpen, ShoppingCart, Truck, Users, Warehouse, FilePlus2, ShieldCheck, Receipt, X } from 'lucide-react'
import type { User } from '../types'

export type PageKey =
  | 'dashboard'
  | 'data-input'
  | 'products'
  | 'inventory'
  | 'checkout'
  | 'sales'
  | 'receipts'
  | 'reorders'
  | 'orders'
  | 'suppliers'
  | 'forecasts'
  | 'waste'
  | 'analytics'
  | 'chat'
  | 'knowledge'
  | 'models'
  | 'admin'
  | 'users'
  | 'settings'

interface NavLinkItem {
  key: PageKey
  label: string
  icon: typeof Boxes
  adminOnly?: boolean
  ownerOnly?: boolean
  generalAi?: boolean
  receiptAi?: boolean
}

const allLinks: NavLinkItem[] = [
  { key: 'dashboard', label: 'Overview', icon: BarChart3 },
  { key: 'products', label: 'Products & Master Catalog', icon: Package },
  { key: 'receipts', label: 'Receipt Intake', icon: Receipt, receiptAi: true },
  { key: 'reorders', label: 'Reorder Replenishment', icon: ShoppingCart },
  { key: 'inventory', label: 'Inventory & Batches', icon: Warehouse },
  { key: 'checkout', label: 'POS Checkout', icon: ShoppingCart },
  { key: 'sales', label: 'Sales Activity', icon: LineChart },
  { key: 'orders', label: 'Purchase Orders', icon: FileText },
  { key: 'suppliers', label: 'Suppliers', icon: Truck },
  { key: 'data-input', label: 'Data Input Studio', icon: FilePlus2 },
  { key: 'forecasts', label: 'Demand Forecasting', icon: BrainCircuit, generalAi: true },
  { key: 'waste', label: 'Waste & Expiry Risk', icon: ClipboardList, generalAi: true },
  { key: 'analytics', label: 'What-If Simulation', icon: BarChart3, generalAi: true },
  { key: 'chat', label: 'AI Copilot Chat', icon: Bot, generalAi: true },
  { key: 'knowledge', label: 'Knowledge Base (RAG)', icon: FileText, generalAi: true },
  { key: 'users', label: 'User Enroll', icon: Users, ownerOnly: true },
  { key: 'settings', label: 'System Settings', icon: Boxes, adminOnly: true },
  { key: 'admin', label: 'Administrator Portal', icon: ShieldCheck, adminOnly: true },
]

export function canAccessPage(user: User, page: PageKey): boolean {
  const link = allLinks.find(item => item.key === page)
  if (!link) return false

  if (user.role === 'admin') {
    return page === 'dashboard' || page === 'admin' || page === 'settings'
  }

  if (user.role === 'associate') {
    if (link.generalAi) return false
    if (link.adminOnly || link.ownerOnly || page === 'settings') return false
    if (link.receiptAi) {
      if (!user.permissions || user.permissions.length === 0) return false
      return user.permissions.some(p => p.startsWith('receipt.') || p === 'all')
    }
    return true
  }

  // Business Owner sees business tools, receipt AI, general AI, and User Enroll (not admin/settings)
  return !link.adminOnly && page !== 'settings'
}

export default function Layout({
  page,
  setPage,
  user,
  onLogout,
  children
}: {
  page: PageKey
  setPage: (p: PageKey) => void
  user: User
  onLogout: () => void
  children: React.ReactNode
}) {
  const roleLabel =
    user.role === 'admin'
      ? 'Administrator'
      : user.role === 'business_owner'
      ? 'Business Owner'
      : 'Associate'

  // Determine allowed navigation links strictly according to RBAC
  const visibleLinks = allLinks
    .filter(link => canAccessPage(user, link.key))
    .map(link => {
      if (user.role === 'admin' && link.key === 'dashboard') {
        return { ...link, label: 'Global Overview' }
      }
      return link
    })

  const [collapsed, setCollapsed] = useState<boolean>(() => {
    try {
      return localStorage.getItem('stockwise_sidebar_collapsed') === 'true'
    } catch {
      return false
    }
  })
  const [mobileOpen, setMobileOpen] = useState(false)

  useEffect(() => {
    if (!mobileOpen) return
    const prevOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setMobileOpen(false)
    }
    window.addEventListener('keydown', onKeyDown)
    return () => {
      document.body.style.overflow = prevOverflow
      window.removeEventListener('keydown', onKeyDown)
    }
  }, [mobileOpen])

  const handleSelectPage = (target: PageKey) => {
    setPage(target)
    setMobileOpen(false)
  }

  const activeLabel = visibleLinks.find(l => l.key === page)?.label || 'Stockwise AI'

  const toggleCollapsed = () => {
    setCollapsed(prev => {
      const next = !prev
      try {
        localStorage.setItem('stockwise_sidebar_collapsed', String(next))
      } catch {
        // ignore storage errors
      }
      return next
    })
  }

  const avatarInitial = (user.full_name || '?').trim().charAt(0).toUpperCase() || '?'

  return (
    <div className="app-shell">
      <header className="mobile-topbar">
        <button
          type="button"
          className="mobile-menu-btn"
          onClick={() => setMobileOpen(prev => !prev)}
          aria-label={mobileOpen ? 'Close navigation menu' : 'Open navigation menu'}
          aria-expanded={mobileOpen}
          aria-controls="primary-sidebar"
        >
          {mobileOpen ? <X size={21} /> : <Menu size={21} />}
        </button>
        <div className="mobile-topbar-title">
          <span className="brand-mark mobile-brand-mark">S</span>
          <div className="mobile-topbar-text">
            <strong>Stockwise <b>AI</b></strong>
            <small>{activeLabel}</small>
          </div>
        </div>
        <div className="avatar mobile-topbar-avatar" aria-hidden="true">{avatarInitial}</div>
      </header>

      <div
        className={mobileOpen ? 'mobile-nav-backdrop open' : 'mobile-nav-backdrop'}
        aria-hidden="true"
        onClick={() => setMobileOpen(false)}
      />

      <aside
        id="primary-sidebar"
        className={[
          'sidebar',
          collapsed ? 'collapsed' : '',
          mobileOpen ? 'mobile-open' : '',
        ].filter(Boolean).join(' ')}
      >
        <div className="sidebar-header">
          <div className="brand">
            <span className="brand-mark">S</span>
            <span>
              Stockwise <b>AI</b>
            </span>
          </div>
          <button
            type="button"
            className="icon-button sidebar-toggle desktop-only-toggle"
            onClick={toggleCollapsed}
            aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            aria-expanded={!collapsed}
            title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          >
            {collapsed ? <PanelLeftOpen size={17} /> : <PanelLeftClose size={17} />}
          </button>
          <button
            type="button"
            className="icon-button mobile-drawer-close"
            onClick={() => setMobileOpen(false)}
            aria-label="Close navigation menu"
          >
            <X size={20} />
          </button>
        </div>
        <nav aria-label="Primary navigation">
          {visibleLinks.map(({ key, label, icon: Icon }) => (
            <button
              key={key}
              type="button"
              title={label}
              aria-label={label}
              aria-current={page === key ? 'page' : undefined}
              onClick={() => handleSelectPage(key)}
              className={page === key ? 'nav-link active' : 'nav-link'}
            >
              <Icon size={18} />
              <span>{label}</span>
            </button>
          ))}
        </nav>
        <div className="sidebar-user">
          <div className="avatar">{avatarInitial}</div>
          <div className="sidebar-user-meta">
            <strong>{user.full_name}</strong>
            <small>{roleLabel}</small>
            {user.business_name && (
              <small className="sidebar-business">{user.business_name}</small>
            )}
          </div>
          <button type="button" aria-label="Log out" className="icon-button logout-button" onClick={onLogout} title="Sign Out">
            <LogOut size={17} />
          </button>
        </div>
      </aside>
      <main className="content">{children}</main>
    </div>
  )
}

