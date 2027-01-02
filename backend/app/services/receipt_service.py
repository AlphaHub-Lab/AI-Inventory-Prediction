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
import logging
import math
import os
import re
import csv
import json
import zipfile
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional, Tuple
from fastapi import HTTPException, UploadFile
from sqlalchemy import text
from sqlalchemy.orm import Session
import pypdf
from PIL import Image, ImageOps, UnidentifiedImageError

logger = logging.getLogger(__name__)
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
try:
    import xlrd
except ImportError:
    xlrd = None

ALLOWED_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".webp", ".pdf",
    ".csv", ".xlsx", ".xls", ".txt", ".json"
}
ALLOWED_MIME_TYPES = {
    "image/jpeg",
    "image/jpg",
    "image/pjpeg",
    "image/png",
    "image/x-png",
    "image/webp",
    "application/pdf",
    "application/x-pdf",
    "application/acrobat",
    "text/pdf",
    "text/x-pdf",
    "text/csv",
    "text/x-csv",
    "application/csv",
    "application/x-csv",
    "text/comma-separated-values",
    "text/tab-separated-values",
    "text/plain",
    "application/json",
    "text/json",
    "application/vnd.ms-excel",
    "application/msexcel",
    "application/x-msexcel",
    "application/x-ms-excel",
    "application/x-excel",
    "application/x-dos_ms_excel",
    "application/xls",
    "application/x-xls",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/zip",
    "application/x-zip-compressed",
    "application/octet-stream",
    "",
}
MAX_FILE_SIZE = 15 * 1024 * 1024 # 15 MB
UPLOAD_CHUNK_SIZE = 1024 * 1024 # 1 MB
MAX_OCR_PIXELS = 40_000_000
MAX_OCR_PDF_PAGES = 10
MAX_TABULAR_ROWS = 5_000
MAX_EXCEL_COLS = 100
MAX_EXCEL_CELLS = 100_000
MAX_XLSX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
MAX_XLSX_ZIP_ENTRIES = 500
MAX_TXT_CHARS = 500_000
_TWO_DP = Decimal("0.01")


async def read_upload_limited(file: UploadFile, max_bytes: int = MAX_FILE_SIZE) -> bytes:
    """Read an UploadFile incrementally and abort immediately if it exceeds max_bytes."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(UPLOAD_CHUNK_SIZE)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(413, f"File size exceeds {max_bytes // (1024 * 1024)} MB limit.")
        chunks.append(chunk)
    return b"".join(chunks)


def _parse_date_safe(value: Any) -> Optional[date]:
    """Parse common invoice/expiry date formats safely without crashing."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not value:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    candidate = raw[:10].replace("/", "-").replace(".", "-")
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d-%m-%y", "%m-%Y"):
        try:
            return datetime.strptime(candidate, fmt).date()
        except ValueError:
            continue
    return None


def _to_finite_decimal(value: Any, label: str) -> Decimal:
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise HTTPException(422, f"Invalid numeric value for {label}.") from exc
    if not dec.is_finite():
        raise HTTPException(422, f"Value for {label} must be finite.")
    return dec


