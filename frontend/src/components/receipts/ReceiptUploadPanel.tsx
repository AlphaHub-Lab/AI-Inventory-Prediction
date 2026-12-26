import React, { useRef } from 'react'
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

  function handleFileDrop(e: React.DragEvent<HTMLDivElement>) {
    e.preventDefault()
    if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
      void onUploadFile(e.dataTransfer.files[0])
    }
  }

  return (
    <div className="space-y-6" role="tabpanel" aria-label="Upload receipt">
      <div
        onDragOver={(e) => e.preventDefault()}
        onDrop={handleFileDrop}
        className="flex flex-col items-center justify-center space-y-4 rounded-2xl border-2 border-dashed border-[#cfdcd5] bg-white p-10 text-center transition hover:border-[#0f766e]/60 hover:bg-[#f8fbf9]"
      >
        <div className="rounded-full border border-[#cce8d8] bg-[#eaf7f0] p-4 text-[#0f766e]">
          <Upload size={36} />
        </div>

        <div className="space-y-1">
          <h3 className="text-lg font-semibold text-[#17382e]">
            Upload Purchase Receipt or Supplier Invoice
          </h3>
          <p className="mx-auto max-w-md text-sm text-[#52645c]">
            Upload a receipt image or scanned PDF for local OCR, or a CSV, Excel, JSON, or TXT invoice.
          </p>
        </div>

        <div className="flex flex-wrap items-center justify-center gap-3 pt-2">
          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            disabled={uploading}
            className="flex items-center gap-2 rounded-xl bg-[#0b392f] px-5 py-2.5 text-sm font-medium text-white shadow-sm transition hover:bg-[#145143] disabled:opacity-50"
          >
            <FileText size={17} />
            <span>
              {uploading
                ? uploadStage === 'processing'
                  ? 'Running OCR & matching catalog items…'
                  : 'Uploading document…'
                : 'Select Invoice File'}
            </span>
          </button>
          {uploading && onCancelUpload && (
            <button
              type="button"
              onClick={onCancelUpload}
              className="rounded-xl border border-[#d9e3de] bg-white px-4 py-2.5 text-sm font-medium text-[#30443d] transition hover:bg-[#f4f8f6]"
            >
              Cancel
            </button>
          )}
        </div>

        <input
          ref={fileInputRef}
          type="file"
          accept=".jpg,.jpeg,.png,.webp,.pdf,.csv,.xlsx,.xls,.txt,.json"
          className="hidden"
          onChange={(e) => {
            const file = e.target.files?.[0]
            e.target.value = ''
            if (file) {
              void onUploadFile(file)
            }
          }}
        />

        <div className="flex flex-wrap items-center justify-center gap-3 pt-2 text-xs text-[#6a7d75]">
          <span>Max file size: 15MB</span>
          <span aria-hidden="true">•</span>
          <span>Supported: JPG, PNG, WEBP, PDF, CSV, XLSX, XLS, TXT, JSON</span>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
        <div className="rounded-xl border border-[#e5ece8] bg-white p-4 shadow-sm">
          <div className="flex items-center gap-2 text-sm font-semibold text-[#17382e]">
            <span className="rounded bg-[#eaf7f0] px-2 py-0.5 text-xs font-bold text-[#0f766e]">1</span>
            Text &amp; Field Parsing
          </div>
          <p className="mt-2 text-xs leading-relaxed text-[#52645c]">
            Images and scanned PDF pages use local Tesseract OCR. Review extracted supplier and line items before confirming; OCR may misread text. Scanned PDFs are limited to 10 pages.
          </p>
        </div>

        <div className="rounded-xl border border-[#e5ece8] bg-white p-4 shadow-sm">
          <div className="flex items-center gap-2 text-sm font-semibold text-[#17382e]">
            <span className="rounded bg-[#fff6e5] px-2 py-0.5 text-xs font-bold text-[#8a560b]">2</span>
            Dual-Catalog Fuzzy Matching
          </div>
          <p className="mt-2 text-xs leading-relaxed text-[#52645c]">
            Items are matched against both your local inventory and global master databases, calculating confidence scores (HIGH, MED, LOW).
          </p>
        </div>

        <div className="rounded-xl border border-[#e5ece8] bg-white p-4 shadow-sm">
          <div className="flex items-center gap-2 text-sm font-semibold text-[#17382e]">
            <span className="rounded bg-[#e7f7ef] px-2 py-0.5 text-xs font-bold text-[#147252]">3</span>
            Human Verification &amp; Atomic Commit
          </div>
          <p className="mt-2 text-xs leading-relaxed text-[#52645c]">
            You review and edit extracted numbers before committing. On confirmation, an atomic database transaction updates inventory stock and batches.
          </p>
        </div>
      </div>
    </div>
  )
}
