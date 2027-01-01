import type { ReceiptImport, ReceiptItem, WholesalerCandidate } from '../../types'

export type ReceiptPaymentStatus = 'PAID' | 'PENDING'

export type ReceiptImportRow = ReceiptImport & {
  supplier_gstin?: string | null
  purchase_id?: string | number | null
  payment_status?: string | null
  batch_summary?: string | null
  earliest_expiry?: string | null
  items_count?: number
  duplicate_warning?: boolean
}

export type ReceiptImportDetail = ReceiptImportRow

export type EditableReceiptItem = ReceiptItem & {
  _localKey: string
  candidates?: WholesalerCandidate[]
  error_message?: string | null
}

export type ReceiptViewMode = 'upload' | 'review' | 'history'

export const MAX_FILE_BYTES = 15 * 1024 * 1024

export const ALLOWED_EXTENSIONS = new Set([
  '.jpg',
  '.jpeg',
  '.png',
  '.webp',
  '.pdf',
  '.csv',
  '.xlsx',
  '.xls',
  '.txt',
  '.json'
])

function getFileExtension(name: string): string {
  const idx = name.lastIndexOf('.')
  return idx >= 0 ? name.slice(idx).toLowerCase() : ''
}

export function validateSelectedFile(file: File): string | null {
  const ext = getFileExtension(file.name)
  if (!ALLOWED_EXTENSIONS.has(ext)) {
    return `Unsupported file type "${ext || 'unknown'}". Allowed formats: JPG, JPEG, PNG, WEBP, PDF, CSV, XLSX, XLS, TXT, JSON.`
  }
  if (file.size === 0) {
    return `File "${file.name}" is empty.`
  }
  if (file.size > MAX_FILE_BYTES) {
    return `File "${file.name}" exceeds the 15 MB maximum upload size.`
  }
  return null
}