def _parse_float_safe(val: Any, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    cleaned = re.sub(r"[^0-9.]", "", str(val))
    if not cleaned:
        return default
    try:
        num = float(cleaned)
        return num if math.isfinite(num) else default
    except ValueError:
        return default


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
        logger.warning("Tesseract OCR failed: %s", exc)
        raise HTTPException(422, "OCR could not process this image.") from exc
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise HTTPException(400, "The uploaded image could not be safely decoded.") from exc
    if not text.strip():
        raise HTTPException(422, "OCR found no readable text. Use a clearer image or enter receipt details manually.")
    return text


def extract_text_from_pdf_with_ocr(file_bytes: bytes) -> str:
    """Extract selectable PDF text via pypdf first, and OCR image-only pages only when needed."""
    document = None
    try:
        reader = pypdf.PdfReader(io.BytesIO(file_bytes))
        if len(reader.pages) > MAX_OCR_PDF_PAGES:
            raise HTTPException(413, f"PDF exceeds the {MAX_OCR_PDF_PAGES}-page OCR limit.")
        page_texts: list[str] = []
        ocr_missing_error: HTTPException | None = None
        for index, page in enumerate(reader.pages):
            extracted = ""
            try:
                extracted = page.extract_text() or ""
            except Exception as page_exc:
                logger.debug("pypdf failed on page %d: %s", index, page_exc)
            if not extracted.strip():
                if pdfium is None:
                    ocr_missing_error = HTTPException(
                        503,
                        "This PDF contains scanned image pages and requires pypdfium2 + Tesseract OCR. "
                        "Use a text-based PDF, upload PNG/JPG, or enter receipt details manually.",
                    )
                    continue
                if document is None:
                    document = pdfium.PdfDocument(file_bytes)
                image = document[index].render(scale=2).to_pil()
                try:
                    extracted = extract_text_from_image(_image_to_png(image))
                except HTTPException as ocr_exc:
                    if ocr_exc.status_code == 503:
                        ocr_missing_error = ocr_exc
                        continue
                    raise
            if extracted.strip():
                page_texts.append(extracted)
        combined = "\n".join(page_texts)
        if not combined.strip() and ocr_missing_error is not None:
            raise ocr_missing_error
        return combined
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("PDF text extraction/OCR failed: %s", exc)
        raise HTTPException(422, "PDF text extraction or OCR failed.") from exc
    finally:
        if document is not None:
            try:
                document.close()
            except Exception:
                pass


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
    "xls": b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",
}


def validate_receipt_file(file: UploadFile, file_bytes: bytes) -> str:
    """Validate file extension, MIME type, size, and magic bytes."""
    if len(file_bytes) > MAX_FILE_SIZE:
        raise HTTPException(413, "File size exceeds 15 MB limit.")

    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(400, f"Unsupported file extension '{ext}'. Allowed: CSV, XLSX, XLS, TXT, JSON, PDF, JPG, PNG, WEBP.")

    raw_mime = (file.content_type or "").split(";", 1)[0].strip().lower()
    if raw_mime not in ALLOWED_MIME_TYPES:
        # Allow text/spreadsheet/pdf MIME variants sent by browsers and mobile OS pickers.
        if not (
            raw_mime.startswith("text/")
            or raw_mime.startswith("image/")
            or "spreadsheet" in raw_mime
            or "excel" in raw_mime
            or "pdf" in raw_mime
            or "csv" in raw_mime
            or "json" in raw_mime
        ):
            raise HTTPException(400, f"Unsupported MIME type '{raw_mime}'.")

    # Check magic bytes for binary files (PDF spec permits header anywhere in first 1024 bytes).
    if ext == ".pdf" and b"%PDF" not in file_bytes[:1024]:
        raise HTTPException(400, "Corrupt or invalid PDF file header.")
    elif ext in {".jpg", ".jpeg"} and not file_bytes.startswith(MAGIC_BYTES["jpg"]):
        raise HTTPException(400, "Corrupt or invalid JPEG image header.")
    elif ext == ".png" and not file_bytes.startswith(MAGIC_BYTES["png"]):
        raise HTTPException(400, "Corrupt or invalid PNG image header.")
    elif ext == ".webp" and not (file_bytes.startswith(b"RIFF") and b"WEBP" in file_bytes[:16]):
        raise HTTPException(400, "Corrupt or invalid WEBP image header.")
    elif ext == ".xlsx" and not (file_bytes.startswith(MAGIC_BYTES["xlsx"]) or file_bytes.startswith(b"PK\x05\x06")):
        raise HTTPException(400, "Corrupt or invalid Excel (XLSX) file header.")
    elif ext == ".xls":
        # Real OLE2 BIFF8 .xls, zipped .xlsx renamed .xls, or text/CSV/TSV/HTML table exported as .xls.
        head = file_bytes.lstrip()[:64].lower()
        looks_like_text_export = (
            head.startswith((b"<html", b"<!doctype", b"<table", b"<?xml", b"\xef\xbb\xbf"))
            or b"\x00" not in file_bytes[:2048]
        )
        if not (
            file_bytes.startswith(MAGIC_BYTES["xls"])
            or file_bytes.startswith(MAGIC_BYTES["xlsx"])
            or looks_like_text_export
        ):
            raise HTTPException(400, "Corrupt or invalid Excel (XLS) file header.")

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
            dec = Decimal(s)
            if dec.is_finite() and dec == dec.to_integral_value():
                s = f"{int(dec)}"
        except (InvalidOperation, ValueError):
            pass
    return s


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


