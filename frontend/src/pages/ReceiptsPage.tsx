import { handleTabNavigation } from '../lib/tabNavigation'
import { useEffect, useRef, useState } from 'react'
import { AlertTriangle, CheckCircle2, Clock, FileCheck2, FileText, Upload, X } from 'lucide-react'
import { api, apiResponse } from '../lib/api'
import type { ReceiptImport, ReceiptItem, User } from '../types'
import LoadingState from '../components/LoadingState'
import ReceiptHistoryTable from '../components/receipts/ReceiptHistoryTable'
import ReceiptReviewPanel from '../components/receipts/ReceiptReviewPanel'
import ReceiptUploadPanel from '../components/receipts/ReceiptUploadPanel'
import {
  type EditableReceiptItem,
  type ReceiptImportDetail,
  type ReceiptViewMode,
  validateSelectedFile
} from '../components/receipts/types'

export default function ReceiptsPage({ currentUser }: { currentUser: User }) {
  const [imports, setImports] = useState<ReceiptImport[]>([])
  const [activeImport, setActiveImport] = useState<ReceiptImportDetail | null>(null)
  const [loading, setLoading] = useState(true)
  const [uploading, setUploading] = useState(false)
  const [uploadStage, setUploadStage] = useState<'idle' | 'uploading' | 'processing'>('idle')
  const [confirming, setConfirming] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [successMsg, setSuccessMsg] = useState<string | null>(null)
  const [activeView, setActiveView] = useState<ReceiptViewMode>('upload')

  // Review screen editable states
  const [supplierName, setSupplierName] = useState('')
  const [supplierGstin, setSupplierGstin] = useState('')
  const [invoiceNumber, setInvoiceNumber] = useState('')
  const [invoiceDate, setInvoiceDate] = useState('')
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
    setItems([])
  }

  async function fetchReceipts(autoLoadPending = true) {
    setLoading(true)
    setError(null)
    try {
      const res = await api<ReceiptImport[]>('/api/receipts')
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

  async function loadReceiptDetail(id: number) {
    setLoading(true)
    setError(null)
    try {
      const res = await api<ReceiptImportDetail>(`/api/receipts/${id}`)
      activeImportRef.current = res
      setActiveImport(res)
      setSupplierName(res.supplier_name || '')
      setSupplierGstin(res.supplier_gstin || '')
      setInvoiceNumber(res.invoice_number || '')
      setInvoiceDate(res.invoice_date || '')
      setItems(withLocalKeys(res.items || []))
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

    try {
      const payload = {
        supplier_name: supplierName.trim(),
        supplier_gstin: supplierGstin.trim() || null,
        invoice_number: invoiceNumber.trim(),
        invoice_date: invoiceDate,
        items: items.map(({ _localKey: _ignored, ...rest }) => rest)
      }

      const res = await api<{ message: string; items_imported: number }>(
        `/api/receipts/${activeImport.id}/confirm`,
        {
          method: 'POST',
          body: JSON.stringify(payload)
        }
      )

      setSuccessMsg(`Success! ${res.message} Local inventory updated atomically.`)
      clearActiveImport()
      setActiveView('history')
      await fetchReceipts(false)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to confirm receipt import')
    } finally {
      setConfirming(false)
    }
  }

  if (loading && !imports.length && !activeImport) {
    return <LoadingState label="Loading receipt workspace…" />
  }

  return (
    <div className="receipts-page theme-workspace space-y-6">
      <div className="flex flex-col justify-between gap-4 border-b border-[#e5ece8] pb-5 md:flex-row md:items-center">
        <div>
          <div className="flex items-center gap-2">
            <span className="rounded-lg border border-[#cce8d8] bg-[#eaf7f0] p-2 text-[#147252]">
              <FileCheck2 size={22} />
            </span>
            <h1 className="text-2xl font-bold tracking-tight text-[#17382e]">
              Receipt &amp; Invoice Intake Studio
            </h1>
          </div>
          <p className="mt-1 text-sm text-[#52645c]">
            Invoice text extraction, catalog matching, human review, and atomic inventory update · Signed in as {currentUser.full_name}.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2" role="tablist" onKeyDown={handleTabNavigation} aria-label="Receipt intake views">
          <button
            type="button"
            role="tab"
            aria-selected={activeView === 'upload'}
            onClick={() => setActiveView('upload')}
            className={`flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-sm font-medium transition ${
              activeView === 'upload'
                ? 'bg-[#0b392f] text-white shadow-sm'
                : 'border border-[#d9e3de] bg-white text-[#30443d] hover:bg-[#f4f8f6]'
            }`}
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
              className={`flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-sm font-medium transition ${
                activeView === 'review'
                  ? 'bg-[#8a560b] text-white shadow-sm'
                  : 'border border-[#d9e3de] bg-white text-[#30443d] hover:bg-[#f4f8f6]'
              }`}
            >
              <FileText size={16} />
              <span>{isEditable ? 'Review Screen' : 'Receipt Details'}</span>
            </button>
          )}

          <button
            type="button"
            role="tab"
            aria-selected={activeView === 'history'}
            onClick={() => setActiveView('history')}
            className={`flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-sm font-medium transition ${
              activeView === 'history'
                ? 'bg-[#0b392f] text-white shadow-sm'
                : 'border border-[#d9e3de] bg-white text-[#30443d] hover:bg-[#f4f8f6]'
            }`}
          >
            <Clock size={16} />
            <span>Receipt History</span>
          </button>
        </div>
      </div>

      {successMsg && (
        <div
          role="status"
          className="flex items-center justify-between gap-2 rounded-xl border border-[#cce8d8] bg-[#eaf7f0] p-4 text-sm text-[#147252]"
        >
          <div className="flex items-center gap-2">
            <CheckCircle2 size={18} className="shrink-0" />
            <span>{successMsg}</span>
          </div>
          <button
            type="button"
            aria-label="Dismiss success message"
            onClick={() => setSuccessMsg(null)}
            className="flex items-center gap-1 text-xs font-medium text-[#147252] hover:underline"
          >
            <X size={14} />
            <span>Dismiss</span>
          </button>
        </div>
      )}

      {error && (
        <div
          role="alert"
          className="flex items-center justify-between gap-2 rounded-xl border border-[#fedbd6] bg-[#fff0ee] p-4 text-sm text-[#b84737]"
        >
          <div className="flex items-center gap-2">
            <AlertTriangle size={18} className="shrink-0" />
            <span>{error}</span>
          </div>
          <button
            type="button"
            aria-label="Dismiss error message"
            onClick={() => setError(null)}
            className="flex items-center gap-1 text-xs font-medium text-[#b84737] hover:underline"
          >
            <X size={14} />
            <span>Dismiss</span>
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
          supplierName={supplierName}
          supplierGstin={supplierGstin}
          invoiceNumber={invoiceNumber}
          invoiceDate={invoiceDate}
          items={items}
          onSupplierNameChange={setSupplierName}
          onSupplierGstinChange={setSupplierGstin}
          onInvoiceNumberChange={setInvoiceNumber}
          onInvoiceDateChange={setInvoiceDate}
          onUpdateItem={updateItem}
          onRemoveItem={removeItem}
          onAddItem={addNewItem}
          onConfirmImport={handleConfirmImport}
          onBackToHistory={() => setActiveView('history')}
        />
      )}

      {activeView === 'history' && (
        <ReceiptHistoryTable
          imports={imports}
          loading={loading}
          onRefresh={() => fetchReceipts(false)}
          onOpenReceipt={loadReceiptDetail}
        />
      )}
    </div>
  )
}
