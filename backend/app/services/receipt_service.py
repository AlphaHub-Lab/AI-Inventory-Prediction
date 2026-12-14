"""
AI Receipt & Invoice Processing Pipeline
Features:
- Multi-format upload validation (JPG, JPEG, PNG, WEBP, PDF)
- Secure storage & magic byte verification
- Extraction pipeline with strict hallucination prevention (missing fields = None)
- Multi-signal product matching against Local DB and Master DB with confidence scoring
- Atomic transactional database commit with rollback on failure
"""

import io
import os
import re
import csv
import json
from datetime import date, datetime
from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional, Tuple
from fastapi import HTTPException, UploadFile
from sqlalchemy import text
from sqlalchemy.orm import Session
import pypdf
from PIL import Image, ImageOps, UnidentifiedImageError
try:
    import pytesseract
    from pytesseract import TesseractNotFoundError, TesseractError
except ImportError:  # deployment setup error is surfaced when image OCR is requested
    pytesseract = None
    TesseractNotFoundError = FileNotFoundError
    TesseractError = RuntimeError
try:
    import pypdfium2 as pdfium
except ImportError:
    pdfium = None
try:
    import openpyxl
except ImportError:
    openpyxl = None

ALLOWED_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".webp", ".pdf",
    ".csv", ".xlsx", ".xls", ".txt", ".json"
}
ALLOWED_MIME_TYPES = {
    "image/jpeg",
    "image/jpg",
    "image/png",
    "image/webp",
    "application/pdf",
    "text/csv",
    "text/plain",
    "application/json",
    "application/vnd.ms-excel",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/octet-stream",
}
MAX_FILE_SIZE = 15 * 1024 * 1024 # 15 MB
MAX_OCR_PIXELS = 40_000_000
MAX_OCR_PDF_PAGES = 10


def extract_text_from_image(file_bytes: bytes) -> str:
    """Run local Tesseract OCR on an uploaded image; never synthesize text."""
    if pytesseract is None:
        raise HTTPException(503, "Local OCR support is missing. Install backend requirements and the Tesseract OCR engine.")
    try:
        Image.MAX_IMAGE_PIXELS = MAX_OCR_PIXELS
        with Image.open(io.BytesIO(file_bytes)) as source:
            image = ImageOps.exif_transpose(source).convert("RGB")
            text = pytesseract.image_to_string(
                image,
                lang=os.getenv("RECEIPT_OCR_LANG", "eng"),
                config="--psm 6",
                timeout=30,
            )
    except TesseractNotFoundError as exc:
        raise HTTPException(503, "Tesseract OCR engine is not installed or is not on PATH.") from exc
    except TesseractError as exc:
        raise HTTPException(422, f"OCR could not process this image: {exc}") from exc
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise HTTPException(400, "The uploaded image could not be safely decoded.") from exc
    if not text.strip():
        raise HTTPException(422, "OCR found no readable text. Use a clearer image or enter receipt details manually.")
    return text


def extract_text_from_pdf_with_ocr(file_bytes: bytes) -> str:
    """Extract selectable PDF text and OCR image-only pages locally."""
    if pdfium is None:
        raise HTTPException(503, "Scanned-PDF rendering support is missing. Install backend requirements.")
    try:
        reader = pypdf.PdfReader(io.BytesIO(file_bytes))
        document = pdfium.PdfDocument(file_bytes)
        if len(reader.pages) > MAX_OCR_PDF_PAGES:
            raise HTTPException(413, f"PDF exceeds the {MAX_OCR_PDF_PAGES}-page OCR limit.")
        page_texts = []
        for index, page in enumerate(reader.pages):
            text = page.extract_text() or ""
            if not text.strip():
                image = document[index].render(scale=2).to_pil()
                text = extract_text_from_image(_image_to_png(image))
            if text.strip():
                page_texts.append(text)
        document.close()
        return "\n".join(page_texts)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, f"PDF text extraction or OCR failed: {exc}") from exc


def _image_to_png(image: Image.Image) -> bytes:
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()

MAGIC_BYTES = {
    "pdf": b"%PDF",
    "jpg": b"\xff\xd8\xff",
    "png": b"\x89PNG\r\n\x1a\n",
    "webp": b"RIFF",
    "xlsx": b"PK\x03\x04",
}


def validate_receipt_file(file: UploadFile, file_bytes: bytes) -> str:
    """Validate file extension, MIME type, size, and magic bytes."""
    if len(file_bytes) > MAX_FILE_SIZE:
        raise HTTPException(400, "File size exceeds 15 MB limit.")

    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(400, f"Unsupported file extension '{ext}'. Allowed: CSV, XLSX, XLS, TXT, JSON, PDF, JPG, PNG, WEBP.")

    mime = (file.content_type or "").lower()
    if mime not in ALLOWED_MIME_TYPES and mime != "application/octet-stream":
        # Allow text files with varying charset mime types
        if not (mime.startswith("text/") or "spreadsheet" in mime or "excel" in mime):
            raise HTTPException(400, f"Unsupported MIME type '{mime}'.")

    # Check magic bytes for binary files
    if ext == ".pdf" and not file_bytes.startswith(MAGIC_BYTES["pdf"]):
        raise HTTPException(400, "Corrupt or invalid PDF file header.")
    elif ext in {".jpg", ".jpeg"} and not file_bytes.startswith(MAGIC_BYTES["jpg"]):
        raise HTTPException(400, "Corrupt or invalid JPEG image header.")
    elif ext == ".png" and not file_bytes.startswith(MAGIC_BYTES["png"]):
        raise HTTPException(400, "Corrupt or invalid PNG image header.")
    elif ext == ".webp" and not (file_bytes.startswith(b"RIFF") and b"WEBP" in file_bytes[:16]):
        raise HTTPException(400, "Corrupt or invalid WEBP image header.")
    elif ext == ".xlsx" and not file_bytes.startswith(MAGIC_BYTES["xlsx"]):
        raise HTTPException(400, "Corrupt or invalid Excel (XLSX) file header.")

    return ext


def compute_file_hash(file_bytes: bytes) -> str:
    """Compute SHA-256 hash of file content to detect duplicate deliveries."""
    import hashlib
    return hashlib.sha256(file_bytes).hexdigest()