def _decode_text_safe(file_bytes: bytes, label: str) -> str:
    try:
        return file_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        for enc in ("cp1252", "latin-1"):
            try:
                return file_bytes.decode(enc)
            except UnicodeDecodeError:
                continue
    raise HTTPException(400, f"Could not decode {label} file as valid text.")


def parse_csv_wholesaler(file_bytes: bytes) -> Dict[str, Any]:
    """Universal CSV parser for wholesaler reorder lists and invoices."""
    text_content = _decode_text_safe(file_bytes, "CSV")
    if "\x00" in text_content:
        raise HTTPException(400, "CSV file appears to contain binary data.")

    sample_lines = []
    for line in io.StringIO(text_content):
        if line.strip():
            sample_lines.append(line)
            if len(sample_lines) >= 5:
                break
    if not sample_lines:
        return {"supplier_name": None, "invoice_number": None, "invoice_date": None, "items": [], "subtotal": 0, "gst_amount": 0, "grand_total": 0}

    first_few = "\n".join(sample_lines)
    delimiter = ","
    if "\t" in first_few and first_few.count("\t") > first_few.count(","):
        delimiter = "\t"
    elif ";" in first_few and first_few.count(";") > first_few.count(","):
        delimiter = ";"

    reader = csv.reader(io.StringIO(text_content), delimiter=delimiter)
    all_rows = []
    try:
        for r in reader:
            if any(field.strip() for field in r):
                if len(all_rows) >= MAX_TABULAR_ROWS:
                    raise HTTPException(413, f"CSV exceeds the maximum limit of {MAX_TABULAR_ROWS} non-empty rows.")
                all_rows.append(r)
    except csv.Error as exc:
        logger.warning("CSV parsing failed: %s", exc)
        raise HTTPException(400, "CSV file is malformed and could not be parsed.") from exc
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

        qty = _parse_float_safe(r[qty_col], 0.0) if qty_col is not None and len(r) > qty_col else 0.0
        price = _parse_float_safe(r[price_col], 0.0) if price_col is not None and len(r) > price_col else 0.0
        mrp = _parse_float_safe(r[mrp_col]) if mrp_col is not None and len(r) > mrp_col and r[mrp_col].strip() else None
        gst = _parse_float_safe(r[gst_col]) if gst_col is not None and len(r) > gst_col and r[gst_col].strip() else None
        barcode = clean_str_code(r[barcode_col]) if barcode_col is not None and len(r) > barcode_col else None
        serial_no = clean_str_code(r[serial_col]) if serial_col is not None and len(r) > serial_col else None
        exp_date = r[exp_col].strip() if exp_col is not None and len(r) > exp_col and r[exp_col].strip() else None

        if exp_date:
            parsed_exp = _parse_date_safe(exp_date)
            if parsed_exp:
                exp_date = parsed_exp.isoformat()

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


