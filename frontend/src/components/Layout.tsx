import { useCallback, useEffect, useRef, useState } from 'react'
import {
  BookOpen,
  Bot,
  BrainCircuit,
  ClipboardList,
  FilePlus2,
  FileText,
  LayoutDashboard,
  LineChart,
  LogOut,
  Package,
  Pin,
  PinOff,
  Receipt,
  Repeat2,
  Settings2,
  ShieldCheck,
  ShoppingCart,
  SlidersHorizontal,
  Truck,
  Users,
  Warehouse,
  X,
} from 'lucide-react'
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

type DesktopSidebarStage = 'hidden' | 'rail' | 'expanded'

interface NavLinkItem {
  key: PageKey
  label: string
  icon: typeof Package
  adminOnly?: boolean
  ownerOnly?: boolean
  generalAi?: boolean
  receiptAi?: boolean
}

const allLinks: NavLinkItem[] = [
  { key: 'dashboard', label: 'Overview', icon: LayoutDashboard },
  { key: 'products', label: 'Products & Master Catalog', icon: Package },
  { key: 'receipts', label: 'Receipt Intake', icon: Receipt, receiptAi: true },
  { key: 'reorders', label: 'Reorder Replenishment', icon: Repeat2 },
  { key: 'inventory', label: 'Inventory & Batches', icon: Warehouse },
  { key: 'checkout', label: 'POS Checkout', icon: ShoppingCart },
  { key: 'sales', label: 'Sales Activity', icon: LineChart },
  { key: 'orders', label: 'Purchase Orders', icon: FileText },
  { key: 'suppliers', label: 'Suppliers', icon: Truck },
  { key: 'data-input', label: 'Data Input Studio', icon: FilePlus2 },
  { key: 'forecasts', label: 'Demand Forecasting', icon: BrainCircuit, generalAi: true },
  { key: 'waste', label: 'Waste & Expiry Risk', icon: ClipboardList, generalAi: true },
  { key: 'analytics', label: 'What-If Simulation', icon: SlidersHorizontal, generalAi: true },
  { key: 'chat', label: 'AI Copilot Chat', icon: Bot, generalAi: true },
  { key: 'knowledge', label: 'Knowledge Base (RAG)', icon: BookOpen, generalAi: true },
  { key: 'users', label: 'User Enroll', icon: Users, ownerOnly: true },
  { key: 'settings', label: 'System Settings', icon: Settings2, adminOnly: true },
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
  children,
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

  const visibleLinks = allLinks
    .filter(link => canAccessPage(user, link.key))
    .map(link => {
      if (user.role === 'admin' && link.key === 'dashboard') {
        return { ...link, label: 'Global Overview' }
      }
      return link
    })

  // Desktop 3-stage logo-docked sidebar: hidden -> rail (hover near logo) -> expanded (hover on rail)
  const [pinned, setPinned] = useState<boolean>(() => {
    try {
      return localStorage.getItem('stockwise_sidebar_pinned') === 'true'
    } catch {
      return false
    }
  })
  const [desktopStage, setDesktopStage] = useState<DesktopSidebarStage>(() =>
    pinned ? 'expanded' : 'hidden'
  )
  const [mobileOpen, setMobileOpen] = useState(false)
  const [isMobileViewport, setIsMobileViewport] = useState<boolean>(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false
    return window.matchMedia('(max-width: 900px)').matches
  })

  const closeTimerRef = useRef<number | null>(null)
  const mainRef = useRef<HTMLElement>(null)
  const sidebarRef = useRef<HTMLElement>(null)
  const mobileLogoRef = useRef<HTMLButtonElement>(null)
  const desktopLogoRef = useRef<HTMLButtonElement>(null)
  const touchStartXRef = useRef<number | null>(null)
  const touchStartYRef = useRef<number | null>(null)

  const clearCloseTimer = useCallback(() => {
    if (closeTimerRef.current !== null) {
      window.clearTimeout(closeTimerRef.current)
      closeTimerRef.current = null
    }
  }, [])

  const scheduleHide = useCallback(() => {
    if (pinned) return
    clearCloseTimer()
    closeTimerRef.current = window.setTimeout(() => {
      const active = document.activeElement
      if (sidebarRef.current && active && sidebarRef.current.contains(active)) return
      setDesktopStage('hidden')
    }, 220)
  }, [clearCloseTimer, pinned])

  useEffect(() => () => clearCloseTimer(), [clearCloseTimer])

  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return
    const mq = window.matchMedia('(max-width: 900px)')
    const sync = () => {
      setIsMobileViewport(mq.matches)
      if (!mq.matches) setMobileOpen(false)
    }
    sync()
    mq.addEventListener?.('change', sync)
    return () => mq.removeEventListener?.('change', sync)
  }, [])

  // Keep main inert & body scroll locked when mobile drawer is open
  useEffect(() => {
    const mainEl = mainRef.current as (HTMLElement & { inert?: boolean }) | null
    if (isMobileViewport && mobileOpen) {
      const prevOverflow = document.body.style.overflow
      document.body.style.overflow = 'hidden'
      if (mainEl) mainEl.inert = true
      return () => {
        document.body.style.overflow = prevOverflow
        if (mainEl) mainEl.inert = false
      }
    }
    if (mainEl) mainEl.inert = false
  }, [isMobileViewport, mobileOpen])

  // Escape closes mobile drawer (and unpinned desktop sidebar)
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      if (mobileOpen) {
        setMobileOpen(false)
        mobileLogoRef.current?.focus()
      } else if (!pinned && desktopStage !== 'hidden') {
        setDesktopStage('hidden')
        desktopLogoRef.current?.focus()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [mobileOpen, pinned, desktopStage])

  const handleSelectPage = (target: PageKey) => {
    setPage(target)
    setMobileOpen(false)
    if (!pinned && !isMobileViewport) {
      clearCloseTimer()
      setDesktopStage('hidden')
    }
  }

  const togglePin = () => {
    setPinned(prev => {
      const next = !prev
      try {
        localStorage.setItem('stockwise_sidebar_pinned', String(next))
      } catch {
        // ignore storage errors
      }
      setDesktopStage(next ? 'expanded' : 'rail')
      return next
    })
  }

  const handleDesktopLogoEnter = () => {
    if (isMobileViewport) return
    clearCloseTimer()
    setDesktopStage(prev => (prev === 'expanded' || pinned ? 'expanded' : 'rail'))
  }

  const handleDesktopLogoClick = () => {
    if (isMobileViewport) return
    clearCloseTimer()
    if (pinned) {
      togglePin()
      setDesktopStage('hidden')
      return
    }
    setDesktopStage(prev => (prev === 'hidden' ? 'expanded' : 'hidden'))
  }

  const handleSidebarEnter = () => {
    if (isMobileViewport) return
    clearCloseTimer()
  }

  const handleRailBodyEnter = () => {
    if (isMobileViewport) return
    clearCloseTimer()
    setDesktopStage('expanded')
  }

  const handleSidebarBlur = (e: React.FocusEvent<HTMLElement>) => {
    if (isMobileViewport || pinned) return
    const next = e.relatedTarget as Node | null
    if (next && (sidebarRef.current?.contains(next) || desktopLogoRef.current?.contains(next))) {
      return
    }
    scheduleHide()
  }

  // Native-feeling swipe-left to close mobile drawer
  const handleTouchStart = (e: React.TouchEvent<HTMLElement>) => {
    if (!mobileOpen) return
    touchStartXRef.current = e.touches[0].clientX
    touchStartYRef.current = e.touches[0].clientY
  }

  const handleTouchEnd = (e: React.TouchEvent<HTMLElement>) => {
    if (!mobileOpen || touchStartXRef.current === null || touchStartYRef.current === null) return
    const dx = e.changedTouches[0].clientX - touchStartXRef.current
    const dy = Math.abs(e.changedTouches[0].clientY - touchStartYRef.current)
    touchStartXRef.current = null
    touchStartYRef.current = null
    if (dx < -60 && dy < 70) {
      setMobileOpen(false)
    }
  }

  const activeLabel = visibleLinks.find(l => l.key === page)?.label || 'Stockwise AI'
  const avatarInitial = (user.full_name || '?').trim().charAt(0).toUpperCase() || '?'
  const effectiveStage: DesktopSidebarStage = pinned ? 'expanded' : desktopStage

  const sidebarClasses = [
    'sidebar',
    `stage-${effectiveStage}`,
    pinned ? 'is-pinned' : '',
    mobileOpen ? 'mobile-open' : '',
  ]
    .filter(Boolean)
    .join(' ')

  return (
    <div className={pinned ? 'app-shell sidebar-is-pinned' : 'app-shell'}>
      {/* Desktop logo hover zone: hovering near the logo opens the thin symbol rail */}
      <div
        className={`logo-dock-zone stage-${effectiveStage}`}
        onMouseEnter={handleDesktopLogoEnter}
        onMouseLeave={scheduleHide}
      >
        <button
          ref={desktopLogoRef}
          type="button"
          className="logo-dock-trigger"
          onClick={handleDesktopLogoClick}
          onFocus={handleDesktopLogoEnter}
          aria-label={effectiveStage === 'hidden' ? 'Open Stockwise navigation menu' : 'Toggle Stockwise navigation menu'}
          aria-expanded={effectiveStage !== 'hidden'}
          aria-controls="primary-sidebar"
          title="Hover near logo for icons, hover box for menu"
        >
          <span className="brand-mark logo-dock-mark" aria-hidden="true">S</span>
          <span className="logo-dock-dot" aria-hidden="true" />
        </button>
      </div>

      {/* Mobile top bar: ONLY touching the Stockwise logo opens the hidden sidebar */}
      <header className="mobile-topbar">
        <button
          ref={mobileLogoRef}
          type="button"
          className={mobileOpen ? 'mobile-logo-trigger open' : 'mobile-logo-trigger'}
          onClick={() => setMobileOpen(prev => !prev)}
          aria-label={mobileOpen ? 'Close navigation menu' : 'Tap Stockwise logo to open navigation menu'}
          aria-expanded={mobileOpen}
          aria-controls="primary-sidebar"
        >
          <span className="brand-mark mobile-brand-mark" aria-hidden="true">S</span>
          <span className="logo-tap-ring" aria-hidden="true" />
        </button>
        <div className="mobile-topbar-text">
          <strong>Stockwise <b>AI</b></strong>
          <small>{activeLabel}</small>
        </div>
        <div className="avatar mobile-topbar-avatar" aria-hidden="true">{avatarInitial}</div>
      </header>

      <div
        className={mobileOpen ? 'mobile-nav-backdrop open' : 'mobile-nav-backdrop'}
        aria-hidden="true"
        onClick={() => setMobileOpen(false)}
      />

      <aside
        ref={sidebarRef}
        id="primary-sidebar"
        className={sidebarClasses}
        aria-label="Primary sidebar"
        onMouseEnter={handleSidebarEnter}
        onMouseLeave={scheduleHide}
        onBlur={handleSidebarBlur}
        onTouchStart={handleTouchStart}
        onTouchEnd={handleTouchEnd}
      >
        <div className="sidebar-header">
          <div className="brand">
            <span className="brand-mark" aria-hidden="true">S</span>
            <span className="brand-label">
              Stockwise <b>AI</b>
            </span>
          </div>
          <button
            type="button"
            className="icon-button sidebar-pin-btn desktop-only-toggle"
            onClick={togglePin}
            aria-label={pinned ? 'Auto-hide sidebar into logo' : 'Pin sidebar open'}
            aria-pressed={pinned}
            title={pinned ? 'Auto-hide into logo' : 'Pin sidebar open'}
          >
            {pinned ? <PinOff size={16} /> : <Pin size={16} />}
          </button>
          <button
            type="button"
            className="icon-button mobile-drawer-close"
            onClick={() => setMobileOpen(false)}
            aria-label="Close navigation menu"
          >
            <X size={19} />
          </button>
        </div>
        <nav
          aria-label="Primary navigation"
          onMouseEnter={handleRailBodyEnter}
        >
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
              <Icon size={18} aria-hidden="true" />
              <span className="nav-label">{label}</span>
            </button>
          ))}
        </nav>
        <div className="sidebar-user" onMouseEnter={handleRailBodyEnter}>
          <div className="avatar" aria-hidden="true">{avatarInitial}</div>
          <div className="sidebar-user-meta">
            <strong>{user.full_name}</strong>
            <small>{roleLabel}</small>
            {user.business_name && (
              <small className="sidebar-business">{user.business_name}</small>
            )}
          </div>
          <button
            type="button"
            aria-label="Log out"
            className="icon-button logout-button"
            onClick={onLogout}
            title="Sign Out"
          >
            <LogOut size={17} aria-hidden="true" />
          </button>
        </div>
      </aside>

      <main ref={mainRef} className="content">{children}</main>
    </div>
  )
}