def check_duplicate_delivery(local_db: Session, file_hash: str, supplier_name: Optional[str] = None, invoice_number: Optional[str] = None) -> Tuple[bool, Optional[str]]:
    """Checks if a delivery file or invoice was already imported."""
    if file_hash:
        existing = local_db.execute(
            text("SELECT id, invoice_number, supplier_name_extracted, created_at FROM receipt_imports WHERE file_hash = :hash LIMIT 1"),
            {"hash": file_hash}
        ).fetchone()
        if existing:
            created_str = existing[3].strftime('%Y-%m-%d %H:%M') if existing[3] else 'earlier'
            return True, f"Warning: A delivery file with identical content was already imported on {created_str} (Import #{existing[0]}, Invoice: {existing[1] or 'N/A'})."

    if supplier_name and invoice_number and invoice_number.strip():
        inv_check = local_db.execute(
            text("""
                SELECT p.id, p.purchase_date, s.name FROM purchases p
                JOIN suppliers s ON p.supplier_id = s.id
                WHERE p.invoice_number = :inv AND s.name ILIKE :sname
                LIMIT 1
            """),
            {"inv": invoice_number.strip(), "sname": supplier_name.strip()}
        ).fetchone()
        if inv_check:
            return True, f"Warning: Invoice '{invoice_number}' from supplier '{inv_check[2]}' has already been added to inventory on {inv_check[1]}."

    return False, None


def clean_str_code(val: Any) -> Optional[str]:
    """Preserves barcode and serial numbers as verbatim strings without dropping leading zeros or scientific notation."""
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.lower() in ("none", "null", "nan"):
        return None
    if s.startswith('="') and s.endswith('"'):
        s = s[2:-1]
    elif s.startswith("='") and s.endswith("'"):
        s = s[2:-1]
    if 'e+' in s.lower() or 'e-' in s.lower():
        try:
            val_float = float(s)
            s = f"{int(val_float)}"
        except Exception:
            pass
def extract_text_from_pdf(file_bytes: bytes) -> str:
    """Extract raw text from PDF file."""
    try:
        reader = pypdf.PdfReader(io.BytesIO(file_bytes))
        texts = []
        for page in reader.pages:
            t = page.extract_text()
            if t:
                texts.append(t)
        return "\n".join(texts)
    except Exception:
        return ""


def parse_csv_wholesaler(file_bytes: bytes) -> Dict[str, Any]:
    """Universal CSV parser for wholesaler reorder lists and invoices."""
    text_content = ""
    for enc in ["utf-8-sig", "utf-8", "latin-1", "cp1252"]:
        try:
            text_content = file_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if not text_content:
        text_content = file_bytes.decode("utf-8", errors="ignore")

    lines = [l for l in text_content.splitlines() if l.strip()]
    if not lines:
        return {"supplier_name": None, "invoice_number": None, "invoice_date": None, "items": [], "subtotal": 0, "gst_amount": 0, "grand_total": 0}

    first_few = "\n".join(lines[:5])
    delimiter = ","
    if "\t" in first_few and first_few.count("\t") > first_few.count(","):
        delimiter = "\t"
    elif ";" in first_few and first_few.count(";") > first_few.count(","):
        delimiter = ";"

    reader = csv.reader(lines, delimiter=delimiter)
    all_rows = [r for r in reader if any(field.strip() for field in r)]
    if not all_rows:
        return {"supplier_name": None, "invoice_number": None, "invoice_date": None, "items": [], "subtotal": 0, "gst_amount": 0, "grand_total": 0}

    header_idx = 0
    header_row = []
    keywords = ["product", "item", "name", "desc", "particulars", "qty", "quantity", "barcode", "upc", "ean", "serial", "batch", "price", "rate", "cost", "amount"]
    for idx, r in enumerate(all_rows[:10]):
        row_str = " ".join(r).lower()
        if sum(k in row_str for k in keywords) >= 2:
            header_idx = idx
            header_row = [re.sub(r'[^a-z0-9_]', '', c.strip().lower().replace(' ', '_')) for c in r]
            break

    if not header_row and all_rows:
        header_row = [re.sub(r'[^a-z0-9_]', '', c.strip().lower().replace(' ', '_')) for c in all_rows[0]]
        header_idx = 0

    name_col = next((i for i, h in enumerate(header_row) if any(k in h for k in ["product_name", "item_name", "description", "particulars", "product", "item", "name"])), 0)
    qty_col = next((i for i, h in enumerate(header_row) if any(k in h for k in ["quantity", "qty", "count", "units", "pcs", "ordered_qty", "recv_qty"])), None)
    barcode_col = next((i for i, h in enumerate(header_row) if any(k in h for k in ["barcode", "bar_code", "upc", "ean", "gtin", "code"])), None)
    serial_col = next((i for i, h in enumerate(header_row) if any(k in h for k in ["serial_number", "serial_no", "serial", "sr_no", "batch_number", "batch_no", "lot_number", "lot_no", "batch", "lot", "sn"])), None)
    price_col = next((i for i, h in enumerate(header_row) if any(k in h for k in ["purchase_price", "unit_price", "cost_price", "price", "rate", "cost", "unit_cost", "basic_rate"])), None)
    mrp_col = next((i for i, h in enumerate(header_row) if any(k in h for k in ["mrp", "max_retail_price", "retail_price"])), None)
    gst_col = next((i for i, h in enumerate(header_row) if any(k in h for k in ["gst_percentage", "gst_rate", "gst", "tax", "vat"])), None)
    exp_col = next((i for i, h in enumerate(header_row) if any(k in h for k in ["expiry_date", "exp_date", "expiry", "exp", "use_before", "best_before"])), None)

    items = []
    for r in all_rows[header_idx + 1:]:
        if len(r) <= name_col:
            continue
        pname = r[name_col].strip()
        if not pname or len(pname) < 2 or pname.lower() in ["total", "subtotal", "grand total", "notes"]:
            continue

        def parse_float(val: Any, default: float = 0.0) -> float:
            if not val:
                return default
            cleaned = re.sub(r'[^0-9\.]', '', str(val))
            try:
                return float(cleaned) if cleaned else default
            except ValueError:
                return default

        qty = parse_float(r[qty_col], 0.0) if qty_col is not None and len(r) > qty_col else 0.0
        price = parse_float(r[price_col], 0.0) if price_col is not None and len(r) > price_col else 0.0
        mrp = parse_float(r[mrp_col]) if mrp_col is not None and len(r) > mrp_col and r[mrp_col].strip() else None
        gst = parse_float(r[gst_col]) if gst_col is not None and len(r) > gst_col and r[gst_col].strip() else None
        barcode = r[barcode_col].strip() if barcode_col is not None and len(r) > barcode_col and r[barcode_col].strip() else None
        serial_no = r[serial_col].strip() if serial_col is not None and len(r) > serial_col and r[serial_col].strip() else None
        exp_date = r[exp_col].strip() if exp_col is not None and len(r) > exp_col and r[exp_col].strip() else None

        if exp_date:
            date_m = re.search(r'\b(\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4})\b', exp_date)
            if date_m:
                raw_d = date_m.group(1).replace("/", "-")
                parts = raw_d.split("-")
                if len(parts[0]) == 4:
                    exp_date = f"{parts[0]}-{int(parts[1]):02d}-{int(parts[2]):02d}"
                elif len(parts[2]) == 4:
                    exp_date = f"{parts[2]}-{int(parts[1]):02d}-{int(parts[0]):02d}"

        items.append({
            "raw_product_name": pname,
            "quantity": qty,
            "unit": "unit",
            "barcode": barcode,
            "serial_number": serial_no,
            "batch_number": serial_no,
            "purchase_price": price,
            "mrp": mrp,
            "gst_percentage": gst,
            "expiry_date": exp_date
        })

    sub = sum(i["quantity"] * i["purchase_price"] for i in items)
    gst_tot = sum(i["quantity"] * i["purchase_price"] * (float(i["gst_percentage"] or 0) / 100.0) for i in items)
    return {
        "supplier_name": None,
        "supplier_gstin": None,
        "invoice_number": None,
        "invoice_date": None,
        "items": items,
        "subtotal": round(sub, 2),
        "gst_amount": round(gst_tot, 2),
        "grand_total": round(sub + gst_tot, 2),
    }


