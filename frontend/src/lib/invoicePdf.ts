import { parseApiDate } from './format'

export type InvoicePdfItem = {
  product_id: number
  name: string
  sku: string
  quantity: number
  unit_price: number
  total: number
  selected_weight_g?: number | null
  weight_unit?: 'kg' | 'g' | null
}

export type InvoicePdfData = {
  invoice_id: string
  customer: {
    name: string
    phone: string | null
    customer_id: string | null
    prescribed_by?: string | null
    address?: string | null
  }
  business: {
    name: string
    address: string | null
    phone: string | null
    email: string | null
  }
  items: InvoicePdfItem[]
  subtotal: number
  discount: number
  tax: number
  total: number
  payment_method: string
  payment_status: string
  created_at: string
}

const formatWeight = (grams: number, unit: 'kg' | 'g') =>
  unit === 'kg' ? String(Number((grams / 1000).toFixed(3))) : String(grams)

// Standard PDF Helvetica uses WinAnsiEncoding; use "Rs." so every PDF viewer renders cleanly.
const pdfMoney = (value: number) =>
  `Rs. ${Number(Number.isFinite(value) ? value : 0).toLocaleString('en-IN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`

function sanitizePdfText(raw: string): string {
  return String(raw || '')
    .replace(/\u20B9/g, 'Rs. ')
    .replace(/[\u2013\u2014]/g, '-')
    .replace(/\u2212/g, '-')
    .replace(/\u00B7/g, ' | ')
    .replace(/\u00D7/g, 'x')
    .replace(/[^\x20-\x7E]/g, ' ')
    .replace(/\\/g, '\\\\')
    .replace(/\(/g, '\\(')
    .replace(/\)/g, '\\)')
}

function wrapText(text: string, maxChars: number): string[] {
  const clean = String(text || '').replace(/\s+/g, ' ').trim()
  if (!clean) return ['']
  const words = clean.split(' ')
  const lines: string[] = []
  let current = ''
  for (const word of words) {
    if (!current) {
      current = word
    } else if (current.length + 1 + word.length <= maxChars) {
      current = `${current} ${word}`
    } else {
      lines.push(current)
      current = word
    }
    while (current.length > maxChars) {
      lines.push(current.slice(0, maxChars))
      current = current.slice(maxChars)
    }
  }
  if (current) lines.push(current)
  return lines
}

function drawText(
  commands: string[],
  x: number,
  y: number,
  text: string,
  opts: { size?: number; bold?: boolean; color?: [number, number, number]; align?: 'left' | 'right' | 'center' } = {}
) {
  const size = opts.size ?? 10
  const font = opts.bold ? 'F2' : 'F1'
  const [r, g, b] = opts.color ?? [0.09, 0.21, 0.18]
  const safe = sanitizePdfText(text)
  // Average Helvetica glyph width ≈ 0.52 × fontSize (slightly wider for bold)
  const approxWidth = safe.replace(/\\([()\\])/g, '$1').length * size * (opts.bold ? 0.55 : 0.5)
  let drawX = x
  if (opts.align === 'right') drawX = x - approxWidth
  else if (opts.align === 'center') drawX = x - approxWidth / 2
  commands.push(
    `${r.toFixed(3)} ${g.toFixed(3)} ${b.toFixed(3)} rg`,
    `BT /${font} ${size} Tf ${drawX.toFixed(2)} ${y.toFixed(2)} Td (${safe}) Tj ET`
  )
}

function drawRect(
  commands: string[],
  x: number,
  y: number,
  w: number,
  h: number,
  fill: [number, number, number]
) {
  const [r, g, b] = fill
  commands.push(`${r.toFixed(3)} ${g.toFixed(3)} ${b.toFixed(3)} rg`, `${x.toFixed(2)} ${y.toFixed(2)} ${w.toFixed(2)} ${h.toFixed(2)} re f`)
}

function drawLine(
  commands: string[],
  x1: number,
  y1: number,
  x2: number,
  y2: number,
  color: [number, number, number] = [0.85, 0.89, 0.87],
  width = 0.75
) {
  const [r, g, b] = color
  commands.push(
    `${r.toFixed(3)} ${g.toFixed(3)} ${b.toFixed(3)} RG ${width.toFixed(2)} w`,
    `${x1.toFixed(2)} ${y1.toFixed(2)} m ${x2.toFixed(2)} ${y2.toFixed(2)} l S`
  )
}

