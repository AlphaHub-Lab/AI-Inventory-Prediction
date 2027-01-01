import { handleTabNavigation } from '../lib/tabNavigation'
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  Calendar,
  CheckCircle2,
  Clock,
  Download,
  ExternalLink,
  FileCheck2,
  History,
  Layers,
  Plus,
  RefreshCw,
  ShoppingCart,
  TrendingUp,
  Truck,
  UploadCloud,
  X
} from 'lucide-react'
import { api, apiResponse } from '../lib/api'
import { formatINR, localDate } from '../lib/format'
import LoadingState from '../components/LoadingState'
import type { PageKey } from '../components/Layout'
import PendingReordersTable from '../components/reorders/PendingReordersTable'
import LowStockTab from '../components/reorders/LowStockTab'
import { ExpiredStockTab, ExpiringSoonTab } from '../components/reorders/ExpiryTabs'
import SuggestedReordersTab from '../components/reorders/SuggestedReordersTab'
import PreviouslyOrderedTab from '../components/reorders/PreviouslyOrderedTab'
import CompletedReordersTab from '../components/reorders/CompletedReordersTab'
import HistoryTab from '../components/reorders/HistoryTab'
const ReceiveModal = lazy(() => import('../components/reorders/ReceiveModal'))
const WholesalerModal = lazy(() => import('../components/reorders/WholesalerModal'))
const ManualAddModal = lazy(() => import('../components/reorders/ManualAddModal'))
import {
  ALLOWED_WHOLESALER_EXTENSIONS,
  MAX_WHOLESALER_FILE_BYTES,
  getFileExtension,
  type PendingFilterMode,
  type PendingReorderRow,
  type ReceiveModalItem,
  type ReorderTabId,
  type StoreCapabilityFlags,
  type WholesalerDocState
} from '../components/reorders/types'
import type {
  ReorderItem,
  ReorderOverview,
  StoreCapability,
  User,
  WholesalerCandidate
} from '../types'

interface NoticeAction {
  label: string
  onClick: () => void
}