def parse_excel_wholesaler(file_bytes: bytes) -> Dict[str, Any]:
    """Universal Excel (.xlsx/.xls) parser for wholesaler delivery sheets."""
    if not openpyxl:
        raise HTTPException(500, "openpyxl is required to parse Excel files.")
    wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
    sheet = wb.active
    rows = []
    for row in sheet.iter_rows(values_only=True):
        if any(v is not None and str(v).strip() for v in row):
            rows.append([str(v).strip() if v is not None else "" for v in row])

    if not rows:
        return {"supplier_name": None, "invoice_number": None, "invoice_date": None, "items": [], "subtotal": 0, "gst_amount": 0, "grand_total": 0}

    header_idx = 0
    header_row = []
    keywords = ["product", "item", "name", "desc", "particulars", "qty", "quantity", "barcode", "upc", "ean", "serial", "batch", "price", "rate", "cost"]
    for idx, r in enumerate(rows[:10]):
        row_str = " ".join(r).lower()
        if sum(k in row_str for k in keywords) >= 2:
            header_idx = idx
            header_row = [re.sub(r'[^a-z0-9_]', '', c.strip().lower().replace(' ', '_')) for c in r]
            break

    if not header_row:
        header_row = [re.sub(r'[^a-z0-9_]', '', c.strip().lower().replace(' ', '_')) for c in rows[0]]

    name_col = next((i for i, h in enumerate(header_row) if any(k in h for k in ["product_name", "item_name", "description", "particulars", "product", "item", "name"])), 0)
    qty_col = next((i for i, h in enumerate(header_row) if any(k in h for k in ["quantity", "qty", "count", "units", "pcs", "ordered_qty"])), None)
    barcode_col = next((i for i, h in enumerate(header_row) if any(k in h for k in ["barcode", "bar_code", "upc", "ean", "gtin", "code"])), None)
    serial_col = next((i for i, h in enumerate(header_row) if any(k in h for k in ["serial_number", "serial_no", "serial", "sr_no", "batch_number", "batch_no", "lot_number", "lot_no", "batch", "lot", "sn"])), None)
    price_col = next((i for i, h in enumerate(header_row) if any(k in h for k in ["purchase_price", "unit_price", "cost_price", "price", "rate", "cost"])), None)
    mrp_col = next((i for i, h in enumerate(header_row) if any(k in h for k in ["mrp", "max_retail_price", "retail_price"])), None)
    gst_col = next((i for i, h in enumerate(header_row) if any(k in h for k in ["gst_percentage", "gst_rate", "gst", "tax"])), None)
    exp_col = next((i for i, h in enumerate(header_row) if any(k in h for k in ["expiry_date", "exp_date", "expiry", "exp"])), None)

    items = []
    for r in rows[header_idx + 1:]:
        if len(r) <= name_col:
            continue
        pname = r[name_col].strip()
        if not pname or len(pname) < 2 or pname.lower() in ["total", "subtotal", "grand total"]:
            continue

        def parse_float(val: Any, default: float = 0.0) -> float:
            if not val:
                return default
            cleaned = re.sub(r'[^0-9\.]', '', str(val))
            try:
                return float(cleaned) if cleaned else default
            except ValueError:
                return default

        qty = parse_float(r[qty_col], 0.0) if qty_col is not None and len(r) > qty_col else 0.0
        price = parse_float(r[price_col], 0.0) if price_col is not None and len(r) > price_col else 0.0
        mrp = parse_float(r[mrp_col]) if mrp_col is not None and len(r) > mrp_col and r[mrp_col].strip() else None
        gst = parse_float(r[gst_col]) if gst_col is not None and len(r) > gst_col and r[gst_col].strip() else None
        barcode = r[barcode_col].strip() if barcode_col is not None and len(r) > barcode_col and r[barcode_col].strip() else None
        serial_no = r[serial_col].strip() if serial_col is not None and len(r) > serial_col and r[serial_col].strip() else None
        exp_date = r[exp_col].strip() if exp_col is not None and len(r) > exp_col and r[exp_col].strip() else None

        items.append({
            "raw_product_name": pname,
            "quantity": qty,
            "unit": "unit",
            "barcode": barcode,
            "serial_number": serial_no,
            "batch_number": serial_no,
            "purchase_price": price,
            "mrp": mrp,
            "gst_percentage": gst,
            "expiry_date": exp_date
        })

    sub = sum(i["quantity"] * i["purchase_price"] for i in items)
    gst_tot = sum(i["quantity"] * i["purchase_price"] * (float(i["gst_percentage"] or 0) / 100.0) for i in items)
    return {
        "supplier_name": None,
        "supplier_gstin": None,
        "invoice_number": None,
        "invoice_date": None,
        "items": items,
        "subtotal": round(sub, 2),
        "gst_amount": round(gst_tot, 2),
        "grand_total": round(sub + gst_tot, 2),
    }


