from io import BytesIO
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, UploadFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import receipt_service
from app.services.receipt_service import parse_receipt_text_or_vision, validate_receipt_file


@pytest.mark.parametrize("business_type", ["grocery", "medical", "restaurant", "stationery", "dairy"])
def test_unreadable_receipt_never_invents_business_sample_items(business_type):
    parsed = parse_receipt_text_or_vision("", "unreadable.txt", business_type)

    assert parsed["items"] == []
    assert parsed["supplier_name"] is None
    assert parsed["invoice_number"] is None
    assert parsed["invoice_date"] is None
    assert parsed["subtotal"] == 0
    assert parsed["gst_amount"] == 0
    assert parsed["grand_total"] == 0


def test_text_invoice_parser_returns_values_found_in_the_document():
    parsed = parse_receipt_text_or_vision(
        "Fresh Market Supplies\nInvoice: FM-2048\nDate: 12/11/2026\nRice Bag 2 kg 100 120 5%",
        "invoice.txt",
        "grocery",
    )

    assert parsed["supplier_name"] == "Fresh Market Supplies"
    assert parsed["invoice_number"] == "FM-2048"
    assert parsed["invoice_date"] == "2026-11-12"
    assert parsed["items"] == [
        {
            "raw_product_name": "Rice Bag",
            "quantity": 2.0,
            "unit": "unit",
            "barcode": None,
            "serial_number": None,
            "purchase_price": 100.0,
            "mrp": 120.0,
            "gst_percentage": 5.0,
            "batch_number": None,
            "expiry_date": None,
        }
    ]
    assert parsed["subtotal"] == 200
    assert parsed["gst_amount"] == 10
    assert parsed["grand_total"] == 210


def test_structured_invoice_parsers_leave_missing_receipt_values_unset():
    csv_bytes = b"Product Name,Quantity,Purchase Price,MRP,GST\nRice Bag,,,,"
    csv_parsed = parse_receipt_text_or_vision("", "invoice.csv", "grocery", file_bytes=csv_bytes)
    assert csv_parsed["supplier_name"] is None
    assert csv_parsed["invoice_number"] is None
    assert csv_parsed["invoice_date"] is None
    assert csv_parsed["items"][0]["quantity"] == 0
    assert csv_parsed["items"][0]["mrp"] is None
    assert csv_parsed["items"][0]["gst_percentage"] is None
    assert csv_parsed["items"][0]["batch_number"] is None

    json_bytes = b'{"items":[{"product_name":"Rice Bag","purchase_price":40}]}'
    json_parsed = parse_receipt_text_or_vision("", "invoice.json", "grocery", file_bytes=json_bytes)
    assert json_parsed["supplier_name"] is None
    assert json_parsed["invoice_number"] is None
    assert json_parsed["invoice_date"] is None
    assert json_parsed["items"][0]["quantity"] == 0
    assert json_parsed["items"][0]["mrp"] is None
    assert json_parsed["items"][0]["gst_percentage"] is None
    assert json_parsed["items"][0]["batch_number"] is None


@pytest.mark.parametrize(
    ("filename", "mime", "content", "expected_ext"),
    [
        ("invoice.txt", "text/plain", b"Invoice: 42", ".txt"),
        ("invoice.pdf", "application/pdf", b"%PDF-1.7 test", ".pdf"),
        ("photo.jpg", "image/jpeg", b"\xff\xd8\xfftest", ".jpg"),
    ],
)
def test_receipt_file_validation_accepts_supported_valid_file_headers(filename, mime, content, expected_ext):
    file = UploadFile(filename=filename, file=BytesIO(content), headers={"content-type": mime})

    assert validate_receipt_file(file, content) == expected_ext


def test_receipt_file_validation_rejects_extension_magic_byte_mismatch():
    file = UploadFile(filename="invoice.pdf", file=BytesIO(b"not a pdf"), headers={"content-type": "application/pdf"})

    with pytest.raises(HTTPException, match="Corrupt or invalid PDF"):
        validate_receipt_file(file, b"not a pdf")


def test_image_ocr_returns_text_from_local_engine(monkeypatch):
    class FakeTesseract:
        @staticmethod
        def image_to_string(image, **kwargs):
            assert image.mode == "RGB"
            assert kwargs["lang"] == "eng"
            assert kwargs["timeout"] == 30
            return "Fresh Market\nInvoice: FM-8"

    from PIL import Image
    image = Image.new("RGB", (100, 40), "white")
    image_bytes = BytesIO()
    image.save(image_bytes, format="PNG")
    monkeypatch.setattr(receipt_service, "pytesseract", FakeTesseract)

    assert receipt_service.extract_text_from_image(image_bytes.getvalue()) == "Fresh Market\nInvoice: FM-8"


def test_image_ocr_reports_missing_engine(monkeypatch):
    from PIL import Image
    image = Image.new("RGB", (5, 5), "white")
    image_bytes = BytesIO()
    image.save(image_bytes, format="PNG")
    monkeypatch.setattr(receipt_service, "pytesseract", None)

    with pytest.raises(HTTPException) as error:
        receipt_service.extract_text_from_image(image_bytes.getvalue())
    assert error.value.status_code == 503
    assert "Tesseract OCR engine" in error.value.detail


def test_image_ocr_does_not_accept_empty_output(monkeypatch):
    class FakeTesseract:
        @staticmethod
        def image_to_string(image, **kwargs):
            return "  \n"

    from PIL import Image
    image = Image.new("RGB", (5, 5), "white")
    image_bytes = BytesIO()
    image.save(image_bytes, format="PNG")
    monkeypatch.setattr(receipt_service, "pytesseract", FakeTesseract)

    with pytest.raises(HTTPException) as error:
        receipt_service.extract_text_from_image(image_bytes.getvalue())
    assert error.value.status_code == 422
    assert "no readable text" in error.value.detail


def test_pdf_ocr_preserves_selectable_text_and_ocr_scanned_pages(monkeypatch):
    class FakePage:
        def __init__(self, text):
            self.text = text

        def extract_text(self):
            return self.text

    class FakePdfiumDocument:
        def __init__(self, data):
            from PIL import Image
            rendered_page = lambda: SimpleNamespace(render=lambda scale: SimpleNamespace(to_pil=lambda: Image.new("RGB", (3, 3), "white")))
            self.pages = [rendered_page(), rendered_page()]
            self.closed = False

        def __getitem__(self, index):
            return self.pages[index]

        def close(self):
            self.closed = True

    document = FakePdfiumDocument(b"pdf")
    monkeypatch.setattr(receipt_service.pypdf, "PdfReader", lambda _: SimpleNamespace(pages=[FakePage("Selectable invoice"), FakePage("")]))
    monkeypatch.setattr(receipt_service, "pdfium", SimpleNamespace(PdfDocument=lambda _: document))
    monkeypatch.setattr(receipt_service, "extract_text_from_image", lambda _: "Scanned item text")

    assert receipt_service.extract_text_from_pdf_with_ocr(b"pdf") == "Selectable invoice\nScanned item text"
    assert document.closed
