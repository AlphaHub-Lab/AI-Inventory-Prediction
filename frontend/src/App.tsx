import { lazy, Suspense, useEffect, useState } from 'react'
import Layout, { canAccessPage, type PageKey } from './components/Layout'
import { api, clearSession, type ApiError } from './lib/api'
import type { User } from './types'
import LoginPage from './pages/LoginPage'
const DashboardPage = lazy(() => import('./pages/DashboardPage'))
const AdminDashboardPage = lazy(() => import('./pages/AdminDashboardPage'))
const ProductsPage = lazy(() => import('./pages/ProductsPage'))
const DataPage = lazy(() => import('./pages/DataPage'))
const ChatPage = lazy(() => import('./pages/ChatPage'))
const DataInputPage = lazy(() => import('./pages/DataInputPage'))
const AdminPage = lazy(() => import('./pages/AdminPage'))
const CheckoutPage = lazy(() => import('./pages/CheckoutPage'))
const ReorderPage = lazy(() => import('./pages/ReorderPage'))
const ReceiptsPage = lazy(() => import('./pages/ReceiptsPage'))

import ErrorBoundary from './components/ErrorBoundary'
import LoadingState from './components/LoadingState'

const VALID_PAGES: PageKey[] = [
  'dashboard', 'data-input', 'products', 'inventory', 'checkout', 'sales', 'receipts', 'forecasts',
  'waste', 'reorders', 'orders', 'suppliers', 'analytics',
  'chat', 'knowledge', 'models', 'admin', 'users', 'settings'
]

function App() {
  const [user, setUser] = useState<User | null>(null)
  const [page, setPageState] = useState<PageKey>(() => {
    const hash = window.location.hash.replace(/^#\/?/, '') as PageKey
    return VALID_PAGES.includes(hash) ? hash : 'dashboard'
  })
  const [checking, setChecking] = useState(true)
  const [slowBoot, setSlowBoot] = useState(false)
  const [bootError, setBootError] = useState('')

  const setPage = (newPage: PageKey) => {
    const target = user && !canAccessPage(user, newPage) ? 'dashboard' : newPage
    setPageState(target)
    window.location.hash = target
  }

  useEffect(() => {
    const onHashChange = () => {
      const hash = window.location.hash.replace(/^#\/?/, '') as PageKey
      if (VALID_PAGES.includes(hash)) {
        setPageState(hash)
      }
    }
    window.addEventListener('hashchange', onHashChange)
    return () => window.removeEventListener('hashchange', onHashChange)
  }, [])

  useEffect(() => {
    const onSessionExpired = () => {
      sessionStorage.removeItem('inventory_checkout_cart')
      setUser(null)
    }
    window.addEventListener('session-expired', onSessionExpired)
    return () => window.removeEventListener('session-expired', onSessionExpired)
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    // Real-time cookie session authentication check on startup
    api<User>('/api/auth/me', { signal: controller.signal })
      .then(profile => {
        setBootError('')
        setUser(profile)
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return
        clearSession()
        setUser(null)
        const status = (err as ApiError | undefined)?.status
        if (status !== 401) {
          setBootError(err instanceof Error ? err.message : 'Unable to reach the server to verify your session.')
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setChecking(false)
      })
    return () => controller.abort()
  }, [])

  useEffect(() => {
    if (!user) return
    if (!canAccessPage(user, page)) {
      setPageState('dashboard')
      if (window.location.hash !== '#dashboard') {
        window.location.hash = 'dashboard'
      }
    }
  }, [user, page])

  const logout = () => {
    void api('/api/auth/logout', { method: 'POST' }).catch(() => {})
    clearSession()
    sessionStorage.removeItem('inventory_checkout_cart')
    setBootError('')
    setUser(null)
    setPageState('dashboard')
    window.history.replaceState(null, '', `${window.location.pathname}${window.location.search}`)
  }

  useEffect(() => {
    if (!checking) {
      setSlowBoot(false)
      return
    }
    const timer = window.setTimeout(() => setSlowBoot(true), 4_000)
    return () => window.clearTimeout(timer)
  }, [checking])

  if (checking) {
    return (
      <LoadingState
        className="boot-screen"
        label={slowBoot ? 'Waking up the server… This may take a moment.' : 'Connecting securely to Stockwise AI…'}
      />
    )
  }
  if (!user) {
    return (
      <>
        {bootError && (
          <div className="error-state" role="alert" style={{ margin: '12px 16px 0', display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
            <span>{bootError}</span>
            <button type="button" className="text-action" onClick={() => setBootError('')}>Dismiss</button>
          </div>
        )}
        <LoginPage onLogin={loggedIn => { setBootError(''); setUser(loggedIn) }}/>
      </>
    )
  }

  const activePage: PageKey = canAccessPage(user, page) ? page : 'dashboard'
  let view: React.ReactNode
  if (activePage === 'dashboard' && user.role === 'admin') view = <AdminDashboardPage onNavigate={setPage}/>
  else if (activePage === 'dashboard') view = <DashboardPage onNavigate={setPage}/>
  else if (activePage === 'admin' && user.role === 'admin') view = <AdminPage currentUser={user}/>
  else if (activePage === 'data-input') view = <DataInputPage/>
  else if (activePage === 'products') view = <ProductsPage/>
  else if (activePage === 'checkout') view = <CheckoutPage currentUser={user}/>
  else if (activePage === 'reorders') view = <ReorderPage currentUser={user} onNavigate={setPage}/>
  else if (activePage === 'receipts') view = <ReceiptsPage currentUser={user} onNavigate={setPage}/>
  else if (activePage === 'chat') view = <ChatPage/>
  else view = <DataPage kind={activePage} currentUser={user}/>

  return (
    <Layout page={activePage} setPage={setPage} user={user} onLogout={logout}>
      <ErrorBoundary key={activePage}>
        <Suspense fallback={<LoadingState label="Loading workspace…" />}>
          {view}
        </Suspense>
      </ErrorBoundary>
    </Layout>
  )
}

export default App