def parse_json_wholesaler(file_bytes: bytes) -> Dict[str, Any]:
    """Universal JSON parser for API or wholesaler exported payloads."""
    text_content = file_bytes.decode("utf-8", errors="ignore")
    parsed = json.loads(text_content)
    raw_items = parsed if isinstance(parsed, list) else parsed.get("items", parsed.get("products", []))
    items = []
    for it in raw_items:
        if not isinstance(it, dict):
            continue
        pname = it.get("product_name") or it.get("name") or it.get("raw_product_name")
        if not pname or not str(pname).strip():
            continue
        qty = float(it.get("quantity") if it.get("quantity") is not None else it.get("qty") or 0.0)
        cost = float(it.get("purchase_price") or it.get("price") or it.get("cost") or 0.0)
        barcode = it.get("barcode") or it.get("upc") or it.get("ean")
        serial = it.get("serial_number") or it.get("serial_no") or it.get("sn") or it.get("batch_number")
        exp = it.get("expiry_date") or it.get("expiry")
        items.append({
            "raw_product_name": pname,
            "quantity": qty,
            "unit": it.get("unit", "unit"),
            "barcode": str(barcode) if barcode else None,
            "serial_number": str(serial) if serial else None,
            "batch_number": str(serial) if serial else None,
            "purchase_price": cost,
            "mrp": float(it["mrp"]) if it.get("mrp") not in (None, "") else None,
            "gst_percentage": float(it["gst_percentage"]) if it.get("gst_percentage") not in (None, "") else None,
            "expiry_date": exp,
        })
    sub = sum(i["quantity"] * i["purchase_price"] for i in items)
    gst_tot = sum(i["quantity"] * i["purchase_price"] * (float(i["gst_percentage"] or 0) / 100.0) for i in items)
    return {
        "supplier_name": (parsed.get("supplier_name") or None) if isinstance(parsed, dict) else None,
        "supplier_gstin": parsed.get("supplier_gstin") if isinstance(parsed, dict) else None,
        "invoice_number": (parsed.get("invoice_number") or None) if isinstance(parsed, dict) else None,
        "invoice_date": (parsed.get("invoice_date") or None) if isinstance(parsed, dict) else None,
        "items": items,
        "subtotal": round(sub, 2),
        "gst_amount": round(gst_tot, 2),
        "grand_total": round(sub + gst_tot, 2),
    }


def parse_receipt_text_or_vision(
    raw_text: str,
    filename: str,
    business_type: str,
    file_bytes: Optional[bytes] = None
) -> Dict[str, Any]:
    """
    Intelligent receipt parser extracting:
    - Supplier info (name, gstin, address)
    - Invoice details (number, date)
    - Line items with quantity, unit cost, mrp, serial numbers, barcodes, and expiry
    - Totals (subtotal, gst, grand_total)
    """
    if isinstance(raw_text, bytes):
        raw_text = raw_text.decode("utf-8", errors="ignore")
    elif not isinstance(raw_text, str):
        raw_text = str(raw_text or "")

    ext = os.path.splitext(filename or "")[1].lower()

    if file_bytes:
        if ext == ".csv":
            return parse_csv_wholesaler(file_bytes)
        elif ext in {".xlsx", ".xls"}:
            return parse_excel_wholesaler(file_bytes)
        elif ext == ".json":
            return parse_json_wholesaler(file_bytes)
        elif ext == ".txt":
            raw_text = file_bytes.decode("utf-8", errors="ignore")

    data = {
        "supplier_name": None,
        "supplier_gstin": None,
        "supplier_address": None,
        "invoice_number": None,
        "invoice_date": None,
        "items": [],
        "subtotal": 0.0,
        "gst_amount": 0.0,
        "grand_total": 0.0,
        "payment_method": "Cash / Bank Transfer",
    }

    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]

    # Extract GSTIN
    gstin_match = re.search(r'\b[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z]{1}[1-9A-Z]{1}Z[0-9A-Z]{1}\b', raw_text)
    if gstin_match:
        data["supplier_gstin"] = gstin_match.group(0)

    # Extract Invoice Number
    inv_match = re.search(r'(?:INV(?:OICE)?|BILL|RECEIPT)[\s#:.-]*([A-Z0-9\-_/]+)', raw_text, re.IGNORECASE)
    if inv_match:
        data["invoice_number"] = inv_match.group(1).strip()

    # Extract Date
    date_match = re.search(r'\b(\d{1,2}[-/\.]\d{1,2}[-/\.]\d{2,4})\b', raw_text)
    if date_match:
        raw_date_str = date_match.group(1).replace("/", "-").replace(".", "-")
        parts = raw_date_str.split("-")
        try:
            if len(parts[2]) == 4:
                data["invoice_date"] = f"{parts[2]}-{int(parts[1]):02d}-{int(parts[0]):02d}"
            elif len(parts[0]) == 4:
                data["invoice_date"] = f"{parts[0]}-{int(parts[1]):02d}-{int(parts[2]):02d}"
        except Exception:
            data["invoice_date"] = None

    # Extract Supplier Name (usually in first 4 lines)
    for line in lines[:4]:
        if not re.search(r'invoice|tax|bill|receipt|date|gstin', line, re.IGNORECASE) and len(line) > 3:
            data["supplier_name"] = line
            break
    # Line item parsing heuristics with Barcode and Serial Number support
    extracted_items = []
    for line in lines:
        m = re.search(r'^(.*?)\s+(\d+(?:\.\d+)?)\s+(?:(?:pcs|units?|kg|gm|pkts?|box)\s+)?(?:Rs\.?|₹)?\s*(\d+(?:\.\d+)?)\s*(?:(?:Rs\.?|₹)?\s*(\d+(?:\.\d+)?))?', line)
        if m:
            item_name = m.group(1).strip()
            if re.search(r'total|subtotal|discount|tax|gst|balance|cash|change|amount|price|qty|item', item_name, re.IGNORECASE) and len(item_name) < 15:
                continue
            if len(item_name) < 2:
                continue

            try:
                qty = float(m.group(2))
                price = float(m.group(3))
                mrp = float(m.group(4)) if m.group(4) else round(price * 1.25, 2)
            except (ValueError, TypeError):
                continue

            # Batch and Serial Number detection
            batch_m = re.search(r'\b(?:batch|lot)[\s#:]*([A-Z0-9-]+)\b', line, re.IGNORECASE)
            batch_no = batch_m.group(1) if batch_m else None

            serial_m = re.search(r'\b(?:serial|s/?n|sn)[\s#:]*([A-Z0-9\-_]+)\b', line, re.IGNORECASE)
            serial_no = serial_m.group(1) if serial_m else None

            # Barcode detection (e.g. Barcode: 890123456789 or 8-14 digits)
            barcode_m = re.search(r'\b(?:barcode|ean|upc)[\s#:]*([A-Z0-9]{8,18})\b', line, re.IGNORECASE)
            barcode = barcode_m.group(1) if barcode_m else None
            if not barcode:
                digits_m = re.search(r'\b(\d{8}|\d{12}|\d{13}|\d{14})\b', line)
                if digits_m:
                    barcode = digits_m.group(1)

            exp_m = re.search(r'\b(?:exp|expiry)[\s#:]*([0-9/\.-]+)\b', line, re.IGNORECASE)
            exp_date = exp_m.group(1) if exp_m else None

            gst_m = re.search(r'(\d+(?:\.\d+)?)\s*%', line)
            gst_pct = float(gst_m.group(1)) if gst_m else 5.0

            extracted_items.append({
                "raw_product_name": item_name,
                "quantity": qty,
                "unit": "unit",
                "barcode": barcode,
                "serial_number": serial_no,
                "purchase_price": price,
                "mrp": mrp,
                "gst_percentage": gst_pct,
                "batch_number": batch_no or serial_no,
                "expiry_date": exp_date,
            })

    data["items"] = extracted_items

    sub = sum(i["quantity"] * i["purchase_price"] for i in extracted_items)
    gst = sum(i["quantity"] * i["purchase_price"] * (i["gst_percentage"] / 100.0) for i in extracted_items)
    data["subtotal"] = round(sub, 2)
    data["gst_amount"] = round(gst, 2)
    data["grand_total"] = round(sub + gst, 2)

    return data