export default function ReorderPage({
  currentUser,
  onNavigate
}: {
  currentUser: User
  onNavigate?: (page: PageKey) => void
}) {
  const [data, setData] = useState<ReorderOverview | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [activeTab, setActiveTab] = useState<ReorderTabId>('pending')
  const [pendingFilter, setPendingFilter] = useState<PendingFilterMode>('all')
  const [busyItem, setBusyItem] = useState<number | null>(null)
  const [syncing, setSyncing] = useState(false)
  const [creatingPO, setCreatingPO] = useState(false)
  const [selectedSupplierId, setSelectedSupplierId] = useState<string>('')
  const [successNotice, setSuccessNotice] = useState<string | null>(null)
  const [noticeAction, setNoticeAction] = useState<NoticeAction | null>(null)
  const [historyRefreshKey, setHistoryRefreshKey] = useState(0)

  const noticeTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const errorTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  const [editingItemId, setEditingItemId] = useState<number | null>(null)
  const [editQty, setEditQty] = useState<string>('10')
  const [savingItemId, setSavingItemId] = useState<number | null>(null)
  const [deletingItemId, setDeletingItemId] = useState<number | null>(null)
  const [selectedItemIds, setSelectedItemIds] = useState<number[]>([])
  const overviewAbortRef = useRef<AbortController | null>(null)
  const overviewSeqRef = useRef(0)

  useEffect(() => () => {
    overviewAbortRef.current?.abort()
  }, [])

  const [showAddModal, setShowAddModal] = useState(false)

  const [showReceiveModal, setShowReceiveModal] = useState(false)
  const [receiveItemsList, setReceiveItemsList] = useState<ReceiveModalItem[]>([])
  const [generalReceiveNote, setGeneralReceiveNote] = useState('Stock arrived at warehouse/store')
  const [receivingSubmitting, setReceivingSubmitting] = useState(false)
  const [receiveError, setReceiveError] = useState<string | null>(null)

  const [showWholesalerModal, setShowWholesalerModal] = useState(false)
  const [wholesalerUploading, setWholesalerUploading] = useState(false)
  const [wholesalerData, setWholesalerData] = useState<WholesalerDocState | null>(null)
  const [wholesalerConfirming, setWholesalerConfirming] = useState(false)
  const [wholesalerError, setWholesalerError] = useState<string | null>(null)

  const openPurchaseOrders = useCallback(() => {
    if (onNavigate) {
      onNavigate('orders')
    } else {
      window.location.hash = 'orders'
    }
  }, [onNavigate])

  const dismissNotice = useCallback(() => {
    if (noticeTimerRef.current) {
      clearTimeout(noticeTimerRef.current)
      noticeTimerRef.current = null
    }
    setSuccessNotice(null)
    setNoticeAction(null)
  }, [])

  const showNotice = useCallback((msg: string, ms = 5000, action: NoticeAction | null = null) => {
    if (noticeTimerRef.current) clearTimeout(noticeTimerRef.current)
    setError(null)
    setSuccessNotice(msg)
    setNoticeAction(action)
    noticeTimerRef.current = setTimeout(() => {
      setSuccessNotice(null)
      setNoticeAction(null)
      noticeTimerRef.current = null
    }, ms)
  }, [])

  const showError = useCallback((msg: string, ms = 0) => {
    if (errorTimerRef.current) clearTimeout(errorTimerRef.current)
    setError(msg)
    if (ms > 0) {
      errorTimerRef.current = setTimeout(() => {
        setError(null)
        errorTimerRef.current = null
      }, ms)
    }
  }, [])

  useEffect(() => {
    return () => {
      if (noticeTimerRef.current) clearTimeout(noticeTimerRef.current)
      if (errorTimerRef.current) clearTimeout(errorTimerRef.current)
    }
  }, [])

  const capability: StoreCapability = data?.store_capability || {
    name: 'Universal Store',
    business_type: currentUser.business_type || 'grocery',
    units: ['unit', 'kg', 'g', 'L', 'ml', 'piece', 'pack', 'box', 'set', 'pair'],
    default_unit: 'unit',
    allow_decimals: true,
    expiry_warning_days: 7,
    features: {
      weight: true,
      expiry: currentUser.business_type !== 'clothing' && currentUser.business_type !== 'stationery',
      batch: true,
      serial_number: true,
      size: currentUser.business_type === 'clothing',
      color: currentUser.business_type === 'clothing',
      variants: currentUser.business_type === 'clothing',
      pack_size: true
    }
  }

  const flags: StoreCapabilityFlags = {
    capability,
    isClothing: Boolean(capability.features.variants || capability.business_type === 'clothing'),
    supportsExpiry: capability.features.expiry ?? false,
    supportsBatch: capability.features.batch ?? true,
    supportsSerial: capability.features.serial_number ?? false,
    supportsPackSize: capability.features.pack_size ?? false,
    allowDecimals: capability.allow_decimals ?? true
  }

  const loadOverview = useCallback(async () => {
    overviewAbortRef.current?.abort()
    const controller = new AbortController()
    overviewAbortRef.current = controller
    const seq = ++overviewSeqRef.current
    setLoading(true)
    setError(null)
    try {
      const res = await api<ReorderOverview>('/api/reorders/overview', { signal: controller.signal })
      if (seq !== overviewSeqRef.current || controller.signal.aborted) return
      setData(res)
      setHistoryRefreshKey((k) => k + 1)
    } catch (err) {
      if (seq !== overviewSeqRef.current || controller.signal.aborted) return
      showError(err instanceof Error ? err.message : 'Failed to load reorder overview')
    } finally {
      if (seq === overviewSeqRef.current && !controller.signal.aborted) {
        setLoading(false)
      }
    }
  }, [showError])

  useEffect(() => {
    void loadOverview()
  }, [loadOverview])

  async function triggerAutoSync() {
    if (syncing) return
    setSyncing(true)
    try {
      const res = await api<{ message: string; synced_count: number }>('/api/reorders/auto-populate', {
        method: 'POST'
      })
      showNotice(res.message, 5000)
      await loadOverview()
    } catch (err) {
      showError(err instanceof Error ? err.message : 'Sync failed')
    } finally {
      setSyncing(false)
    }
  }

  async function handleExportCSV() {
    try {
      const exportUrl = selectedItemIds.length > 0
        ? `/api/reorders/export-csv?ids=${selectedItemIds.join(',')}`
        : '/api/reorders/export-csv'
      const response = await apiResponse(exportUrl)
      const blob = await response.blob()
      const url = window.URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `reorder-stock-${localDate()}.csv`
      document.body.appendChild(a)
      a.click()
      a.remove()
      setTimeout(() => window.URL.revokeObjectURL(url), 1000)
      showNotice('CSV sheet exported successfully with preserved barcodes and formatted columns.', 4000)
    } catch (err) {
      showError(err instanceof Error ? err.message : 'Failed to export CSV')
    }
  }

  async function addToReorder(item: ReorderItem, qty?: number, reason?: string) {
    if (busyItem === item.product_id) return
    setBusyItem(item.product_id)
    try {
      const rawQty = Number(qty ?? item.suggested_quantity ?? 10)
      const baseQty = Number.isFinite(rawQty) && rawQty > 0 ? rawQty : 10
      const selectedQty = !flags.allowDecimals && !Number.isInteger(baseQty)
        ? Math.max(1, Math.ceil(baseQty))
        : baseQty
      await api('/api/reorders/item', {
        method: 'POST',
        body: JSON.stringify({
          product_id: item.product_id,
          supplier_id: item.supplier_id,
          suggested_quantity: item.suggested_quantity,
          selected_quantity: selectedQty,
          source: item.source || 'reorder_hub',
          reason: reason || item.reason || 'Replenishment order',
          mode: 'increase'
        })
      })
      showNotice(`Added "${item.product_name}" (Qty: ${selectedQty} ${item.unit || ''}) to reorder basket.`, 4000)
      await loadOverview()
    } catch (err) {
      showError(err instanceof Error ? err.message : 'Could not add item to reorder list')
    } finally {
      setBusyItem(null)
    }
  }

  async function updatePendingItemQty(id: number) {
    if (savingItemId !== null || deletingItemId === id) return
    const qty = Number(editQty)
    if (!Number.isFinite(qty) || qty <= 0) {
      showError('Enter a valid requested quantity greater than zero.')
      return
    }
    if (!flags.allowDecimals && !Number.isInteger(qty)) {
      showError('Enter a whole-number quantity because this store tracks integer units.')
      return
    }
    setSavingItemId(id)
    try {
      await api(`/api/reorders/item/${id}`, {
        method: 'PUT',
        body: JSON.stringify({ selected_quantity: qty })
      })
      setEditingItemId(null)
      showNotice('Reorder quantity updated.', 3000)
      await loadOverview()
    } catch (err) {
      showError(err instanceof Error ? err.message : 'Could not update quantity')
    } finally {
      setSavingItemId(null)
    }
  }

  async function removePendingItem(id: number, productName: string) {
    if (deletingItemId !== null || savingItemId === id) return
    if (!window.confirm(`Are you sure you want to remove "${productName}" from the pending reorder list? (This will not delete the product itself).`)) {
      return
    }
    setDeletingItemId(id)
    try {
      await api(`/api/reorders/item/${id}`, { method: 'DELETE' })
      setSelectedItemIds((prev) => prev.filter((x) => x !== id))
      showNotice(`Removed "${productName}" from the reorder basket.`, 3500)
      await loadOverview()
    } catch (err) {
      showError(err instanceof Error ? err.message : 'Could not remove item')
    } finally {
      setDeletingItemId(null)
    }
  }

  function openReceiveModalForItems(itemsToReceive: PendingReorderRow[]) {
    if (!itemsToReceive.length) return
    const batchDate = localDate().replace(/-/g, '')
    setReceiveItemsList(
      itemsToReceive.map((item) => {
        const remaining = Math.max(Number(((item.selected_quantity || 0) - (item.received_quantity || 0)).toFixed(3)), 0)
        return {
          reorder_id: item.id,
          product_id: item.product_id,
          product_name: item.product_name,
          sku: item.sku,
          barcode: item.barcode || null,
          current_stock: item.current_stock,
          requested_quantity: item.selected_quantity || 10,
          already_received: item.received_quantity || 0,
          received_quantity: String(remaining > 0 ? remaining : item.selected_quantity || 10),
          unit: item.unit || 'unit',
          batch_number: `LOT-${batchDate}-${item.product_id}`,
          serial_number: '',
          expiry_date: '',
          purchase_price: String(item.purchase_price ?? 0),
          size: item.size,
          color: item.color,
          style: item.style
        }
      })
    )
    setReceiveError(null)
    setShowReceiveModal(true)
  }

  async function handleConfirmReceiveStock() {
    if (receiveItemsList.length === 0 || receivingSubmitting) return
    setReceiveError(null)
    const parsedLines = receiveItemsList.map((item) => ({
      item,
      qty: Number(item.received_quantity),
      price: item.purchase_price.trim() === '' ? 0 : Number(item.purchase_price),
      remaining: Math.max(Number(((item.requested_quantity || 0) - (item.already_received || 0)).toFixed(3)), 0)
    }))
    for (const { item, qty, price, remaining } of parsedLines) {
      if (!Number.isFinite(qty) || qty <= 0) {
        setReceiveError(`Enter a valid received quantity greater than zero for "${item.product_name}".`)
        return
      }
      if (!flags.allowDecimals && !Number.isInteger(qty)) {
        setReceiveError(`Received quantity for "${item.product_name}" must be a whole number.`)
        return
      }
      if (item.reorder_id != null && remaining > 0 && qty > remaining + 1e-9) {
        setReceiveError(`Received quantity for "${item.product_name}" cannot exceed the remaining ${remaining} ${item.unit}.`)
        return
      }
      if (!Number.isFinite(price) || price < 0) {
        setReceiveError(`Cost price for "${item.product_name}" must be zero or greater.`)
        return
      }
    }
    setReceivingSubmitting(true)
    try {
      const res = await api<{ message: string; received_count: number; total_units: number }>('/api/reorders/receive', {
        method: 'POST',
        body: JSON.stringify({
          items: parsedLines.map(({ item, qty, price }) => ({
            reorder_id: item.reorder_id,
            product_id: item.product_id,
            received_quantity: qty,
            batch_number: item.batch_number || null,
            serial_number: item.serial_number || null,
            expiry_date: item.expiry_date || null,
            purchase_price: price,
            barcode: item.barcode || null,
            size: item.size || null,
            color: item.color || null,
            note: `Received into local stock | Qty: ${qty} ${item.unit} (Batch: ${item.batch_number || 'N/A'}, S/N: ${item.serial_number || 'N/A'})`
          })),
          general_note: generalReceiveNote
        })
      })
      showNotice(res.message, 6000)
      setShowReceiveModal(false)
      setReceiveError(null)
      setSelectedItemIds([])
      await loadOverview()
    } catch (err) {
      setReceiveError(err instanceof Error ? err.message : 'Stock receiving failed')
    } finally {
      setReceivingSubmitting(false)
    }
  }

  async function handleWholesalerFileUpload(file: File) {
    if (wholesalerUploading) return
    const ext = getFileExtension(file.name)
    if (!ALLOWED_WHOLESALER_EXTENSIONS.has(ext)) {
      setWholesalerError(`Unsupported file type "${ext || 'unknown'}". Allowed: CSV, XLSX, XLS, PDF, PNG, JPG, JPEG, WEBP, TXT, JSON.`)
      return
    }
    if (file.size === 0) {
      setWholesalerError(`File "${file.name}" is empty.`)
      return
    }
    if (file.size > MAX_WHOLESALER_FILE_BYTES) {
      setWholesalerError(`File "${file.name}" exceeds the 15 MB maximum upload size.`)
      return
    }
    setWholesalerError(null)
    setWholesalerUploading(true)
    try {
      const formData = new FormData()
      formData.append('file', file)
      const res = await api<WholesalerDocState>('/api/reorders/upload-wholesaler', {
        method: 'POST',
        body: formData
      })
      setWholesalerData(res)
    } catch (err) {
      setWholesalerError(err instanceof Error ? err.message : 'Failed to parse wholesaler document')
    } finally {
      setWholesalerUploading(false)
    }
  }

  function handleSelectCandidate(rowIndex: number, candidate: WholesalerCandidate) {
    setWholesalerData((prev) => {
      if (!prev) return null
      const updatedItems = [...prev.items]
      updatedItems[rowIndex] = {
        ...updatedItems[rowIndex],
        matched_product_id: candidate.product_id,
        matched_product_name: candidate.product_name,
        barcode: candidate.barcode || updatedItems[rowIndex].barcode,
        size: candidate.size || updatedItems[rowIndex].size,
        color: candidate.color || updatedItems[rowIndex].color,
        status: 'matched',
        error_message: null
      }
      return {
        ...prev,
        items: updatedItems,
        summary: prev.summary
          ? {
              ...prev.summary,
              matched: updatedItems.filter((i) => i.status === 'matched').length,
              needs_review: updatedItems.filter((i) => i.status === 'needs_review').length,
              ready_to_add: updatedItems.filter((i) => i.status === 'matched' && Number.isFinite(i.quantity) && i.quantity > 0).length
            }
          : undefined
      }
    })
  }

  function handleClearCandidate(rowIndex: number) {
    setWholesalerData((prev) => {
      if (!prev) return null
      const updatedItems = [...prev.items]
      updatedItems[rowIndex] = {
        ...updatedItems[rowIndex],
        matched_product_id: null,
        matched_product_name: null,
        status: 'needs_review'
      }
      return {
        ...prev,
        items: updatedItems,
        summary: prev.summary
          ? {
              ...prev.summary,
              matched: updatedItems.filter((i) => i.status === 'matched').length,
              needs_review: updatedItems.filter((i) => i.status === 'needs_review').length,
              ready_to_add: updatedItems.filter((i) => i.status === 'matched' && Number.isFinite(i.quantity) && i.quantity > 0).length
            }
          : undefined
      }
    })
  }

  function handleUpdateWholesalerPrice(rowIndex: number, price: number | undefined) {
    setWholesalerData((prev) => {
      if (!prev) return null
      const updatedItems = [...prev.items]
      updatedItems[rowIndex] = {
        ...updatedItems[rowIndex],
        purchase_price: price
      }
      return { ...prev, items: updatedItems }
    })
  }

  async function handleConfirmWholesalerIntoStock() {
    if (!wholesalerData || wholesalerData.items.length === 0 || wholesalerConfirming) return
    const readyItems = wholesalerData.items.filter((i) => i.status === 'matched' && i.quantity > 0)
    if (readyItems.length === 0) {
      setWholesalerError('No matched items are ready to import. Please review ambiguous items first.')
      return
    }
    for (const item of readyItems) {
      if (item.purchase_price !== undefined && (!Number.isFinite(item.purchase_price) || item.purchase_price < 0)) {
        setWholesalerError(`Unit cost for "${item.matched_product_name || item.raw_product_name}" must be zero or greater.`)
        return
      }
    }
    setWholesalerError(null)
    setWholesalerConfirming(true)
    try {
      const res = await api<{ message: string; imported_count: number; total_units: number }>('/api/reorders/confirm-wholesaler', {
        method: 'POST',
        body: JSON.stringify({
          import_id: wholesalerData.import_id,
          supplier_name: wholesalerData.supplier_name || 'Wholesaler',
          invoice_number: wholesalerData.invoice_number,
          file_hash: wholesalerData.file_hash,
          items: readyItems.map((i) => ({
            id: i.id,
            product_id: i.matched_product_id,
            product_name: i.matched_product_name || i.raw_product_name,
            raw_product_name: i.raw_product_name,
            quantity: i.quantity,
            unit: i.unit || 'unit',
            barcode: i.barcode,
            serial_number: i.serial_number,
            batch_number: i.batch_number,
            expiry_date: i.expiry_date,
            purchase_price: i.purchase_price ?? 0,
            mrp: i.mrp,
            size: i.size,
            color: i.color,
            style: i.style,
            variant_name: i.variant_name
          }))
        })
      })
      showNotice(res.message, 6000)
      setShowWholesalerModal(false)
      setWholesalerData(null)
      setWholesalerError(null)
      await loadOverview()
    } catch (err) {
      setWholesalerError(err instanceof Error ? err.message : 'Failed to confirm wholesaler items into stock')
    } finally {
      setWholesalerConfirming(false)
    }
  }

  const supplierOptions = useMemo(() => {
    const map = new Map<string, string>()
    const collect = (rows?: { supplier_id?: string | null; supplier_name?: string | null }[]) => {
      for (const row of rows || []) {
        if (row.supplier_id && row.supplier_name && !map.has(row.supplier_id)) {
          map.set(row.supplier_id, row.supplier_name)
        }
      }
    }
    collect(data?.pending_reorders)
    collect(data?.low_stock)
    collect(data?.expired_stock)
    collect(data?.expiring_soon_stock)
    collect(data?.previously_ordered)
    collect(data?.suggested_reorders)
    return Array.from(map.entries()).map(([id, name]) => ({ id, name }))
  }, [data])

  const expiryByProductId = useMemo(() => {
    const map = new Map<number, string>()
    const collect = (rows?: ReorderItem[]) => {
      for (const row of rows || []) {
        if (!row.earliest_expiry) continue
        const existing = map.get(row.product_id)
        if (!existing || row.earliest_expiry < existing) {
          map.set(row.product_id, row.earliest_expiry)
        }
      }
    }
    collect(data?.expired_stock)
    collect(data?.expiring_soon_stock)
    return map
  }, [data])

  const pendingItems: PendingReorderRow[] = useMemo(() => data?.pending_reorders || [], [data])

  const visiblePendingItems = useMemo(() => {
    if (pendingFilter === 'manual') {
      return pendingItems.filter((item) => item.source === 'manual')
    }
    if (pendingFilter === 'partially_received') {
      return pendingItems.filter((item) => item.status === 'partially_received')
    }
    return pendingItems
  }, [pendingItems, pendingFilter])

  const targetPOItems = useMemo(() => {
    return selectedItemIds.length > 0
      ? pendingItems.filter((i) => selectedItemIds.includes(i.id))
      : visiblePendingItems
  }, [pendingItems, visiblePendingItems, selectedItemIds])

  const unassignedTargetItems = useMemo(() => targetPOItems.filter((i) => !i.supplier_id), [targetPOItems])
  const distinctTargetSuppliers = useMemo(() => new Set(targetPOItems.map((i) => i.supplier_id).filter(Boolean)), [targetPOItems])

  async function createPurchaseOrder() {
    if (!data || targetPOItems.length === 0 || creatingPO) return
    if (unassignedTargetItems.length > 0 && !selectedSupplierId) {
      showError('Select a supplier for unassigned reorder items before creating a purchase order.')
      return
    }
    const supId = selectedSupplierId || targetPOItems.find((i) => i.supplier_id)?.supplier_id
    if (!supId) {
      showError('Assign a supplier to the selected reorder items before creating a purchase order.')
      return
    }
    setCreatingPO(true)
    try {
      const res = await api<{ message: string; po_number: string }>('/api/reorders/create-po', {
        method: 'POST',
        body: JSON.stringify({ supplier_id: supId, reorder_item_ids: targetPOItems.map((i) => i.id) })
      })
      showNotice(
        `Draft Purchase Order created: ${res.po_number}`,
        8000,
        { label: 'View Purchase Orders', onClick: openPurchaseOrders }
      )
      setSelectedItemIds([])
      setSelectedSupplierId('')
      setPendingFilter('all')
      setActiveTab('completed')
      await loadOverview()
    } catch (err) {
      showError(err instanceof Error ? err.message : 'Failed to create purchase order')
    } finally {
      setCreatingPO(false)
    }
  }

  function applyPendingFilter(mode: PendingFilterMode) {
    setActiveTab('pending')
    setPendingFilter(mode)
    setSelectedItemIds([])
  }

  if (loading && !data) {
    return <LoadingState label="Loading reorder data…" />
  }

  const visiblePendingIds = visiblePendingItems.map((i) => i.id)
  const isAllSelected = visiblePendingIds.length > 0 && visiblePendingIds.every((id) => selectedItemIds.includes(id))
  const totalPendingCost = pendingItems.reduce((sum, item) => sum + (item.estimated_cost || 0), 0)
  const visiblePendingTotal = visiblePendingItems.reduce((sum, item) => sum + (item.estimated_cost || 0), 0)
  const summary = data?.summary || {
    total_reorders: pendingItems.length,
    low_stock_count: data?.low_stock.length || 0,
    expired_count: data?.expired_stock.length || 0,
    expiring_soon_count: data?.expiring_soon_stock?.length || 0,
    manual_reorders_count: pendingItems.filter((i) => i.source === 'manual').length,
    partially_received_count: pendingItems.filter((i) => i.status === 'partially_received').length
  }

  return (
    <div className="space-y-4">
      <header className="page-header mb-1">
        <div>
          <p className="eyebrow">REPLENISHMENT ENGINE</p>
          <div className="flex flex-wrap items-center gap-2.5">
            <h1>Reorder Replenishment</h1>
            <span className="badge active">{capability.name}</span>
          </div>
          <p>
            Low stock &amp; expiry detection, quantity controls, CSV export, physical stock receiving, and supplier file import.
          </p>
        </div>

        <div className="header-actions flex-wrap">
          <button type="button" onClick={() => void handleExportCSV()} className="secondary-button">
            <Download size={15} />
            <span>Export CSV</span>
          </button>
          <button
            type="button"
            onClick={() => { setWholesalerError(null); setShowWholesalerModal(true) }}
            className="secondary-button"
          >
            <UploadCloud size={15} />
            <span>Import Delivery File</span>
          </button>
          <button type="button" onClick={() => setShowAddModal(true)} className="secondary-button">
            <Plus size={15} />
            <span>Add Item</span>
          </button>
          <button
            type="button"
            onClick={() => applyPendingFilter('all')}
            className="primary-button"
          >
            <ShoppingCart size={15} />
            <span>Reorder List ({summary.total_reorders})</span>
          </button>
          <button
            type="button"
            aria-label="Auto-sync low and expired stock"
            onClick={() => void triggerAutoSync()}
            disabled={syncing}
            className="secondary-button"
            style={{ width: 39, padding: 0 }}
            title="Auto-scan expired and low stock according to store rules"
          >
            <RefreshCw size={15} className={syncing ? 'animate-spin' : ''} />
          </button>
        </div>
      </header>

      {successNotice && (
        <div role="status" className="insight-strip m-0 flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <CheckCircle2 size={17} className="text-[#147252] shrink-0" />
            <span>{successNotice}</span>
          </div>
          <div className="flex items-center gap-2">
            {noticeAction && (
              <button
                type="button"
                onClick={noticeAction.onClick}
                className="btn-sm btn-action"
              >
                <ExternalLink size={13} />
                <span>{noticeAction.label}</span>
              </button>
            )}
            <button
              type="button"
              aria-label="Dismiss notice"
              onClick={dismissNotice}
              className="text-action inline-flex items-center gap-1"
            >
              <X size={13} />
              <span>Dismiss</span>
            </button>
          </div>
        </div>
      )}

      {error && (
        <div
          role="alert"
          className="error-state flex items-center justify-between gap-3 text-left text-[13px]"
          style={{ padding: '12px 16px', border: '1px solid #f2c6c2' }}
        >
          <div className="flex items-center gap-2">
            <AlertTriangle size={17} className="shrink-0" />
            <span>{error}</span>
          </div>
          <button
            type="button"
            aria-label="Dismiss error message"
            onClick={() => setError(null)}
            className="text-[12px] font-semibold text-[#b84232] hover:underline shrink-0"
          >
            Dismiss
          </button>
        </div>
      )}

      <section
        aria-label="Reorder summary metrics"
        className={`grid grid-cols-1 sm:grid-cols-2 ${flags.supportsExpiry ? 'lg:grid-cols-3 xl:grid-cols-6' : 'xl:grid-cols-4'} gap-3.5`}
      >
        <button
          type="button"
          onClick={() => applyPendingFilter('all')}
          className="kpi-card text-left w-full transition"
          style={activeTab === 'pending' && pendingFilter === 'all' ? { borderColor: '#23a975', boxShadow: '0 0 0 2px rgba(35,169,117,0.16)' } : undefined}
        >
          <span className="kpi-icon"><ShoppingCart size={16} /></span>
          <p>Total Reorder Items</p>
          <h2>{summary.total_reorders}</h2>
          <small>Est: {formatINR(totalPendingCost)}</small>
        </button>

        <button
          type="button"
          onClick={() => setActiveTab('low_stock')}
          className="kpi-card text-left w-full transition"
          style={activeTab === 'low_stock' ? { borderColor: '#b84737', boxShadow: '0 0 0 2px rgba(184,71,55,0.14)' } : undefined}
        >
          <span className="kpi-icon" style={{ background: '#fff0ee', color: '#b84737' }}><AlertTriangle size={16} /></span>
          <p>Low Stock</p>
          <h2>{summary.low_stock_count}</h2>
          <small>Below 20% of reorder threshold</small>
        </button>

        {flags.supportsExpiry && (
          <button
            type="button"
            onClick={() => setActiveTab('expired_stock')}
            className="kpi-card text-left w-full transition"
            style={activeTab === 'expired_stock' ? { borderColor: '#b84737', boxShadow: '0 0 0 2px rgba(184,71,55,0.14)' } : undefined}
          >
            <span className="kpi-icon" style={{ background: '#fff0ee', color: '#b84737' }}><Clock size={16} /></span>
            <p>Expired Stock</p>
            <h2>{summary.expired_count}</h2>
            <small>Replacement candidate</small>
          </button>
        )}

        {flags.supportsExpiry && (
          <button
            type="button"
            onClick={() => setActiveTab('expiring_soon')}
            className="kpi-card text-left w-full transition"
            style={activeTab === 'expiring_soon' ? { borderColor: '#8a560b', boxShadow: '0 0 0 2px rgba(138,86,11,0.14)' } : undefined}
          >
            <span className="kpi-icon" style={{ background: '#fff7e4', color: '#8a560b' }}><Calendar size={16} /></span>
            <p>Expiring Soon</p>
            <h2>{summary.expiring_soon_count}</h2>
            <small>Within {capability.expiry_warning_days} days</small>
          </button>
        )}

        <button
          type="button"
          onClick={() => applyPendingFilter('manual')}
          className="kpi-card text-left w-full transition"
          style={activeTab === 'pending' && pendingFilter === 'manual' ? { borderColor: '#23a975', boxShadow: '0 0 0 2px rgba(35,169,117,0.16)' } : undefined}
        >
          <span className="kpi-icon" style={{ background: '#e4f3f1', color: '#0f766e' }}><Plus size={16} /></span>
          <p>Manual Reorders</p>
          <h2>{summary.manual_reorders_count}</h2>
          <small>Filter manager additions</small>
        </button>

        <button
          type="button"
          onClick={() => applyPendingFilter('partially_received')}
          className="kpi-card text-left w-full transition"
          style={activeTab === 'pending' && pendingFilter === 'partially_received' ? { borderColor: '#a45c21', boxShadow: '0 0 0 2px rgba(164,92,33,0.15)' } : undefined}
        >
          <span className="kpi-icon" style={{ background: '#fff3e9', color: '#a45c21' }}><Truck size={16} /></span>
          <p>Partially Received</p>
          <h2>{summary.partially_received_count}</h2>
          <small>Filter partial shipments</small>
        </button>
      </section>

      <div className="panel" style={{ padding: 0, overflow: 'hidden' }}>
        <div className="studio-tabs" role="tablist" onKeyDown={handleTabNavigation} aria-label="Reorder sections">
          <button
            type="button"
            role="tab"
            id="tab-pending"
            aria-controls="panel-pending"
            aria-selected={activeTab === 'pending'}
            onClick={() => setActiveTab('pending')}
            className={`studio-tab ${activeTab === 'pending' ? 'active' : ''}`}
          >
            <ShoppingCart size={15} />
            <span>Reorder Stock Table ({summary.total_reorders})</span>
          </button>
          <button
            type="button"
            role="tab"
            id="tab-low-stock"
            aria-controls="panel-low-stock"
            aria-selected={activeTab === 'low_stock'}
            onClick={() => setActiveTab('low_stock')}
            className={`studio-tab ${activeTab === 'low_stock' ? 'active' : ''}`}
          >
            <AlertTriangle size={15} />
            <span>Low Stock ({summary.low_stock_count})</span>
          </button>
          {flags.supportsExpiry && (
            <button
              type="button"
              role="tab"
              id="tab-expired-stock"
              aria-controls="panel-expired-stock"
              aria-selected={activeTab === 'expired_stock'}
              onClick={() => setActiveTab('expired_stock')}
              className={`studio-tab ${activeTab === 'expired_stock' ? 'active' : ''}`}
            >
              <Clock size={15} />
              <span>Expired Stock ({summary.expired_count})</span>
            </button>
          )}
          {flags.supportsExpiry && (
            <button
              type="button"
              role="tab"
              id="tab-expiring-soon"
              aria-controls="panel-expiring-soon"
              aria-selected={activeTab === 'expiring_soon'}
              onClick={() => setActiveTab('expiring_soon')}
              className={`studio-tab ${activeTab === 'expiring_soon' ? 'active' : ''}`}
            >
              <Calendar size={15} />
              <span>Expiring Soon ({summary.expiring_soon_count})</span>
            </button>
          )}
          <button
            type="button"
            role="tab"
            id="tab-suggested"
            aria-controls="panel-suggested"
            aria-selected={activeTab === 'suggested'}
            onClick={() => setActiveTab('suggested')}
            className={`studio-tab ${activeTab === 'suggested' ? 'active' : ''}`}
          >
            <TrendingUp size={15} />
            <span>Suggested</span>
          </button>
          <button
            type="button"
            role="tab"
            id="tab-previously-ordered"
            aria-controls="panel-previously-ordered"
            aria-selected={activeTab === 'previously_ordered'}
            onClick={() => setActiveTab('previously_ordered')}
            className={`studio-tab ${activeTab === 'previously_ordered' ? 'active' : ''}`}
          >
            <History size={15} />
            <span>Past Orders</span>
          </button>
          <button
            type="button"
            role="tab"
            id="tab-completed"
            aria-controls="panel-completed"
            aria-selected={activeTab === 'completed'}
            onClick={() => setActiveTab('completed')}
            className={`studio-tab ${activeTab === 'completed' ? 'active' : ''}`}
          >
            <FileCheck2 size={15} />
            <span>Purchase Orders ({data?.completed_reorders.length || 0})</span>
          </button>
          <button
            type="button"
            role="tab"
            id="tab-history"
            aria-controls="panel-history"
            aria-selected={activeTab === 'history'}
            onClick={() => setActiveTab('history')}
            className={`studio-tab ${activeTab === 'history' ? 'active' : ''}`}
          >
            <Layers size={15} />
            <span>Reorder &amp; Receipt History</span>
          </button>
        </div>
      </div>

      {activeTab === 'pending' && (
        <PendingReordersTable
          items={visiblePendingItems}
          totalItemsCount={pendingItems.length}
          pendingFilter={pendingFilter}
          onClearFilter={() => { setPendingFilter('all'); setSelectedItemIds([]) }}
          pendingTotal={visiblePendingTotal}
          expiryByProductId={expiryByProductId}
          selectedItemIds={selectedItemIds}
          isAllSelected={isAllSelected}
          flags={flags}
          editingItemId={editingItemId}
          editQty={editQty}
          savingItemId={savingItemId}
          deletingItemId={deletingItemId}
          setEditingItemId={setEditingItemId}
          setEditQty={setEditQty}
          onUpdateQty={(id) => void updatePendingItemQty(id)}
          onRemoveItem={(id, name) => void removePendingItem(id, name)}
          onToggleSelectAll={() => setSelectedItemIds(isAllSelected ? [] : visiblePendingIds)}
          onToggleSelectItem={(id) => setSelectedItemIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]))}
          onClearSelection={() => setSelectedItemIds([])}
          onExportCSV={() => void handleExportCSV()}
          onReceiveSelected={() => {
            const selected = pendingItems.filter((item) => selectedItemIds.includes(item.id))
            if (!selected.length) {
              showError('Please select at least one item from the table to receive into stock.')
              return
            }
            openReceiveModalForItems(selected)
          }}
          onReceiveSingle={(item) => openReceiveModalForItems([item])}
          onOpenAddModal={() => setShowAddModal(true)}
          onCreatePO={() => void createPurchaseOrder()}
          creatingPO={creatingPO}
          targetPOItemsCount={targetPOItems.length}
          unassignedTargetCount={unassignedTargetItems.length}
          distinctTargetSuppliersCount={distinctTargetSuppliers.size}
          supplierOptions={supplierOptions}
          selectedSupplierId={selectedSupplierId}
          onSelectSupplierId={setSelectedSupplierId}
        />
      )}

      {activeTab === 'low_stock' && (
        <LowStockTab items={data?.low_stock || []} flags={flags} busyItem={busyItem} onAddToReorder={(item, qty, reason) => void addToReorder(item, qty, reason)} />
      )}
      {flags.supportsExpiry && activeTab === 'expired_stock' && (
        <ExpiredStockTab items={data?.expired_stock || []} busyItem={busyItem} onAddToReorder={(item, qty, reason) => void addToReorder(item, qty, reason)} />
      )}
      {flags.supportsExpiry && activeTab === 'expiring_soon' && (
        <ExpiringSoonTab items={data?.expiring_soon_stock || []} warningDays={capability.expiry_warning_days} busyItem={busyItem} onAddToReorder={(item, qty, reason) => void addToReorder(item, qty, reason)} />
      )}
      {activeTab === 'suggested' && (
        <SuggestedReordersTab items={data?.suggested_reorders || []} busyItem={busyItem} onAddToReorder={(item, qty, reason) => void addToReorder(item, qty, reason)} />
      )}
      {activeTab === 'previously_ordered' && (
        <PreviouslyOrderedTab
          items={data?.previously_ordered || []}
          allowDecimals={flags.allowDecimals}
          busyItem={busyItem}
          onAddToReorder={(item, qty, reason) => void addToReorder(item, qty, reason)}
        />
      )}
      {activeTab === 'completed' && (
        <CompletedReordersTab
          items={data?.completed_reorders || []}
          onOpenPurchaseOrders={openPurchaseOrders}
        />
      )}
      {activeTab === 'history' && (
        <HistoryTab overviewReceipts={data?.receiving_history} refreshKey={historyRefreshKey} />
      )}

      {showAddModal && (
        <Suspense fallback={<LoadingState label="Loading modal…" />}>
          <ManualAddModal
            open={showAddModal}
            flags={flags}
            onClose={() => setShowAddModal(false)}
            onError={(msg) => showError(msg)}
            onAdded={async (msg) => {
              showNotice(msg, 5000)
              await loadOverview()
              setActiveTab('pending')
            }}
          />
        </Suspense>
      )}

      {showReceiveModal && (
        <Suspense fallback={<LoadingState label="Loading modal…" />}>
          <ReceiveModal
            open={showReceiveModal}
            items={receiveItemsList}
            setItems={setReceiveItemsList}
            generalNote={generalReceiveNote}
            setGeneralNote={setGeneralReceiveNote}
            error={receiveError}
            submitting={receivingSubmitting}
            flags={flags}
            onClose={() => {
              setShowReceiveModal(false)
              setReceiveError(null)
            }}
            onConfirm={() => void handleConfirmReceiveStock()}
          />
        </Suspense>
      )}

      {showWholesalerModal && (
        <Suspense fallback={<LoadingState label="Loading modal…" />}>
          <WholesalerModal
            open={showWholesalerModal}
            data={wholesalerData}
            uploading={wholesalerUploading}
            confirming={wholesalerConfirming}
            error={wholesalerError}
            supportsExpiry={flags.supportsExpiry}
            onClose={() => {
              setShowWholesalerModal(false)
              setWholesalerData(null)
              setWholesalerError(null)
            }}
            onUploadFile={(file) => void handleWholesalerFileUpload(file)}
            onResetFile={() => {
              setWholesalerData(null)
              setWholesalerError(null)
            }}
            onSelectCandidate={handleSelectCandidate}
            onClearCandidate={handleClearCandidate}
            onUpdatePrice={handleUpdateWholesalerPrice}
            onConfirm={() => void handleConfirmWholesalerIntoStock()}
          />
        </Suspense>
      )}
    </div>
  )
}
