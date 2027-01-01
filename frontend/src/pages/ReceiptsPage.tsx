import { handleTabNavigation } from '../lib/tabNavigation'
import { useEffect, useRef, useState } from 'react'
import { AlertTriangle, CheckCircle2, Clock, FileText, Upload, X } from 'lucide-react'
import { api, apiResponse } from '../lib/api'
import type { ReceiptItem, User } from '../types'
import type { PageKey } from '../components/Layout'
import LoadingState from '../components/LoadingState'
import ReceiptHistoryTable from '../components/receipts/ReceiptHistoryTable'
import ReceiptReviewPanel from '../components/receipts/ReceiptReviewPanel'
import ReceiptUploadPanel from '../components/receipts/ReceiptUploadPanel'
import {
  type EditableReceiptItem,
  type ReceiptImportDetail,
  type ReceiptImportRow,
  type ReceiptPaymentStatus,
  type ReceiptViewMode,
  validateSelectedFile
} from '../components/receipts/types'

export default function ReceiptsPage({
  currentUser,
  onNavigate
}: {
  currentUser: User
  onNavigate?: (page: PageKey) => void
}) {
  const [imports, setImports] = useState<ReceiptImportRow[]>([])
  const [activeImport, setActiveImport] = useState<ReceiptImportDetail | null>(null)
  const [loading, setLoading] = useState(true)
  const [uploading, setUploading] = useState(false)
  const [uploadStage, setUploadStage] = useState<'idle' | 'uploading' | 'processing'>('idle')
  const [confirming, setConfirming] = useState(false)
  const [markingPaid, setMarkingPaid] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [successMsg, setSuccessMsg] = useState<string | null>(null)
  const [activeView, setActiveView] = useState<ReceiptViewMode>('upload')

  // Review screen editable states
  const [supplierName, setSupplierName] = useState('')
  const [supplierGstin, setSupplierGstin] = useState('')
  const [invoiceNumber, setInvoiceNumber] = useState('')
  const [invoiceDate, setInvoiceDate] = useState('')
  const [paymentStatus, setPaymentStatus] = useState<ReceiptPaymentStatus>('PAID')
  const [items, setItems] = useState<EditableReceiptItem[]>([])

  const activeImportRef = useRef<ReceiptImportDetail | null>(null)
  const uploadAbortRef = useRef<AbortController | null>(null)
  const uploadStageTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const nextLocalKeyRef = useRef(1)

  useEffect(() => () => {
    uploadAbortRef.current?.abort()
    if (uploadStageTimerRef.current) clearTimeout(uploadStageTimerRef.current)
  }, [])

  function withLocalKeys(rawItems: ReceiptItem[]): EditableReceiptItem[] {
    return rawItems.map((item) => ({
      ...item,
      _localKey: item.id != null ? `row-${item.id}` : `new-${nextLocalKeyRef.current++}`
    }))
  }

  function clearActiveImport() {
    activeImportRef.current = null
    setActiveImport(null)
    setSupplierName('')
    setSupplierGstin('')
    setInvoiceNumber('')
    setInvoiceDate('')
    setPaymentStatus('PAID')
    setItems([])
  }

  async function fetchReceipts(autoLoadPending = true) {
    setLoading(true)
    setError(null)
    try {
      const res = await api<ReceiptImportRow[]>('/api/receipts')
      setImports(res)
      if (autoLoadPending && !activeImportRef.current) {
        const pending = res.find((r) => r.processing_status === 'review_required')
        if (pending) {
          await loadReceiptDetail(pending.id)
        }
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to fetch receipts')
    } finally {
      setLoading(false)
    }
  }

  async function loadReceiptDetail(
    id: number,
    fallbackFields?: Partial<Pick<ReceiptImportDetail, 'purchase_id' | 'payment_status' | 'batch_summary' | 'earliest_expiry' | 'items_count'>>
  ) {
    setLoading(true)
    setError(null)
    try {
      const res = await api<ReceiptImportDetail>(`/api/receipts/${id}`)
      const merged: ReceiptImportDetail = {
        ...res,
        purchase_id: res.purchase_id ?? fallbackFields?.purchase_id ?? null,
        payment_status: res.payment_status ?? fallbackFields?.payment_status ?? null,
        batch_summary: res.batch_summary ?? fallbackFields?.batch_summary ?? null,
        earliest_expiry: res.earliest_expiry ?? fallbackFields?.earliest_expiry ?? null,
        items_count: res.items_count ?? fallbackFields?.items_count
      }
      activeImportRef.current = merged
      setActiveImport(merged)
      setSupplierName(merged.supplier_name || '')
      setSupplierGstin(merged.supplier_gstin || '')
      setInvoiceNumber(merged.invoice_number || '')
      setInvoiceDate(merged.invoice_date || '')
      setPaymentStatus(
        merged.payment_status && merged.payment_status.toUpperCase() === 'PENDING' ? 'PENDING' : 'PAID'
      )
      setItems(withLocalKeys(merged.items || []))
      setActiveView('review')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load receipt details')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void fetchReceipts(true)
  }, [])

  async function handleFileUpload(file: File) {
    if (uploading) return
    const validationError = validateSelectedFile(file)
    if (validationError) {
      setError(validationError)
      setSuccessMsg(null)
      return
    }

    uploadAbortRef.current?.abort()
    if (uploadStageTimerRef.current) clearTimeout(uploadStageTimerRef.current)
    const controller = new AbortController()
    uploadAbortRef.current = controller

    setUploading(true)
    setUploadStage('uploading')
    setError(null)
    setSuccessMsg(null)

    uploadStageTimerRef.current = setTimeout(() => {
      if (!controller.signal.aborted) {
        setUploadStage('processing')
      }
    }, 600)

    const formData = new FormData()
    formData.append('file', file)

    try {
      const response = await apiResponse('/api/receipts/upload', {
        method: 'POST',
        body: formData,
        signal: controller.signal
      })

      const result = (await response.json()) as { import_id: number }
      if (controller.signal.aborted) return
      setSuccessMsg(
        `Receipt "${file.name}" uploaded and extracted successfully! Please review items below.`
      )

      await loadReceiptDetail(result.import_id)
      await fetchReceipts(false)
    } catch (err) {
      if (controller.signal.aborted) {
        setError('Receipt upload cancelled.')
        return
      }
      setError(err instanceof Error ? err.message : 'Error uploading receipt file')
    } finally {
      if (uploadStageTimerRef.current) {
        clearTimeout(uploadStageTimerRef.current)
        uploadStageTimerRef.current = null
      }
      if (uploadAbortRef.current === controller) {
        uploadAbortRef.current = null
      }
      setUploading(false)
      setUploadStage('idle')
    }
  }

  function handleCancelUpload() {
    uploadAbortRef.current?.abort()
  }

  const isEditable = activeImport?.processing_status === 'review_required'

  function updateItem<K extends keyof ReceiptItem>(
    localKey: string,
    field: K,
    value: ReceiptItem[K]
  ) {
    if (!isEditable) return
    setItems((prev) =>
      prev.map((item) => (item._localKey === localKey ? { ...item, [field]: value } : item))
    )
  }

  function removeItem(localKey: string) {
    if (!isEditable) return
    setItems((prev) => prev.filter((item) => item._localKey !== localKey))
  }

  function addNewItem() {
    if (!isEditable) return
    setItems((prev) => [
      ...prev,
      {
        _localKey: `new-${nextLocalKeyRef.current++}`,
        raw_product_name: '',
        quantity: 1,
        unit: 'unit',
        purchase_price: 0,
        selling_price: null,
        mrp: null,
        gst_percentage: null,
        batch_number: null,
        expiry_date: null,
        confidence_score: 0,
        confidence_level: 'UNKNOWN',
        review_status: 'pending',
        match_source: 'new_unmatched'
      }
    ])
  }

  async function handleConfirmImport() {
    if (!activeImport || activeImport.processing_status !== 'review_required' || confirming) return
    if (supplierName.trim().length < 2) {
      setError('Enter the verified supplier name before confirming.')
      return
    }
    if (!invoiceNumber.trim()) {
      setError('Enter the verified invoice number before confirming.')
      return
    }
    if (!invoiceDate) {
      setError('Enter the invoice date before confirming.')
      return
    }
    if (items.length === 0) {
      setError('Add at least one line item before confirming.')
      return
    }
    if (items.some((item) => item.raw_product_name.trim().length < 2)) {
      setError('Enter a product name for every line before confirming.')
      return
    }
    if (items.some((item) => !Number.isFinite(item.quantity) || item.quantity <= 0)) {
      setError('Enter a valid quantity greater than zero for every line before confirming.')
      return
    }
    if (items.some((item) => !Number.isFinite(item.purchase_price) || item.purchase_price <= 0)) {
      setError('Enter a verified unit cost greater than zero for every line before confirming.')
      return
    }
    if (items.some((item) => item.mrp != null && (!Number.isFinite(item.mrp) || item.mrp < 0))) {
      setError('MRP must be zero or greater for every line.')
      return
    }
    if (
      items.some(
        (item) =>
          item.gst_percentage != null &&
          (!Number.isFinite(item.gst_percentage) ||
            item.gst_percentage < 0 ||
            item.gst_percentage > 100)
      )
    ) {
      setError('GST percentage must be between 0 and 100 for every line.')
      return
    }
    if (
      items.some(
        (item) =>
          item.match_source !== 'local' &&
          (item.selling_price == null ||
            !Number.isFinite(item.selling_price) ||
            item.selling_price <= 0)
      )
    ) {
      setError('Enter a verified selling price for every item that will be added to the local catalog.')
      return
    }

    setConfirming(true)
    setError(null)
    const confirmedId = activeImport.id

    try {
      const payload = {
        supplier_name: supplierName.trim(),
        supplier_gstin: supplierGstin.trim() || null,
        invoice_number: invoiceNumber.trim(),
        invoice_date: invoiceDate,
        payment_status: paymentStatus,
        items: items.map(({ _localKey: _ignored, candidates: _cands, error_message: _err, ...rest }) => rest)
      }

      const res = await api<{
        message: string
        items_imported: number
        purchase_id?: string | number | null
        payment_status?: string | null
        batch_summary?: string | null
        earliest_expiry?: string | null
      }>(`/api/receipts/${confirmedId}/confirm`, {
        method: 'POST',
        body: JSON.stringify(payload)
      })

      setSuccessMsg(
        `Success! ${res.message} Stock added to inventory. Review tracking details below or proceed to Checkout (POS).`
      )
      await loadReceiptDetail(confirmedId, {
        purchase_id: res.purchase_id ?? null,
        payment_status: res.payment_status ?? paymentStatus,
        batch_summary: res.batch_summary ?? null,
        earliest_expiry: res.earliest_expiry ?? null,
        items_count: res.items_imported
      })
      await fetchReceipts(false)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to confirm receipt import')
    } finally {
      setConfirming(false)
    }
  }

  async function handleMarkPaid() {
    if (!activeImport || markingPaid) return
    setMarkingPaid(true)
    setError(null)
    try {
      await api(`/api/receipts/${activeImport.id}/mark-paid`, { method: 'POST' })
      setSuccessMsg('Payment marked as done (PAID).')
      await loadReceiptDetail(activeImport.id, { payment_status: 'PAID' })
      await fetchReceipts(false)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to mark payment as done.')
    } finally {
      setMarkingPaid(false)
    }
  }

  function handleGoToCheckout() {
    if (onNavigate) {
      onNavigate('checkout')
    } else {
      window.location.hash = 'checkout'
    }
  }

  function handleUploadAnother() {
    clearActiveImport()
    setError(null)
    setSuccessMsg(null)
    setActiveView('upload')
  }

  if (loading && !imports.length && !activeImport) {
    return <LoadingState label="Loading receipt workspace…" />
  }

  return (
    <div style={{ display: 'grid', gap: 16 }}>
      <header className="page-header" style={{ marginBottom: 0 }}>
        <div>
          <p className="eyebrow">RECEIPT &amp; INVOICE INTAKE</p>
          <h1>Receipt &amp; Invoice Intake Studio</h1>
          <p>
            Invoice text extraction, catalog matching, payment tracking, and atomic inventory updates ·
            Signed in as {currentUser.full_name}.
          </p>
        </div>

        <div
          className="header-actions"
          role="tablist"
          onKeyDown={handleTabNavigation}
          aria-label="Receipt intake views"
          style={{ flexWrap: 'wrap' }}
        >
          <button
            type="button"
            role="tab"
            aria-selected={activeView === 'upload'}
            onClick={() => setActiveView('upload')}
            className={activeView === 'upload' ? 'primary-button' : 'secondary-button'}
          >
            <Upload size={16} />
            <span>Upload Receipt</span>
          </button>

          {activeImport && (
            <button
              type="button"
              role="tab"
              aria-selected={activeView === 'review'}
              onClick={() => setActiveView('review')}
              className={activeView === 'review' ? 'primary-button' : 'secondary-button'}
            >
              <FileText size={16} />
              <span>{isEditable ? 'Review Screen' : 'Receipt Tracking'}</span>
            </button>
          )}

          <button
            type="button"
            role="tab"
            aria-selected={activeView === 'history'}
            onClick={() => setActiveView('history')}
            className={activeView === 'history' ? 'primary-button' : 'secondary-button'}
          >
            <Clock size={16} />
            <span>Receipt History</span>
          </button>
        </div>
      </header>

      {successMsg && (
        <div
          role="status"
          className="insight-strip"
          style={{ margin: 0, justifyContent: 'space-between', alignItems: 'center' }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <CheckCircle2 size={17} style={{ color: '#147252', flexShrink: 0 }} />
            <span>{successMsg}</span>
          </div>
          <button
            type="button"
            className="icon-button"
            aria-label="Dismiss success message"
            onClick={() => setSuccessMsg(null)}
          >
            <X size={14} />
          </button>
        </div>
      )}

      {error && (
        <div
          role="alert"
          className="error-state"
          style={{
            padding: '12px 16px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            textAlign: 'left',
            border: '1px solid #f2c6c2',
            fontSize: 13
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <AlertTriangle size={17} style={{ flexShrink: 0 }} />
            <span>{error}</span>
          </div>
          <button
            type="button"
            className="icon-button"
            aria-label="Dismiss error message"
            onClick={() => setError(null)}
          >
            <X size={14} />
          </button>
        </div>
      )}

      {activeView === 'upload' && (
        <ReceiptUploadPanel
          uploading={uploading}
          uploadStage={uploadStage}
          onCancelUpload={handleCancelUpload}
          onUploadFile={handleFileUpload}
        />
      )}

      {activeView === 'review' && activeImport && (
        <ReceiptReviewPanel
          activeImport={activeImport}
          isEditable={isEditable}
          confirming={confirming}
          markingPaid={markingPaid}
          paymentStatus={paymentStatus}
          supplierName={supplierName}
          supplierGstin={supplierGstin}
          invoiceNumber={invoiceNumber}
          invoiceDate={invoiceDate}
          items={items}
          onPaymentStatusChange={setPaymentStatus}
          onSupplierNameChange={setSupplierName}
          onSupplierGstinChange={setSupplierGstin}
          onInvoiceNumberChange={setInvoiceNumber}
          onInvoiceDateChange={setInvoiceDate}
          onUpdateItem={updateItem}
          onRemoveItem={removeItem}
          onAddItem={addNewItem}
          onConfirmImport={handleConfirmImport}
          onMarkPaid={handleMarkPaid}
          onGoToCheckout={handleGoToCheckout}
          onUploadAnother={handleUploadAnother}
          onBackToHistory={() => setActiveView('history')}
        />
      )}

      {activeView === 'history' && (
        <ReceiptHistoryTable
          imports={imports}
          loading={loading}
          onRefresh={() => fetchReceipts(false)}
          onOpenReceipt={(id) => loadReceiptDetail(id)}
        />
      )}
    </div>
  )
}