def _check_xlsx_zip_bounds(file_bytes: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_XLSX_ZIP_ENTRIES:
                raise HTTPException(413, "Excel archive contains too many entries.")
            total_uncompressed = sum(info.file_size for info in infos)
            if total_uncompressed > MAX_XLSX_UNCOMPRESSED_BYTES:
                raise HTTPException(413, "Excel file uncompressed size exceeds safety limit.")
    except HTTPException:
        raise
    except zipfile.BadZipFile as exc:
        raise HTTPException(400, "Corrupt or invalid Excel archive.") from exc


def _parse_xls_rows(file_bytes: bytes) -> List[List[str]]:
    """Parse legacy BIFF8 .xls via xlrd, or HTML/text table exports saved with a .xls extension."""
    if file_bytes.startswith(MAGIC_BYTES["xls"]):
        if xlrd is None:
            raise HTTPException(
                400,
                "Legacy binary .xls support requires xlrd on the server. Re-save as .xlsx or .csv, or install xlrd.",
            )
        try:
            book = xlrd.open_workbook(file_contents=file_bytes)
            sheet = book.sheet_by_index(0)
            if sheet.ncols > MAX_EXCEL_COLS:
                raise HTTPException(413, f"Excel sheet exceeds the maximum limit of {MAX_EXCEL_COLS} columns.")
            if sheet.nrows * sheet.ncols > MAX_EXCEL_CELLS:
                raise HTTPException(413, f"Excel sheet exceeds the maximum limit of {MAX_EXCEL_CELLS} cells.")
            parsed_rows: List[List[str]] = []
            for r_idx in range(sheet.nrows):
                vals: List[str] = []
                for c_idx in range(sheet.ncols):
                    cell = sheet.cell(r_idx, c_idx)
                    if cell.ctype == xlrd.XL_CELL_DATE:
                        try:
                            dt_val = xlrd.xldate_as_datetime(cell.value, book.datemode)
                            vals.append(dt_val.date().isoformat())
                        except Exception:
                            vals.append(str(cell.value).strip())
                    else:
                        vals.append(str(cell.value).strip() if cell.value is not None else "")
                if any(vals):
                    if len(parsed_rows) >= MAX_TABULAR_ROWS:
                        raise HTTPException(413, f"Excel sheet exceeds the maximum limit of {MAX_TABULAR_ROWS} non-empty rows.")
                    parsed_rows.append(vals)
            return parsed_rows
        except HTTPException:
            raise
        except Exception as exc:
            logger.warning("XLS parsing failed: %s", exc)
            raise HTTPException(400, "Legacy .xls file could not be safely parsed.") from exc

    # Handle HTML table exports saved with .xls extension
    decoded = _decode_text_safe(file_bytes, "XLS")
    if re.search(r"<tr[\s>]", decoded, re.IGNORECASE):
        from html import unescape
        tr_matches = re.findall(r"<tr[^>]*>(.*?)</tr>", decoded, re.IGNORECASE | re.DOTALL)
        html_rows: List[List[str]] = []
        for tr in tr_matches:
            cells = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.IGNORECASE | re.DOTALL)
            cleaned = [re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", c))).strip() for c in cells]
            if any(cleaned):
                if len(html_rows) >= MAX_TABULAR_ROWS:
                    raise HTTPException(413, f"Excel sheet exceeds the maximum limit of {MAX_TABULAR_ROWS} non-empty rows.")
                html_rows.append(cleaned)
        return html_rows
    return []


def parse_excel_wholesaler(file_bytes: bytes) -> Dict[str, Any]:
    """Universal Excel (.xlsx/.xls) parser for wholesaler delivery sheets."""
    rows: List[List[str]] = []
    if file_bytes.startswith(MAGIC_BYTES["xls"]) or not file_bytes.startswith(MAGIC_BYTES["xlsx"]):
        rows = _parse_xls_rows(file_bytes)
        if not rows and not file_bytes.startswith(MAGIC_BYTES["xls"]):
            # Fall back to CSV/TSV text parsing for plain-text files saved as .xls
            return parse_csv_wholesaler(file_bytes)
    else:
        if not openpyxl:
            raise HTTPException(500, "openpyxl is required to parse Excel files.")
        _check_xlsx_zip_bounds(file_bytes)
        wb = None
        try:
            wb = openpyxl.load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
            sheet = wb.active
            if sheet is None:
                return {"supplier_name": None, "invoice_number": None, "invoice_date": None, "items": [], "subtotal": 0, "gst_amount": 0, "grand_total": 0}
            cell_count = 0
            for row in sheet.iter_rows(values_only=True):
                if len(row) > MAX_EXCEL_COLS:
                    raise HTTPException(413, f"Excel sheet exceeds the maximum limit of {MAX_EXCEL_COLS} columns.")
                cell_count += len(row)
                if cell_count > MAX_EXCEL_CELLS:
                    raise HTTPException(413, f"Excel sheet exceeds the maximum limit of {MAX_EXCEL_CELLS} cells.")
                if any(v is not None and str(v).strip() for v in row):
                    if len(rows) >= MAX_TABULAR_ROWS:
                        raise HTTPException(413, f"Excel sheet exceeds the maximum limit of {MAX_TABULAR_ROWS} non-empty rows.")
                    rows.append([str(v).strip() if v is not None else "" for v in row])
        except HTTPException:
            raise
        except Exception as exc:
            logger.warning("Excel parsing failed: %s", exc)
            raise HTTPException(400, "Excel file could not be safely parsed.") from exc
        finally:
            if wb is not None:
                try:
                    wb.close()
                except Exception:
                    pass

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

        qty = _parse_float_safe(r[qty_col], 0.0) if qty_col is not None and len(r) > qty_col else 0.0
        price = _parse_float_safe(r[price_col], 0.0) if price_col is not None and len(r) > price_col else 0.0
        mrp = _parse_float_safe(r[mrp_col]) if mrp_col is not None and len(r) > mrp_col and r[mrp_col].strip() else None
        gst = _parse_float_safe(r[gst_col]) if gst_col is not None and len(r) > gst_col and r[gst_col].strip() else None
        barcode = clean_str_code(r[barcode_col]) if barcode_col is not None and len(r) > barcode_col else None
        serial_no = clean_str_code(r[serial_col]) if serial_col is not None and len(r) > serial_col else None
        exp_date = r[exp_col].strip() if exp_col is not None and len(r) > exp_col and r[exp_col].strip() else None
        if exp_date:
            parsed_exp = _parse_date_safe(exp_date)
            if parsed_exp:
                exp_date = parsed_exp.isoformat()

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
    text_content = _decode_text_safe(file_bytes, "JSON")
    try:
        parsed = json.loads(text_content)
    except json.JSONDecodeError as exc:
        raise HTTPException(400, "Invalid JSON payload.") from exc
    if isinstance(parsed, list):
        raw_items = parsed
    elif isinstance(parsed, dict):
        raw_items = parsed.get("items", parsed.get("products", []))
    else:
        raise HTTPException(400, "JSON must be an array of items or an object containing 'items'.")
    if not isinstance(raw_items, list):
        raise HTTPException(400, "JSON 'items' field must be an array.")
    if len(raw_items) > MAX_TABULAR_ROWS:
        raise HTTPException(413, f"JSON exceeds the maximum limit of {MAX_TABULAR_ROWS} items.")
    items = []
    for it in raw_items:
        if not isinstance(it, dict):
            continue
        pname = it.get("product_name") or it.get("name") or it.get("raw_product_name")
        if not pname or not str(pname).strip():
            continue
        qty = _parse_float_safe(it.get("quantity") if it.get("quantity") is not None else it.get("qty"), 0.0)
        cost = _parse_float_safe(it.get("purchase_price") or it.get("price") or it.get("cost"), 0.0)
        barcode = clean_str_code(it.get("barcode") or it.get("upc") or it.get("ean"))
        serial = clean_str_code(it.get("serial_number") or it.get("serial_no") or it.get("sn") or it.get("batch_number"))
        exp = it.get("expiry_date") or it.get("expiry")
        mrp = _parse_float_safe(it.get("mrp")) if it.get("mrp") not in (None, "") else None
        gst_pct = _parse_float_safe(it.get("gst_percentage")) if it.get("gst_percentage") not in (None, "") else None
        items.append({
            "raw_product_name": str(pname).strip(),
            "quantity": qty,
            "unit": str(it.get("unit") or "unit").strip() or "unit",
            "barcode": barcode,
            "serial_number": serial,
            "batch_number": serial,
            "purchase_price": cost,
            "mrp": mrp,
            "gst_percentage": gst_pct,
            "expiry_date": str(exp).strip() if exp else None,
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
            raw_text = _decode_text_safe(file_bytes, "TXT")
            if len(raw_text) > MAX_TXT_CHARS:
                raise HTTPException(413, f"Text file exceeds the maximum limit of {MAX_TXT_CHARS} characters.")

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

    lines = [line.strip() for line in raw_text.splitlines()[:MAX_TABULAR_ROWS] if line.strip()]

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
    # Line item parsing heuristics with Barcode, Serial Number, comma-formatted prices, and pipe/tab rows
    extracted_items = []
    for line in lines:
        normalized_line = re.sub(r"[|\t]+", "  ", line)
        m = re.search(
            r'^(.*?)\s+(\d+(?:,\d{3})*(?:\.\d+)?)\s+(?:(?:pcs|units?|kg|gm|g|ml|l|ltrs?|pkts?|packs?|box(?:es)?|strips?|btl)\s+)?(?:Rs\.?|INR|₹)?\s*(\d+(?:,\d{3})*(?:\.\d+)?)\s*(?:(?:Rs\.?|INR|₹)?\s*(\d+(?:,\d{3})*(?:\.\d+)?))?',
            normalized_line,
            re.IGNORECASE,
        )
        if m:
            item_name = m.group(1).strip(" -|:\t")
            if re.search(r'total|subtotal|discount|tax|gst|balance|cash|change|amount|price|qty|item|invoice|bill|date|phone|mobile|customer|thank', item_name, re.IGNORECASE) and len(item_name) < 20:
                continue
            if len(item_name) < 2:
                continue

            try:
                qty = float(m.group(2).replace(",", ""))
                price = float(m.group(3).replace(",", ""))
                mrp = float(m.group(4).replace(",", "")) if m.group(4) else None
                if not math.isfinite(qty) or not math.isfinite(price) or (mrp is not None and not math.isfinite(mrp)):
                    continue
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
            gst_pct = float(gst_m.group(1)) if gst_m else None
            if gst_pct is not None and (not math.isfinite(gst_pct) or gst_pct < 0 or gst_pct > 100):
                gst_pct = None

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
    gst = sum(i["quantity"] * i["purchase_price"] * (float(i["gst_percentage"] or 0) / 100.0) for i in extracted_items)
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
            "gst": item.get("gst_percentage"),
            "batch": str(item.get("batch_number"))[:80] if item.get("batch_number") else None,
            "exp": _parse_date_safe(item.get("expiry_date")),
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

        validated_items: list[dict[str, Any]] = []
        subtotal_dec = Decimal("0")
        gst_total_dec = Decimal("0")
        for item in items:
            qty_dec = _to_finite_decimal(item.get("quantity"), "quantity")
            cost_dec = _to_finite_decimal(item.get("purchase_price"), "purchase_price")
            if qty_dec <= 0 or cost_dec <= 0:
                raise HTTPException(422, "Every receipt line needs a verified quantity and unit cost greater than zero.")
            selling_dec: Optional[Decimal] = None
            if not item.get("matched_product_id"):
                if item.get("selling_price") in (None, ""):
                    raise HTTPException(422, "Enter a verified selling price for every new local catalog item.")
                selling_dec = _to_finite_decimal(item.get("selling_price"), "selling price")
                if selling_dec <= 0:
                    raise HTTPException(422, "Enter a verified selling price for every new local catalog item.")
            mrp_dec: Optional[Decimal] = None
            if item.get("mrp") is not None and item.get("mrp") != "":
                mrp_dec = _to_finite_decimal(item.get("mrp"), "mrp")
                if mrp_dec < 0:
                    raise HTTPException(422, "MRP must be zero or greater.")
            gst_dec: Optional[Decimal] = None
            if item.get("gst_percentage") is not None and item.get("gst_percentage") != "":
                gst_dec = _to_finite_decimal(item.get("gst_percentage"), "gst_percentage")
                if gst_dec < 0 or gst_dec > 100:
                    raise HTTPException(422, "GST percentage must be between 0 and 100.")
            line_sub = qty_dec * cost_dec
            subtotal_dec += line_sub
            gst_total_dec += line_sub * ((gst_dec if gst_dec is not None else Decimal("0")) / Decimal("100"))
            validated_items.append({
                "raw": item,
                "qty": qty_dec,
                "cost": cost_dec,
                "selling": selling_dec,
                "mrp": mrp_dec,
                "gst": gst_dec,
                "line_total": line_sub.quantize(_TWO_DP, rounding=ROUND_HALF_UP),
            })

        subtotal_q = subtotal_dec.quantize(_TWO_DP, rounding=ROUND_HALF_UP)
        gst_total_q = gst_total_dec.quantize(_TWO_DP, rounding=ROUND_HALF_UP)
        grand_total_q = (subtotal_dec + gst_total_dec).quantize(_TWO_DP, rounding=ROUND_HALF_UP)

        # 1. Create or update supplier
        sup_res = local_db.execute(
            text("SELECT id FROM suppliers WHERE name = :name"),
            {"name": supplier_name[:150]}
        ).fetchone()
        if sup_res:
            supplier_id = sup_res[0]
        else:
            ins = local_db.execute(text("""
            INSERT INTO suppliers (name, gstin, lead_time_days, minimum_order_quantity, reliability_score, created_at)
                VALUES (:name, :gstin, 3, 1, 0.90, NOW())
                RETURNING id
            """), {"name": supplier_name[:150], "gstin": (confirmation_payload.get("supplier_gstin") or None)})
            supplier_id = ins.fetchone()[0]

        # Guard against duplicate supplier invoice replay inside transaction
        dup_inv = local_db.execute(text("""
            SELECT id FROM purchases
            WHERE supplier_id = :sup_id AND invoice_number = :inv_num
            LIMIT 1
        """), {"sup_id": supplier_id, "inv_num": invoice_number[:100]}).fetchone()
        if dup_inv:
            raise HTTPException(409, "This supplier invoice has already been imported.")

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
            "inv_num": invoice_number[:100],
            "p_date": invoice_date,
            "sub": float(subtotal_q),
            "gst": float(gst_total_q),
            "tot": float(grand_total_q),
        })
        purchase_id = pur_res.fetchone()[0]

        imported_products = []

        # 2 & 4 & 5 & 6. Process each line item
        for entry in validated_items:
            item = entry["raw"]
            raw_name = (item.get("raw_product_name") or "Unknown Product").strip()[:255]
            qty_dec = entry["qty"]
            cost_dec = entry["cost"]
            mrp_dec = entry["mrp"]
            gst_dec = entry["gst"]
            selling_dec = entry["selling"]
            line_total_q = entry["line_total"]
            qty = float(qty_dec)
            cost = float(cost_dec)
            mrp = float(mrp_dec) if mrp_dec is not None else None
            gst_pct = float(gst_dec) if gst_dec is not None else None
            item_serial = (item.get("serial_number") or "").strip()[:100] or None
            item_barcode = (item.get("barcode") or "").strip()[:100] or None
            batch_no = (str(item.get("batch_number") or item_serial or "").strip()[:80]) or None
            exp_date = _parse_date_safe(item.get("expiry_date"))
            matched_id = item.get("matched_product_id")
            master_id = item.get("master_product_id")

            product_id = None
            prev_stock = 0.0

            if matched_id:
                # Lock and update existing product
                p_row = local_db.execute(
                    text("SELECT id, current_stock FROM products WHERE id = :id FOR UPDATE"),
                    {"id": matched_id}
                ).fetchone()
                if not p_row:
                    raise HTTPException(422, f"Matched product {matched_id} was not found in local catalog.")
                product_id = p_row[0]
                prev_stock_dec = Decimal(str(p_row[1] or 0))
                prev_stock = float(prev_stock_dec)
                new_stock = float(prev_stock_dec + qty_dec)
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
                    "name": raw_name[:180],
                    "stock": qty,
                    "selling": float(selling_dec),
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
                "exp": exp_date,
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
                "new": new_stock,
                "ref": invoice_number[:100],
                "user": user_email,
                "note": f"Wholesaler Reorder Import INV-{invoice_number} | S/N: {item_serial or '-'} | Barcode: {item_barcode or '-'}"[:500]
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
                "name": raw_name[:180],
                "qty": qty,
                "unit": str(item.get("unit") or "unit")[:30],
                "price": cost,
                "mrp": mrp,
                "gst": gst_pct,
                "tot": float(line_total_q),
                "batch": batch_no,
                "exp": exp_date,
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
            "sub": float(subtotal_q),
            "gst": float(gst_total_q),
            "tot": float(grand_total_q),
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
                "invoice_number": invoice_number[:100],
                "supplier": supplier_name[:150],
                "items_count": len(validated_items),
                "total_amount": float(grand_total_q),
            })
        })

        # COMMIT TRANSACTION
        local_db.commit()

        return {
            "status": "success",
            "message": f"Successfully imported receipt {invoice_number} with {len(validated_items)} items.",
            "import_id": import_id,
            "purchase_id": purchase_id,
            "total_amount": float(grand_total_q),
            "items_imported": len(imported_products),
        }

    except HTTPException:
        local_db.rollback()
        raise
    except Exception:
        local_db.rollback()
        logger.exception("Receipt import transaction failed for import_id=%s", import_id)
        raise HTTPException(500, "Receipt import transaction failed and was rolled back.")
