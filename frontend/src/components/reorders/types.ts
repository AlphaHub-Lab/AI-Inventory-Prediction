import type {
  PendingReorderItem,
  StoreCapability,
  WholesalerDocResponse
} from '../../types'

export type ReorderTabId =
  | 'pending'
  | 'low_stock'
  | 'expired_stock'
  | 'expiring_soon'
  | 'previously_ordered'
  | 'suggested'
  | 'completed'
  | 'history'

export interface CatalogSearchItem {
  product_id: number
  sku: string
  barcode?: string | null
  product_name: string
  category?: string | null
  current_stock: number
  reorder_level: number
  target_stock?: number
  purchase_price: number
  supplier_id?: string | null
  supplier_name: string
  unit?: string
  pack_size?: string | null
  size?: string | null
  color?: string | null
  style?: string | null
  variant_name?: string | null
}

export interface ReceiveModalItem {
  reorder_id?: number
  product_id: number
  product_name: string
  sku: string
  barcode?: string | null
  current_stock: number
  requested_quantity: number
  already_received: number
  received_quantity: string
  unit: string
  batch_number: string
  serial_number: string
  expiry_date: string
  purchase_price: string
  size?: string | null
  color?: string | null
  style?: string | null
}

export type PendingFilterMode = 'all' | 'manual' | 'partially_received'

export type PendingReorderRow = PendingReorderItem & {
  expiry_date?: string | null
  earliest_expiry?: string | null
}

export type HistoryReorderItem = PendingReorderItem & {
  requested_quantity?: number
  created_at?: string | null
  updated_at?: string | null
  reorder_date?: string | null
}

export type WholesalerDocState = WholesalerDocResponse & {
  import_id?: number
}

export interface DuplicatePromptData {
  product_id: number
  product_name: string
  existing_reorder_id: number
  current_requested_quantity: number
  already_received_quantity: number
  status: string
  new_quantity: number
  reason: string
}

export interface StoreCapabilityFlags {
  capability: StoreCapability
  isClothing: boolean
  supportsExpiry: boolean
  supportsBatch: boolean
  supportsSerial: boolean
  supportsPackSize: boolean
  allowDecimals: boolean
}

export const HISTORY_PAGE_SIZE = 50
export const MAX_WHOLESALER_FILE_BYTES = 15 * 1024 * 1024
export const ALLOWED_WHOLESALER_EXTENSIONS = new Set([
  '.csv',
  '.xlsx',
  '.xls',
  '.pdf',
  '.png',
  '.jpg',
  '.jpeg',
  '.webp',
  '.txt',
  '.json'
])

export function getFileExtension(name: string): string {
  const idx = name.lastIndexOf('.')
  return idx >= 0 ? name.slice(idx).toLowerCase() : ''
}