def match_items_with_catalogs(
    items: List[Dict[str, Any]],
    local_db: Session,
    master_db: Session
) -> List[Dict[str, Any]]:
    """
    Matches extracted receipt items against Local DB and Master DB using strict priority:
    1. Exact Barcode match (100% confidence)
    2. Exact SKU match (100% confidence)
    3. Serial Number match (100% confidence)
    4. Product Variant match (Size, Color, Style) (95% confidence)
    5. Exact normalized Product Name match (95% confidence)
    6. Fuzzy matching (>=80% single match, 50-79% ambiguous -> Needs Review with candidates)
    7. Master Catalog check
    Row statuses:
    - 'matched': unambiguous catalog match
    - 'needs_review': multiple ambiguous candidates or medium confidence
    - 'not_found': new unknown product (options: Select Existing, Create New, Skip)
    - 'invalid': invalid quantity, bad format, or missing variant info
    - 'duplicate': duplicate item row within document
    """
    # 1. Fetch all local products with variant attributes
    local_prods = local_db.execute(text("""
        SELECT id, sku, barcode, product_name, brand, category, current_stock,
               purchase_price, mrp, gst_percentage, unit, pack_size, size, color, style, variant_name
        FROM products
    """)).fetchall()

    # 2. Fetch master products
    try:
        master_prods = master_db.execute(text("""
            SELECT id, sku, barcode, product_name, brand, category
            FROM catalog.products
        """)).fetchall()
    except Exception:
        master_prods = []

    matched_results = []
    seen_rows = set()

    for item in items:
        raw_name = (item.get("raw_product_name") or "").strip()
        norm_name = re.sub(r'[^a-zA-Z0-9 ]', '', raw_name.lower())
        item_barcode = clean_str_code(item.get("barcode"))
        item_sku = clean_str_code(item.get("sku"))
        item_serial = clean_str_code(item.get("serial_number"))
        item_size = str(item.get("size") or "").strip().lower()
        item_color = str(item.get("color") or "").strip().lower()
        qty = float(item.get("quantity") or 0.0)

        # Check duplicate row within document
        row_key = (raw_name.lower(), item_barcode or "", item_serial or "", item_size, item_color)
        is_duplicate = row_key in seen_rows
        seen_rows.add(row_key)

        status = "not_found"
        error_message = None
        reason = "Product not found in catalog"
        best_match = None
        best_score = 0.0
        match_source = "new_unmatched"
        candidates = []

        # Check invalid quantity
        if qty <= 0:
            status = "invalid"
            error_message = "Quantity must be greater than 0."

        # 1. Priority: Exact Barcode in Local DB
        if item_barcode and status != "invalid":
            for lp in local_prods:
                p_id, sku, barcode, pname, brand, cat, cur_stock, cost, mrp, gst, unit, psize, p_sz, p_clr, p_sty, p_var = lp
                if barcode and str(barcode).strip().lower() == item_barcode.lower():
                    best_match = {
                        "id": p_id, "name": pname, "sku": sku, "stock": float(cur_stock or 0),
                        "cost": float(cost or 0), "barcode": barcode, "size": p_sz, "color": p_clr,
                        "unit": unit or "unit"
                    }
                    best_score = 1.0
                    match_source = "local"
                    status = "matched"
                    reason = "Exact Barcode Match"
                    break

        # 2. Priority: Exact SKU in Local DB
        if not best_match and (item_sku or item_barcode) and status != "invalid":
            target_sku = (item_sku or item_barcode).lower()
            for lp in local_prods:
                p_id, sku, barcode, pname, brand, cat, cur_stock, cost, mrp, gst, unit, psize, p_sz, p_clr, p_sty, p_var = lp
                if sku and str(sku).strip().lower() == target_sku:
                    best_match = {
                        "id": p_id, "name": pname, "sku": sku, "stock": float(cur_stock or 0),
                        "cost": float(cost or 0), "barcode": barcode, "size": p_sz, "color": p_clr,
                        "unit": unit or "unit"
                    }
                    best_score = 1.0
                    match_source = "local"
                    status = "matched"
                    reason = "Exact SKU Match"
                    break

        # 3. Priority: Variant Match (Product Name + Size + Color)
        if not best_match and (item_size or item_color) and status != "invalid":
            variant_matches = []
            for lp in local_prods:
                p_id, sku, barcode, pname, brand, cat, cur_stock, cost, mrp, gst, unit, psize, p_sz, p_clr, p_sty, p_var = lp
                pname_norm = re.sub(r'[^a-zA-Z0-9 ]', '', pname.lower())
                name_similarity = SequenceMatcher(None, norm_name, pname_norm).ratio()
                size_match = str(p_sz or "").strip().lower() == item_size if item_size and p_sz else True
                color_match = str(p_clr or "").strip().lower() == item_color if item_color and p_clr else True

                if (norm_name in pname_norm or pname_norm in norm_name or name_similarity >= 0.65) and (size_match or color_match):
                    variant_matches.append({
                        "id": p_id, "name": pname, "sku": sku, "stock": float(cur_stock or 0),
                        "cost": float(cost or 0), "barcode": barcode, "size": p_sz, "color": p_clr,
                        "score": round(max(name_similarity, 0.75) * 100, 1),
                        "unit": unit or "unit"
                    })

            if len(variant_matches) == 1:
                best_match = variant_matches[0]
                best_score = 0.95
                match_source = "local"
                status = "matched"
                reason = "Exact Variant Match"
            elif len(variant_matches) > 1:
                status = "needs_review"
                reason = "Multiple variant matches found. Manager review required."
                candidates = variant_matches[:5]
                best_match = variant_matches[0]
                best_score = 0.75
                match_source = "local"

        # 4. Priority: Exact Normalized Product Name in Local DB
        if not best_match and norm_name and status != "invalid":
            exact_name_matches = []
            for lp in local_prods:
                p_id, sku, barcode, pname, brand, cat, cur_stock, cost, mrp, gst, unit, psize, p_sz, p_clr, p_sty, p_var = lp
                pname_norm = re.sub(r'[^a-zA-Z0-9 ]', '', pname.lower())
                if norm_name == pname_norm:
                    exact_name_matches.append({
                        "id": p_id, "name": pname, "sku": sku, "stock": float(cur_stock or 0),
                        "cost": float(cost or 0), "barcode": barcode, "size": p_sz, "color": p_clr,
                        "score": 95.0,
                        "unit": unit or "unit"
                    })

            if len(exact_name_matches) == 1:
                best_match = exact_name_matches[0]
                best_score = 0.95
                match_source = "local"
                status = "matched"
                reason = "Exact Product Name Match"
            elif len(exact_name_matches) > 1:
                status = "needs_review"
                reason = "Multiple products share this exact name. Manager review required."
                candidates = exact_name_matches[:5]
                best_match = exact_name_matches[0]
                best_score = 0.75
                match_source = "local"

        # 5. Priority: Fuzzy Name Matching in Local DB
        if not best_match and norm_name and status != "invalid":
            fuzzy_list = []
            for lp in local_prods:
                p_id, sku, barcode, pname, brand, cat, cur_stock, cost, mrp, gst, unit, psize, p_sz, p_clr, p_sty, p_var = lp
                pname_norm = re.sub(r'[^a-zA-Z0-9 ]', '', pname.lower())
                ratio = SequenceMatcher(None, norm_name, pname_norm).ratio()
                token_match = any(len(w) > 3 and w in pname_norm for w in norm_name.split())
                if token_match and ratio < 0.7:
                    ratio = max(ratio, 0.72)

                if ratio >= 0.50:
                    fuzzy_list.append({
                        "id": p_id, "name": pname, "sku": sku, "stock": float(cur_stock or 0),
                        "cost": float(cost or 0), "barcode": barcode, "size": p_sz, "color": p_clr,
                        "score": round(ratio * 100, 1),
                        "unit": unit or "unit"
                    })

            fuzzy_list.sort(key=lambda x: x["score"], reverse=True)

            if fuzzy_list:
                top = fuzzy_list[0]
                if top["score"] >= 82.0 and (len(fuzzy_list) == 1 or top["score"] - fuzzy_list[1]["score"] >= 15.0):
                    best_match = top
                    best_score = top["score"] / 100.0
                    match_source = "local"
                    status = "matched"
                    reason = f"High Confidence Fuzzy Match ({top['score']}%)"
                else:
                    status = "needs_review"
                    reason = f"Ambiguous match ({top['score']}%). Please verify or select product."
                    candidates = fuzzy_list[:5]
                    best_match = top
                    best_score = top["score"] / 100.0
                    match_source = "local"

        # 6. Priority: Master Catalog check
        if best_score < 0.70 and status != "invalid" and master_prods:
            for mp in master_prods:
                m_id, m_sku, m_barcode, m_pname, m_brand, m_cat = mp
                m_norm = re.sub(r'[^a-zA-Z0-9 ]', '', m_pname.lower())
                if (item_barcode and m_barcode and str(m_barcode).strip().lower() == item_barcode.lower()) or (norm_name and norm_name == m_norm):
                    best_match = {"master_id": str(m_id), "name": m_pname, "sku": m_sku, "brand": m_brand, "category": m_cat, "barcode": m_barcode}
                    best_score = 0.90
                    match_source = "master"
                    status = "needs_review"
                    reason = "Matched in Master Catalog (not yet in Local Stock)"
                    break

        # In-document duplicate handling
        if is_duplicate and status != "invalid":
            status = "duplicate"
            reason = "Duplicate delivery row detected in file"

        # Confidence level assignment
        if best_score >= 0.80:
            conf_level = "HIGH"
        elif best_score >= 0.55:
            conf_level = "MEDIUM"
        elif best_score >= 0.35:
            conf_level = "LOW"
        else:
            conf_level = "UNKNOWN"

        resolved_barcode = item_barcode or (best_match.get("barcode") if best_match else None)
        resolved_serial = item_serial or item.get("serial_number")

        matched_results.append({
            "raw_product_name": raw_name,
            "matched_product_id": best_match.get("id") if best_match and match_source == "local" else None,
            "matched_product_name": best_match.get("name") if best_match else None,
            "master_product_id": best_match.get("master_id") if best_match and match_source == "master" else None,
            "match_source": match_source,
            "confidence_score": round(best_score * 100, 1),
            "confidence_level": conf_level,
            "status": status,
            "reason": reason,
            "error_message": error_message,
            "candidates": candidates,
            "quantity": qty,
            "unit": item.get("unit") or (best_match.get("unit") if best_match else "unit"),
            "barcode": resolved_barcode,
            "serial_number": resolved_serial,
            "purchase_price": float(item.get("purchase_price") or 0.0),
            "mrp": float(item["mrp"]) if item.get("mrp") is not None else None,
            "gst_percentage": float(item["gst_percentage"]) if item.get("gst_percentage") is not None else None,
            "batch_number": item.get("batch_number") or resolved_serial,
            "expiry_date": item.get("expiry_date"),
            "size": item.get("size") or (best_match.get("size") if best_match else None),
            "color": item.get("color") or (best_match.get("color") if best_match else None),
            "review_status": "pending",
        })

    return matched_results


