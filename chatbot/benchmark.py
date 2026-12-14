"""Held-out chatbot benchmark runner. The supplied CSV is never used for training."""
import argparse
import asyncio
import csv
import json
import os
from pathlib import Path
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
backend_dir = ROOT / "backend"
sys.path.insert(0, str(backend_dir))

# Automatically detect database file when executed from repository root or backend directory
default_db_file = backend_dir / "inventory.db"
if default_db_file.exists() and "DATABASE_URL" not in os.environ:
    os.environ["DATABASE_URL"] = f"sqlite:///{default_db_file.as_posix()}"

from app.db import SessionLocal  # noqa: E402
from app.services.chatbot import answer, detect_intent  # noqa: E402


def expected_intent(text: str) -> str | None:
    marker = "Expected intent: "
    return text.split(marker, 1)[1].split(".", 1)[0].strip() if marker in text else None


def run(source: Path, output: Path) -> dict:
    db = SessionLocal(); records = []
    try:
        with source.open(encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                question, expected = row["question"], expected_intent(row["answer"])
                started = perf_counter()
                reply, intent, tool_data, citations = asyncio.run(answer(db, question))
                elapsed = (perf_counter() - started) * 1000
                records.append({
                    "question": question,
                    "expected_intent": expected,
                    "intent": intent,
                    "intent_correct": intent == expected,
                    "tool_success": bool(tool_data),
                    "latency_ms": round(elapsed, 2),
                    "has_tool_or_citation_evidence": bool(tool_data or citations),
                    "response": reply
                })
    finally:
        db.close()
    count = len(records) or 1
    summary = {
        "cases": len(records),
        "intent_accuracy": sum(r["intent_correct"] for r in records) / count,
        "tool_call_success_rate": sum(r["tool_success"] for r in records) / count,
        "tool_or_citation_evidence_rate": sum(r["has_tool_or_citation_evidence"] for r in records) / count,
        "no_tool_or_citation_evidence_rate": 1 - sum(r["has_tool_or_citation_evidence"] for r in records) / count,
        "mean_latency_ms": sum(r["latency_ms"] for r in records) / count,
        "results": records
    }
    output.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(); parser.add_argument("--input", default=str(ROOT / "data" / "chatbot_benchmark.csv")); parser.add_argument("--output", default=str(ROOT / "data" / "benchmark_results.json")); args = parser.parse_args()
    print(json.dumps(run(Path(args.input), Path(args.output)), indent=2))