function buildPdfDocument(pageStreams: string[]): Blob {
  const encoder = new TextEncoder()
  const parts: string[] = ['%PDF-1.4\n']
  const offsets: number[] = [0]
  let cursor = encoder.encode(parts[0]).length

  const pushObj = (id: number, body: string) => {
    offsets[id] = cursor
    const chunk = `${id} 0 obj\n${body}\nendobj\n`
    parts.push(chunk)
    cursor += encoder.encode(chunk).length
  }

  // 1: Catalog, 2: Pages, 3: Helvetica, 4: Helvetica-Bold
  const pageIds: number[] = []
  const contentIds: number[] = []
  let nextId = 5
  for (let i = 0; i < pageStreams.length; i++) {
    pageIds.push(nextId++)
    contentIds.push(nextId++)
  }

  pushObj(1, '<< /Type /Catalog /Pages 2 0 R >>')
  pushObj(2, `<< /Type /Pages /Kids [${pageIds.map(id => `${id} 0 R`).join(' ')}] /Count ${pageIds.length} >>`)
  pushObj(3, '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>')
  pushObj(4, '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>')

  for (let i = 0; i < pageStreams.length; i++) {
    const stream = pageStreams[i]
    const streamBytes = encoder.encode(stream).length
    pushObj(
      pageIds[i],
      `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595.28 841.89] ` +
        `/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents ${contentIds[i]} 0 R >>`
    )
    pushObj(contentIds[i], `<< /Length ${streamBytes} >>\nstream\n${stream}\nendstream`)
  }

  const xrefOffset = cursor
  const totalObjects = nextId
  let xref = `xref\n0 ${totalObjects}\n0000000000 65535 f \n`
  for (let i = 1; i < totalObjects; i++) {
    xref += `${String(offsets[i]).padStart(10, '0')} 00000 n \n`
  }
  const trailer =
    `trailer\n<< /Size ${totalObjects} /Root 1 0 R >>\nstartxref\n${xrefOffset}\n%%EOF\n`
  parts.push(xref, trailer)
  return new Blob(parts, { type: 'application/pdf' })
}