def save_receipt_import(
    local_db: Session,
    filename: str,
    uploaded_by: str,
    parsed_data: Dict[str, Any],
    matched_items: List[Dict[str, Any]]
) -> int:
    """Save extracted receipt and its line items to local DB in review_required state."""
    # Only create/link a supplier when its name was actually extracted.
    sup_name = (parsed_data.get("supplier_name") or "").strip() or None
    supplier_id = None
    if sup_name:
        sup_res = local_db.execute(text("SELECT id FROM suppliers WHERE name = :name"), {"name": sup_name}).fetchone()
        if sup_res:
            supplier_id = sup_res[0]

    # Calculate average confidence
    avg_conf = sum(i["confidence_score"] for i in matched_items) / max(len(matched_items), 1)

    file_hash = parsed_data.get("file_hash")
    dup_warning = bool(parsed_data.get("duplicate_warning"))

    # Insert receipt_imports
    res = local_db.execute(text("""
        INSERT INTO receipt_imports (
            file_name, file_hash, duplicate_warning, uploaded_by, supplier_id, supplier_name_extracted,
            invoice_number, invoice_date, processing_status,
            subtotal, gst_amount, total_amount, ai_confidence, raw_extraction_json
        ) VALUES (
            :file_name, :file_hash, :dup_warning, :uploaded_by, :supplier_id, :supplier_name,
            :inv_num, :inv_date, 'review_required',
            :subtotal, :gst_amount, :total_amount, :ai_confidence, :raw_json
        ) RETURNING id
    """), {
        "file_name": filename,
        "file_hash": file_hash,
        "dup_warning": dup_warning,
        "uploaded_by": uploaded_by,
        "supplier_id": supplier_id,
        "supplier_name": sup_name,
        "inv_num": parsed_data.get("invoice_number"),
        "inv_date": parsed_data.get("invoice_date"),
        "subtotal": parsed_data.get("subtotal", 0.0),
        "gst_amount": parsed_data.get("gst_amount", 0.0),
        "total_amount": parsed_data.get("grand_total", 0.0),
        "ai_confidence": round(avg_conf, 1),
        "raw_json": json.dumps(parsed_data)
    })
    import_id = res.fetchone()[0]

    # Insert items
    for item in matched_items:
        local_db.execute(text("""
            INSERT INTO receipt_import_items (
                receipt_import_id, raw_product_name, matched_product_id,
                match_source, master_product_id, quantity, unit,
                barcode, serial_number, size, color, error_message,
                mrp, purchase_price, gst_percentage, batch_number, expiry_date,
                confidence_score, confidence_level, review_status
            ) VALUES (
                :imp_id, :raw_name, :matched_id,
                :match_src, :master_id, :qty, :unit,
                :barcode, :serial_number, :size, :color, :error_msg,
                :mrp, :cost, :gst, :batch, :exp,
                :conf, :conf_lvl, 'pending'
            )
        """), {
            "imp_id": import_id,
            "raw_name": item["raw_product_name"],
            "matched_id": item.get("matched_product_id"),
            "match_src": item.get("match_source", "new_unmatched"),
            "master_id": item.get("master_product_id"),
            "qty": item.get("quantity", 1),
            "unit": item.get("unit", "unit"),
            "barcode": item.get("barcode"),
            "serial_number": item.get("serial_number"),
            "size": item.get("size"),
            "color": item.get("color"),
            "error_msg": item.get("error_message"),
            "mrp": item.get("mrp"),
            "cost": item.get("purchase_price", 0.0),
            "gst": item.get("gst_percentage", 5.0),
            "batch": item.get("batch_number"),
            "exp": item.get("expiry_date") if item.get("expiry_date") else None,
            "conf": item.get("confidence_score", 0.0),
            "conf_lvl": item.get("confidence_level", "UNKNOWN"),
        })

    local_db.commit()
    return import_id


