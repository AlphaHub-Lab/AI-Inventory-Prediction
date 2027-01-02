import React, { useRef, useState } from 'react'
import { FileText, Upload } from 'lucide-react'

interface ReceiptUploadPanelProps {
  uploading: boolean
  uploadStage?: 'idle' | 'uploading' | 'processing'
  onCancelUpload?: () => void
  onUploadFile: (file: File) => void | Promise<void>
}

export default function ReceiptUploadPanel({
  uploading,
  uploadStage = 'idle',
  onCancelUpload,
  onUploadFile
}: ReceiptUploadPanelProps) {
  const fileInputRef = useRef<HTMLInputElement>(null)
  const [dragOver, setDragOver] = useState(false)

  function handleFileDrop(e: React.DragEvent<HTMLDivElement>) {
    e.preventDefault()
    setDragOver(false)
    if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
      void onUploadFile(e.dataTransfer.files[0])
    }
  }

  return (
    <div style={{ display: 'grid', gap: 16 }} role="tabpanel" aria-label="Upload receipt">
      <div
        onDragOver={(e) => {
          e.preventDefault()
          setDragOver(true)
        }}
        onDragLeave={() => setDragOver(false)}
        onDrop={handleFileDrop}
        className="panel"
        style={{
          border: `2px dashed ${dragOver ? '#0f766e' : '#cfdcd5'}`,
          background: dragOver ? '#eaf7f0' : '#ffffff',
          padding: '44px 24px',
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          textAlign: 'center',
          gap: 12,
          transition: 'border-color 0.15s ease, background 0.15s ease'
        }}
      >
        <div
          className="kpi-icon"
          style={{ width: 64, height: 64, borderRadius: '50%', background: '#eaf7f0', color: '#0f766e' }}
        >
          <Upload size={28} />
        </div>

        <div>
          <h2 style={{ margin: '0 0 6px', fontSize: 18, color: '#17382e' }}>
            Upload Purchase Receipt or Supplier Invoice
          </h2>
          <p className="subtle-text" style={{ margin: '0 auto', maxWidth: 460 }}>
            Upload a receipt image or scanned PDF for local OCR, or a CSV, Excel, JSON, or TXT invoice.
          </p>
        </div>

        <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'center', gap: 10, paddingTop: 4 }}>
          <button
            type="button"
            className="primary-button"
            onClick={() => fileInputRef.current?.click()}
            disabled={uploading}
          >
            <FileText size={16} />
            <span>
              {uploading
                ? uploadStage === 'processing'
                  ? 'Running OCR & matching catalog items…'
                  : 'Uploading document…'
                : 'Select Invoice File'}
            </span>
          </button>
          {uploading && onCancelUpload && (
            <button type="button" className="secondary-button" onClick={onCancelUpload}>
              Cancel
            </button>
          )}
        </div>

        <input
          ref={fileInputRef}
          type="file"
          accept="image/jpeg,image/png,image/webp,application/pdf,text/csv,text/plain,application/json,application/vnd.ms-excel,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,.jpg,.jpeg,.png,.webp,.pdf,.csv,.xlsx,.xls,.txt,.json"
          className="sr-only"
          onChange={(e) => {
            const file = e.target.files?.[0]
            e.target.value = ''
            if (file) {
              void onUploadFile(file)
            }
          }}
        />

        <div className="subtle-text" style={{ fontSize: 12 }}>
          Max file size: 15 MB · Supported: JPG, PNG, WEBP, PDF, CSV, XLSX, XLS, TXT, JSON
        </div>
      </div>

      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))',
          gap: 14
        }}
      >
        <div className="panel">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
            <span className="badge active">Step 1</span>
            <strong style={{ fontSize: 14, color: '#17382e' }}>Text &amp; Field Parsing</strong>
          </div>
          <p style={{ margin: 0, fontSize: 12 }}>
            Images and scanned PDF pages use local Tesseract OCR. Review extracted supplier and line items
            before confirming; OCR may misread text. Scanned PDFs are limited to 10 pages.
          </p>
        </div>

        <div className="panel">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
            <span className="badge medium">Step 2</span>
            <strong style={{ fontSize: 14, color: '#17382e' }}>Dual-Catalog Fuzzy Matching</strong>
          </div>
          <p style={{ margin: 0, fontSize: 12 }}>
            Items are matched against both your local inventory and global master databases, calculating
            confidence scores and offering candidate dropdowns when unsure.
          </p>
        </div>

        <div className="panel">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
            <span className="badge active">Step 3</span>
            <strong style={{ fontSize: 14, color: '#17382e' }}>Confirm, Track &amp; Pay</strong>
          </div>
          <p style={{ margin: 0, fontSize: 12 }}>
            Verify quantities, cost prices, and payment status before confirming. Once confirmed, stock
            and batches update atomically and payment can be tracked or completed anytime.
          </p>
        </div>
      </div>
    </div>
  )
}
