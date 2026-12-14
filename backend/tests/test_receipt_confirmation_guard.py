from pathlib import Path
import sys

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.services.receipt_service import execute_atomic_receipt_confirmation
from app.routers.receipts_router import ReceiptConfirmPayload, ReceiptItemUpdate


class _Result:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row


class _Session:
    def __init__(self, row):
        self.row = row
        self.statement = None
        self.rolled_back = False

    def execute(self, statement, _params):
        self.statement = str(statement)
        return _Result(self.row)

    def rollback(self):
        self.rolled_back = True


@pytest.mark.parametrize(
    ("row", "status_code", "detail"),
    [
        (None, 404, "Receipt import not found."),
        (("imported",), 409, "Receipt is not awaiting review and cannot be imported again."),
    ],
)
def test_receipt_confirmation_rejects_missing_or_already_imported_records(row, status_code, detail):
    db = _Session(row)

    with pytest.raises(HTTPException) as exc_info:
        execute_atomic_receipt_confirmation(17, "owner@example.test", {}, db)

    assert exc_info.value.status_code == status_code
    assert exc_info.value.detail == detail
    assert "FOR UPDATE" in db.statement
    assert db.rolled_back


def test_receipt_confirmation_schema_requires_document_date_quantity_and_cost():
    with pytest.raises(ValidationError):
        ReceiptConfirmPayload(
            supplier_name="Verified Supplier",
            invoice_number="INV-42",
            items=[{"raw_product_name": "Rice"}],
        )


@pytest.mark.parametrize(
    ("item", "detail"),
    [
        ({"raw_product_name": "Rice", "quantity": 1, "purchase_price": 12}, "selling price"),
        ({"raw_product_name": "Rice", "quantity": 0, "purchase_price": 12, "selling_price": 20}, "quantity and unit cost"),
    ],
)
def test_receipt_confirmation_rejects_missing_values_before_writing(item, detail):
    db = _Session(("review_required",))
    payload = {
        "supplier_name": "Verified Supplier",
        "invoice_number": "INV-42",
        "invoice_date": "2026-12-12",
        "items": [item],
    }

    with pytest.raises(HTTPException) as exc_info:
        execute_atomic_receipt_confirmation(17, "owner@example.test", payload, db)

    assert exc_info.value.status_code == 422
    assert detail.lower() in exc_info.value.detail.lower()
    assert db.rolled_back


def test_existing_local_catalog_item_does_not_require_new_selling_price():
    item = ReceiptItemUpdate(
        raw_product_name="Rice", matched_product_id=4, quantity=1,
        purchase_price=12, gst_percentage=None,
    )

    assert item.selling_price is None