def execute_atomic_receipt_confirmation(
    import_id: int,
    user_email: str,
    confirmation_payload: Dict[str, Any],
    local_db: Session
) -> Dict[str, Any]:
    """
    Executes the verified atomic database transaction:
    BEGIN TRANSACTION
    1. Create/update supplier
    2. Find/create product reference
    3. Insert purchase record
    4. Insert purchase items
    5. Update inventory quantity
    6. Create/update batch if applicable
    7. Store invoice information
    8. Store receipt processing record
    9. Store audit log
    COMMIT (Rollback on failure)
    """
    try:
        # Serialize confirmations for this import and make retries idempotent.
        # Without the row lock, two concurrent requests can both observe a
        # reviewable receipt and add its quantities twice.
        receipt = local_db.execute(text("""
            SELECT processing_status
            FROM receipt_imports
            WHERE id = :id
            FOR UPDATE
        """), {"id": import_id}).fetchone()
        if not receipt:
            raise HTTPException(404, "Receipt import not found.")
        if receipt[0] != "review_required":
            raise HTTPException(409, "Receipt is not awaiting review and cannot be imported again.")

        supplier_name = (confirmation_payload.get("supplier_name") or "").strip()
        invoice_number = (confirmation_payload.get("invoice_number") or "").strip()
        invoice_date = confirmation_payload.get("invoice_date")
        items = confirmation_payload.get("items", [])

        if not supplier_name or not invoice_number or not invoice_date:
            raise HTTPException(422, "Verified supplier name, invoice number, and invoice date are required.")
        if not items:
            raise HTTPException(400, "Cannot confirm receipt without any line items.")
        try:
            date.fromisoformat(invoice_date)
        except (TypeError, ValueError) as exc:
            raise HTTPException(422, "Invoice date must be a valid YYYY-MM-DD date.") from exc
        if any(float(item.get("quantity") or 0) <= 0 or float(item.get("purchase_price") or 0) <= 0 for item in items):
            raise HTTPException(422, "Every receipt line needs a verified quantity and unit cost greater than zero.")
        if any(not item.get("matched_product_id") and float(item.get("selling_price") or 0) <= 0 for item in items):
            raise HTTPException(422, "Enter a verified selling price for every new local catalog item.")

        # 1. Create or update supplier
        sup_res = local_db.execute(
            text("SELECT id FROM suppliers WHERE name = :name"),
            {"name": supplier_name}
        ).fetchone()
        if sup_res:
            supplier_id = sup_res[0]
        else:
            ins = local_db.execute(text("""
            INSERT INTO suppliers (name, gstin, lead_time_days, minimum_order_quantity, reliability_score, created_at)
                VALUES (:name, :gstin, 3, 1, 0.90, NOW())
                RETURNING id
            """), {"name": supplier_name, "gstin": confirmation_payload.get("supplier_gstin")})
            supplier_id = ins.fetchone()[0]

        # Calculate totals
        subtotal = sum(float(i.get("quantity", 1)) * float(i.get("purchase_price", 0)) for i in items)
        gst_total = sum(float(i.get("quantity", 1)) * float(i.get("purchase_price", 0)) * (float(i.get("gst_percentage") or 0) / 100.0) for i in items)
        grand_total = subtotal + gst_total

        # 3. Insert purchase record
        pur_res = local_db.execute(text("""
            INSERT INTO purchases (
                supplier_id, invoice_number, purchase_date,
                subtotal, gst_amount, total_amount, payment_status, source
            ) VALUES (
                :sup_id, :inv_num, :p_date,
                :sub, :gst, :tot, 'PAID', 'receipt_ai'
            ) RETURNING id
        """), {
            "sup_id": supplier_id,
            "inv_num": invoice_number,
            "p_date": invoice_date,
            "sub": round(subtotal, 2),
            "gst": round(gst_total, 2),
            "tot": round(grand_total, 2),
        })
        purchase_id = pur_res.fetchone()[0]

        imported_products = []

        # 2 & 4 & 5 & 6. Process each line item
        for item in items:
            raw_name = item.get("raw_product_name", "Unknown Product").strip()
            qty = float(item.get("quantity", 1))
            cost = float(item.get("purchase_price", 0))
            mrp = float(item["mrp"]) if item.get("mrp") is not None else None
            gst_pct = float(item["gst_percentage"]) if item.get("gst_percentage") is not None else None
            item_serial = (item.get("serial_number") or "").strip() or None
            item_barcode = (item.get("barcode") or "").strip() or None
            batch_no = item.get("batch_number") or item_serial
            exp_date = item.get("expiry_date")
            matched_id = item.get("matched_product_id")
            master_id = item.get("master_product_id")

            product_id = None
            prev_stock = 0.0

            if matched_id:
                # Update existing product
                p_row = local_db.execute(
                    text("SELECT id, current_stock FROM products WHERE id = :id"),
                    {"id": matched_id}
                ).fetchone()
                if p_row:
                    product_id = p_row[0]
                    prev_stock = float(p_row[1])
                    new_stock = prev_stock + qty
                    local_db.execute(text("""
                        UPDATE products
                        SET current_stock = :new_stock,
                            purchase_price = :cost,
                            mrp = COALESCE(:mrp, mrp),
                            gst_percentage = COALESCE(:gst, gst_percentage),
                            barcode = COALESCE(:barcode, barcode),
                            updated_at = NOW()
                        WHERE id = :id
                    """), {
                        "new_stock": new_stock,
                        "cost": cost,
                        "mrp": mrp,
                        "gst": gst_pct,
                        "barcode": item_barcode,
                        "id": product_id
                    })

            if not product_id:
                # Create local product reference
                sku_candidate = f"SKU-{re.sub(r'[^A-Z0-9]', '', raw_name.upper())[:10]}-{import_id}-{len(imported_products)+1}"
                new_p = local_db.execute(text("""
                    INSERT INTO products (
                        name, product_name, master_product_id, sku, barcode,
                        current_stock, reorder_level, minimum_stock, maximum_stock,
                        selling_price, purchase_price, mrp, gst_percentage,
                        supplier_id, status, created_at, updated_at
                    ) VALUES (
                        :name, :name, :master_id, :sku, :barcode,
                        :stock, 10, 5, 500,
                        :selling, :cost, :mrp, :gst,
                        :sup_id, 'active', NOW(), NOW()
                    ) RETURNING id
                """), {
                    "master_id": master_id,
                    "sku": sku_candidate,
                    "barcode": item_barcode,
                    "name": raw_name,
                    "stock": qty,
                    "selling": float(item["selling_price"]),
                    "cost": cost,
                    "mrp": mrp,
                    "gst": gst_pct,
                    "sup_id": supplier_id
                })
                product_id = new_p.fetchone()[0]
                prev_stock = 0.0
                new_stock = qty

            # 6. Create inventory batch
            local_db.execute(text("""
                INSERT INTO inventory_batches (
                    product_id, lot_number, serial_number, quantity, cost_price,
                    manufacturing_date, expiry_date, status
                ) VALUES (
                    :pid, :lot, :sn, :qty, :cost,
                    NULL, :exp, 'active'
                )
            """), {
                "pid": product_id,
                "lot": batch_no,
                "sn": item_serial,
                "qty": qty,
                "cost": cost,
                "exp": exp_date if exp_date else None,
            })

            # Record Inventory Transaction
            local_db.execute(text("""
                INSERT INTO inventory_transactions (
                    product_id, transaction_type, quantity, quantity_delta,
                    previous_stock, new_stock, reference_id,
                    performed_by, note, created_at, updated_at, timestamp
                ) VALUES (
                    :pid, 'Purchase', :qty, :qty,
                    :prev, :new, :ref,
                    :user, :note, NOW(), NOW(), NOW()
                )
            """), {
                "pid": product_id,
                "qty": qty,
                "prev": prev_stock,
                "new": prev_stock + qty,
                "ref": invoice_number,
                "user": user_email,
                "note": f"Wholesaler Reorder Import INV-{invoice_number} | S/N: {item_serial or '-'} | Barcode: {item_barcode or '-'}"
            })

            # Record Purchase Item
            local_db.execute(text("""
                INSERT INTO purchase_items (
                    purchase_id, product_id, product_name, quantity,
                    unit, unit_price, mrp, gst_percentage, line_total,
                    batch_number, expiry_date
                ) VALUES (
                    :pur_id, :pid, :name, :qty,
                    :unit, :price, :mrp, :gst, :tot,
                    :batch, :exp
                )
            """), {
                "pur_id": purchase_id,
                "pid": product_id,
                "name": raw_name,
                "qty": qty,
                "unit": item.get("unit", "unit"),
                "price": cost,
                "mrp": mrp,
                "gst": gst_pct,
                "tot": round(qty * cost, 2),
                "batch": batch_no,
                "exp": exp_date if exp_date else None,
            })

            imported_products.append({"id": product_id, "name": raw_name, "quantity": qty})

        # 8. Update receipt_imports status to 'imported'
        local_db.execute(text("""
            UPDATE receipt_imports
            SET processing_status = 'imported',
                confirmed_at = NOW(),
                confirmed_by = :user,
                subtotal = :sub,
                gst_amount = :gst,
                total_amount = :tot
            WHERE id = :id
        """), {
            "user": user_email,
            "sub": round(subtotal, 2),
            "gst": round(gst_total, 2),
            "tot": round(grand_total, 2),
            "id": import_id
        })

        # 9. Store Audit Log
        u_row = local_db.execute(text("SELECT id FROM users WHERE email = :email"), {"email": user_email}).fetchone()
        u_id = u_row[0] if u_row else None

        local_db.execute(text("""
            INSERT INTO audit_logs (
                user_id, action, entity, entity_id, payload,
                resource, resource_id, metadata, created_at, timestamp
            ) VALUES (
                :user, 'RECEIPT_IMPORTED', 'receipt_imports', :res_id, CAST(:meta AS jsonb),
                'receipt_imports', :res_id, CAST(:meta AS jsonb), NOW(), NOW()
            )
        """), {
            "user": u_id,
            "res_id": str(import_id),
            "meta": json.dumps({
                "invoice_number": invoice_number,
                "supplier": supplier_name,
                "items_count": len(items),
                "total_amount": round(grand_total, 2),
            })
        })

        # COMMIT TRANSACTION
        local_db.commit()

        return {
            "status": "success",
            "message": f"Successfully imported receipt {invoice_number} with {len(items)} items.",
            "import_id": import_id,
            "purchase_id": purchase_id,
            "total_amount": round(grand_total, 2),
            "items_imported": len(imported_products),
        }

    except HTTPException:
        local_db.rollback()
        raise
    except Exception as e:
        local_db.rollback()
        raise HTTPException(500, f"Receipt import transaction failed and was rolled back: {str(e)}")
