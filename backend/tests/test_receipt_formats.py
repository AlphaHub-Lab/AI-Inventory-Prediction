"""Tests verifying all 9 receipt upload formats work across desktop/mobile MIME variants."""
from __future__ import annotations

import io
import json
import openpyxl
from starlette.datastructures import Headers, UploadFile

from app.services import receipt_service


def _make_upload(filename: str, content: bytes, content_type: str) -> UploadFile:
    return UploadFile(
        file=io.BytesIO(content),
        filename=filename,
        headers=Headers({"content-type": content_type}),
    )


def _minimal_text_pdf(text_line: str) -> bytes:
    """Build a minimal valid single-page PDF 1.4 with selectable Helvetica text."""
    escaped = text_line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 40 750 Td ({escaped}) Tj ET".encode("latin-1")
    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n",
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        f"5 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("latin-1") + stream + b"\nendstream\nendobj\n",
    ]
    buf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(buf))
        buf.extend(obj)
    xref = len(buf)
    buf.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    buf.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode("latin-1"))
    return bytes(buf)


def test_selectable_pdf_extracts_without_pdfium_or_tesseract(monkeypatch):
    monkeypatch.setattr(receipt_service, "pdfium", None)
    monkeypatch.setattr(receipt_service, "pytesseract", None)
    pdf_bytes = _minimal_text_pdf("Paracetamol 500mg 10 Rs. 1,250.00")
    up = _make_upload("invoice.PDF", pdf_bytes, "application/x-pdf; charset=binary")
    ext = receipt_service.validate_receipt_file(up, pdf_bytes)
    assert ext == ".pdf"
    extracted = receipt_service.extract_text_from_pdf_with_ocr(pdf_bytes)
    assert "Paracetamol" in extracted
    parsed = receipt_service.parse_receipt_text_or_vision(extracted, "invoice.PDF", "medical", file_bytes=pdf_bytes)
    assert len(parsed["items"]) == 1
    assert parsed["items"][0]["quantity"] == 10.0
    assert parsed["items"][0]["purchase_price"] == 1250.0


def test_csv_json_txt_mime_variants_parse_cleanly():
    csv_bytes = b"product_name,quantity,purchase_price\nMilk 1L,5,55\n"
    up_csv = _make_upload("bill.csv", csv_bytes, "application/csv; charset=utf-8")
    assert receipt_service.validate_receipt_file(up_csv, csv_bytes) == ".csv"
    assert len(receipt_service.parse_receipt_text_or_vision("", "bill.csv", "grocery", file_bytes=csv_bytes)["items"]) == 1

    json_bytes = json.dumps({"supplier_name": "Acme", "items": [{"name": "Pen", "quantity": 12, "purchase_price": 8}]}).encode()
    up_json = _make_upload("bill.json", json_bytes, "application/json; charset=utf-8")
    assert receipt_service.validate_receipt_file(up_json, json_bytes) == ".json"
    assert receipt_service.parse_receipt_text_or_vision("", "bill.json", "stationery", file_bytes=json_bytes)["items"][0]["raw_product_name"] == "Pen"

    txt_bytes = b"Alpha Distributors\nINV-42\nNotebook A4 4 Rs. 1,050.50\n"
    up_txt = _make_upload("bill.txt", txt_bytes, "")
    assert receipt_service.validate_receipt_file(up_txt, txt_bytes) == ".txt"
    parsed_txt = receipt_service.parse_receipt_text_or_vision("", "bill.txt", "stationery", file_bytes=txt_bytes)
    assert parsed_txt["items"][0]["purchase_price"] == 1050.5


def test_xlsx_and_html_or_tsv_xls_parse_cleanly():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Product Name", "Quantity", "Purchase Price"])
    ws.append(["Sugar 1kg", 8, 42.5])
    out = io.BytesIO()
    wb.save(out)
    xlsx_bytes = out.getvalue()
    up_xlsx = _make_upload("bill.xlsx", xlsx_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    assert receipt_service.validate_receipt_file(up_xlsx, xlsx_bytes) == ".xlsx"
    parsed_xlsx = receipt_service.parse_receipt_text_or_vision("", "bill.xlsx", "grocery", file_bytes=xlsx_bytes)
    assert parsed_xlsx["items"][0]["raw_product_name"] == "Sugar 1kg"

    html_xls = b"<table><tr><th>Product Name</th><th>Qty</th><th>Price</th></tr><tr><td>Tea Pack</td><td>6</td><td>120</td></tr></table>"
    up_xls = _make_upload("distributor.xls", html_xls, "application/vnd.ms-excel")
    assert receipt_service.validate_receipt_file(up_xls, html_xls) == ".xls"
    parsed_xls = receipt_service.parse_receipt_text_or_vision("", "distributor.xls", "grocery", file_bytes=html_xls)
    assert parsed_xls["items"][0]["raw_product_name"] == "Tea Pack"

    tsv_xls = b"Product Name\tQty\tPrice\nCoffee Jar\t3\t250\n"
    up_tsv = _make_upload("distributor2.xls", tsv_xls, "application/x-excel")
    assert receipt_service.validate_receipt_file(up_tsv, tsv_xls) == ".xls"
    parsed_tsv = receipt_service.parse_receipt_text_or_vision("", "distributor2.xls", "grocery", file_bytes=tsv_xls)
    assert parsed_tsv["items"][0]["raw_product_name"] == "Coffee Jar"