export function generateInvoicePdfBlob(
  invoice: InvoicePdfData,
  variant: 'consumer' | 'business' = 'consumer'
): Blob {
  const PAGE_W = 595.28
  const PAGE_H = 841.89
  const M = 42
  const CONTENT_W = PAGE_W - M * 2
  const pages: string[][] = []
  let cmds: string[] = []
  let y = PAGE_H - M

  const newPage = (continuation: boolean) => {
    if (cmds.length) pages.push(cmds)
    cmds = []
    y = PAGE_H - M
    drawRect(cmds, 0, PAGE_H - 12, PAGE_W, 12, [0.043, 0.224, 0.184])
    if (continuation) {
      drawText(cmds, M, y - 10, `${invoice.business.name} - Invoice ${invoice.invoice_id} (cont.)`, {
        size: 10,
        bold: true,
        color: [0.32, 0.39, 0.36],
      })
      y -= 28
      drawTableHeader()
    }
  }

  const drawTableHeader = () => {
    drawRect(cmds, M, y - 22, CONTENT_W, 22, [0.918, 0.969, 0.941])
    drawText(cmds, M + 8, y - 15, 'ITEM', { size: 8.5, bold: true, color: [0.07, 0.32, 0.25] })
    if (variant === 'business') {
      drawText(cmds, M + 215, y - 15, 'SKU', { size: 8.5, bold: true, color: [0.07, 0.32, 0.25] })
    }
    drawText(cmds, M + 320, y - 15, 'QTY', { size: 8.5, bold: true, color: [0.07, 0.32, 0.25], align: 'right' })
    drawText(cmds, M + 412, y - 15, 'PRICE', { size: 8.5, bold: true, color: [0.07, 0.32, 0.25], align: 'right' })
    drawText(cmds, PAGE_W - M - 8, y - 15, 'TOTAL', { size: 8.5, bold: true, color: [0.07, 0.32, 0.25], align: 'right' })
    y -= 24
  }

  // First page header
  drawRect(cmds, 0, PAGE_H - 12, PAGE_W, 12, [0.043, 0.224, 0.184])
  drawText(cmds, M, y - 18, invoice.business.name || 'Stockwise Store', { size: 19, bold: true, color: [0.043, 0.224, 0.184] })
  drawText(cmds, PAGE_W - M, y - 14, variant === 'business' ? 'BUSINESS COPY' : 'TAX INVOICE / RECEIPT', {
    size: 9,
    bold: true,
    color: [0.059, 0.463, 0.431],
    align: 'right',
  })
  y -= 34

  const bizContact = [invoice.business.address, invoice.business.phone, invoice.business.email]
    .filter(Boolean)
    .join(' | ')
  if (bizContact) {
    for (const line of wrapText(bizContact, 92)) {
      drawText(cmds, M, y, line, { size: 9, color: [0.32, 0.39, 0.36] })
      y -= 13
    }
  }
  y -= 6
  drawLine(cmds, M, y, PAGE_W - M, y, [0.059, 0.463, 0.431], 1.2)
  y -= 20

  // Meta cards
  const formattedDate = parseApiDate(invoice.created_at).toLocaleString('en-IN', {
    year: 'numeric',
    month: 'short',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
  drawText(cmds, M, y, 'INVOICE DETAILS', { size: 8, bold: true, color: [0.059, 0.463, 0.431] })
  drawText(cmds, PAGE_W / 2 + 12, y, 'CUSTOMER', { size: 8, bold: true, color: [0.059, 0.463, 0.431] })
  y -= 15
  drawText(cmds, M, y, `Invoice No: ${invoice.invoice_id}`, { size: 10, bold: true })
  drawText(cmds, PAGE_W / 2 + 12, y, invoice.customer.name || 'Walk-in Customer', { size: 10, bold: true })
  y -= 14
  drawText(cmds, M, y, `Date: ${formattedDate}`, { size: 9, color: [0.32, 0.39, 0.36] })
  if (invoice.customer.phone) {
    drawText(cmds, PAGE_W / 2 + 12, y, `Phone: ${invoice.customer.phone}`, { size: 9, color: [0.32, 0.39, 0.36] })
  }
  y -= 13
  drawText(cmds, M, y, `Payment: ${invoice.payment_method.toUpperCase()} (${invoice.payment_status})`, {
    size: 9,
    color: [0.32, 0.39, 0.36],
  })
  const extraCustomer = [
    invoice.customer.customer_id ? `ID: ${invoice.customer.customer_id}` : '',
    invoice.customer.prescribed_by ? `Doctor: ${invoice.customer.prescribed_by}` : '',
    invoice.customer.address || '',
  ]
    .filter(Boolean)
    .join(' | ')
  if (extraCustomer) {
    for (const line of wrapText(extraCustomer, 46)) {
      drawText(cmds, PAGE_W / 2 + 12, y, line, { size: 9, color: [0.32, 0.39, 0.36] })
      y -= 12
    }
  } else {
    y -= 6
  }
  y -= 14

  drawTableHeader()

  for (const item of invoice.items) {
    const label = item.selected_weight_g
      ? `${item.name} (${formatWeight(item.selected_weight_g, item.weight_unit || 'g')} ${item.weight_unit || 'g'})`
      : item.name
    const maxNameChars = variant === 'business' ? 34 : 46
    const wrapped = wrapText(label, maxNameChars)
    const rowH = Math.max(22, wrapped.length * 12 + 8)
    if (y - rowH < 130) {
      newPage(true)
    }

    wrapped.forEach((ln, idx) => {
      drawText(cmds, M + 8, y - 13 - idx * 12, ln, { size: 9.5, bold: idx === 0 })
    })
    if (variant === 'business') {
      drawText(cmds, M + 215, y - 13, item.sku || '-', { size: 8.5, color: [0.32, 0.39, 0.36] })
    }
    drawText(cmds, M + 320, y - 13, String(item.quantity), { size: 9.5, align: 'right' })
    drawText(
      cmds,
      M + 412,
      y - 13,
      `${pdfMoney(item.unit_price)}${item.selected_weight_g ? '/kg' : ''}`,
      { size: 9, align: 'right', color: [0.32, 0.39, 0.36] }
    )
    drawText(cmds, PAGE_W - M - 8, y - 13, pdfMoney(item.total), { size: 9.5, bold: true, align: 'right' })
    y -= rowH
    drawLine(cmds, M, y, PAGE_W - M, y)
  }

  if (y < 145) {
    newPage(true)
  }
  y -= 16

  // Totals box
  const boxX = PAGE_W - M - 220
  const drawTotalRow = (label: string, val: string, bold = false) => {
    drawText(cmds, boxX + 8, y, label, { size: bold ? 11.5 : 9.5, bold, color: bold ? [0.043, 0.224, 0.184] : [0.32, 0.39, 0.36] })
    drawText(cmds, PAGE_W - M - 8, y, val, { size: bold ? 11.5 : 9.5, bold, color: bold ? [0.043, 0.224, 0.184] : [0.09, 0.21, 0.18], align: 'right' })
    y -= bold ? 18 : 15
  }

  drawTotalRow('Subtotal', pdfMoney(invoice.subtotal))
  drawTotalRow('Discount', `- ${pdfMoney(invoice.discount)}`)
  drawTotalRow('Tax', pdfMoney(invoice.tax))
  drawLine(cmds, boxX, y + 6, PAGE_W - M, y + 6, [0.043, 0.224, 0.184], 1.1)
  y -= 6
  drawTotalRow('Grand Total', pdfMoney(invoice.total), true)

  y -= 28
  drawLine(cmds, M, y, PAGE_W - M, y)
  y -= 16
  drawText(cmds, PAGE_W / 2, y, 'Thank you for your purchase!', { size: 10, bold: true, color: [0.059, 0.463, 0.431], align: 'center' })
  y -= 13
  drawText(cmds, PAGE_W / 2, y, 'Generated by Stockwise AI', { size: 8, color: [0.45, 0.52, 0.49], align: 'center' })

  pages.push(cmds)
  return buildPdfDocument(pages.map(p => p.join('\n')))
}

function csvCell(value: unknown): string {
  const s = String(value ?? '')
  const safe = /^[=+\-@\t\r]/.test(s) ? `'${s}` : s
  return /[",\n\r]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe
}

export function generateInvoiceCsvBlob(invoice: InvoicePdfData): Blob {
  const header = ['Invoice ID', 'Date', 'Customer', 'Product Name', 'SKU', 'Quantity', 'Unit Price (INR)', 'Line Total (INR)', 'Payment Method', 'Payment Status']
  const rows = invoice.items.map(item => [
    invoice.invoice_id,
    parseApiDate(invoice.created_at).toISOString(),
    invoice.customer.name,
    item.selected_weight_g
      ? `${item.name} (${formatWeight(item.selected_weight_g, item.weight_unit || 'g')} ${item.weight_unit || 'g'})`
      : item.name,
    item.sku,
    item.quantity,
    item.unit_price.toFixed(2),
    item.total.toFixed(2),
    invoice.payment_method.toUpperCase(),
    invoice.payment_status,
  ])
  rows.push([invoice.invoice_id, '', '', 'TOTAL', '', '', '', invoice.total.toFixed(2), `Discount: ${invoice.discount.toFixed(2)}`, `Tax: ${invoice.tax.toFixed(2)}`])
  const csv = '\uFEFF' + [header, ...rows].map(r => r.map(csvCell).join(',')).join('\n')
  return new Blob([csv], { type: 'text/csv;charset=utf-8' })
}

export function generateInvoiceTextBlob(invoice: InvoicePdfData): Blob {
  const lines = [
    invoice.business.name,
    [invoice.business.address, invoice.business.phone, invoice.business.email].filter(Boolean).join(' | '),
    '----------------------------------------',
    `Invoice: ${invoice.invoice_id}`,
    `Date: ${parseApiDate(invoice.created_at).toLocaleString('en-IN')}`,
    `Customer: ${invoice.customer.name}${invoice.customer.phone ? ` (${invoice.customer.phone})` : ''}`,
    '----------------------------------------',
    ...invoice.items.map(
      item =>
        `${item.name} [${item.sku}] x${item.quantity} @ ${pdfMoney(item.unit_price)} = ${pdfMoney(item.total)}`
    ),
    '----------------------------------------',
    `Subtotal: ${pdfMoney(invoice.subtotal)}`,
    `Discount: -${pdfMoney(invoice.discount)}`,
    `Tax: ${pdfMoney(invoice.tax)}`,
    `TOTAL: ${pdfMoney(invoice.total)}`,
    `Payment: ${invoice.payment_method.toUpperCase()} (${invoice.payment_status})`,
    '',
    'Thank you for your purchase!',
  ]
  return new Blob([lines.join('\n')], { type: 'text/plain;charset=utf-8' })
}

export function generateInvoiceJsonBlob(invoice: InvoicePdfData): Blob {
  return new Blob([JSON.stringify(invoice, null, 2)], { type: 'application/json;charset=utf-8' })
}

export function triggerBlobDownload(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.style.display = 'none'
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  window.setTimeout(() => URL.revokeObjectURL(url), 1500)
}
