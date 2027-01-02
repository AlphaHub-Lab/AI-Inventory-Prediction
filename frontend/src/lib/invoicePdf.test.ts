import { describe, expect, it } from 'vitest'
import {
  generateInvoiceCsvBlob,
  generateInvoiceJsonBlob,
  generateInvoicePdfBlob,
  generateInvoiceTextBlob,
  type InvoicePdfData,
} from './invoicePdf'

const sampleInvoice: InvoicePdfData = {
  invoice_id: 'INV-20270102-001',
  customer: { name: 'Riya Patel', phone: '9876543210', customer_id: 'CUST-1', address: 'MG Road' },
  business: { name: 'Stockwise Demo Store', address: '12 Market Lane', phone: '020-123456', email: 'store@example.com' },
  items: [
    { product_id: 1, name: 'Amul Milk 1L (Fresh)', sku: 'SKU-001', quantity: 2, unit_price: 60, total: 120 },
    { product_id: 2, name: 'Brown Bread', sku: 'SKU-002', quantity: 1, unit_price: 45.5, total: 45.5 },
  ],
  subtotal: 165.5,
  discount: 5.5,
  tax: 8,
  total: 168,
  payment_method: 'upi',
  payment_status: 'PAID',
  created_at: '2027-01-02T06:30:00Z',
}

function readBlobText(blob: Blob): Promise<string> {
  if (typeof blob.text === 'function') return blob.text()
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result ?? ''))
    reader.onerror = () => reject(reader.error ?? new Error('Failed to read blob'))
    reader.readAsText(blob)
  })
}

describe('invoicePdf exporters', () => {
  it('generates a spec-valid PDF 1.4 blob with invoice content and xref table', async () => {
    const blob = generateInvoicePdfBlob(sampleInvoice, 'business')
    expect(blob.type).toBe('application/pdf')
    const text = await readBlobText(blob)
    expect(text.startsWith('%PDF-1.4')).toBe(true)
    expect(text).toContain('INV-20270102-001')
    expect(text).toContain('Stockwise Demo Store')
    expect(text).toContain('SKU-001')
    expect(text).toContain('xref')
    expect(text.trimEnd().endsWith('%%EOF')).toBe(true)
  })

  it('generates CSV, TXT, and JSON exports cleanly', async () => {
    const csvBlob = generateInvoiceCsvBlob(sampleInvoice)
    expect(csvBlob.type).toContain('text/csv')
    expect(await readBlobText(csvBlob)).toContain('INV-20270102-001')

    const txtBlob = generateInvoiceTextBlob(sampleInvoice)
    expect(txtBlob.type).toContain('text/plain')
    expect(await readBlobText(txtBlob)).toContain('Thank you for your purchase!')

    const jsonBlob = generateInvoiceJsonBlob(sampleInvoice)
    expect(jsonBlob.type).toContain('application/json')
    expect(JSON.parse(await readBlobText(jsonBlob)).total).toBe(168)
  })
})
