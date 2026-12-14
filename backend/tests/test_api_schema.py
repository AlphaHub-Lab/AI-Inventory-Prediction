from pathlib import Path
import sys

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.main import app


def test_openapi_describes_forecast_monitoring_and_receipt_confirmation():
    schema = app.openapi()

    monitoring = schema["paths"]["/api/models/monitoring"]["get"]
    assert monitoring["tags"] == ["model evaluation"]
    assert {parameter["name"] for parameter in monitoring["parameters"]} >= {
        "days", "min_samples", "max_wape_pct",
    }
    assert "/api/receipts/{import_id}/confirm" in schema["paths"]
