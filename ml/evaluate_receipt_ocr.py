"""Offline OCR benchmark for human-transcribed receipt and invoice samples."""
from __future__ import annotations

import argparse
import csv
from collections import defaultdict
import json
import os
from pathlib import Path
import unicodedata

from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
import sys
sys.path.insert(0, str(BACKEND))

from app.services.receipt_service import extract_text_from_image, extract_text_from_pdf_with_ocr


def normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text or "").split())


def edit_distance(reference: list[str], hypothesis: list[str]) -> int:
    """Levenshtein distance using O(min(n, m)) memory."""
    if len(hypothesis) > len(reference):
        reference, hypothesis = hypothesis, reference
    previous = list(range(len(hypothesis) + 1))
    for row_idx, ref_token in enumerate(reference, start=1):
        current = [row_idx]
        for col_idx, hyp_token in enumerate(hypothesis, start=1):
            current.append(min(
                current[-1] + 1,
                previous[col_idx] + 1,
                previous[col_idx - 1] + (ref_token != hyp_token),
            ))
        previous = current
    return previous[-1]


def extract(path: Path, language: str) -> str:
    os.environ["RECEIPT_OCR_LANG"] = language
    payload = path.read_bytes()
    if path.suffix.lower() == ".pdf":
        return extract_text_from_pdf_with_ocr(payload)
    if path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}:
        return extract_text_from_image(payload)
    raise ValueError("Sample files must be JPG, JPEG, PNG, WEBP, or PDF.")


def evaluate(manifest: Path) -> dict:
    language_stats: dict[str, dict] = defaultdict(lambda: {
        "samples": 0, "character_errors": 0, "reference_characters": 0,
        "word_errors": 0, "reference_words": 0, "empty_extractions": 0, "errors": 0,
    })
    sample_results = []
    with manifest.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {"image_path", "language", "ground_truth_text"}
        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            raise ValueError("Manifest headers must include image_path, language, and ground_truth_text.")
        for line, row in enumerate(reader, start=2):
            language = (row.get("language") or "").strip()
            sample_path = Path((row.get("image_path") or "").strip())
            if not sample_path.is_absolute():
                sample_path = (manifest.parent / sample_path).resolve()
            stats = language_stats[language or "(missing)"]
            stats["samples"] += 1
            result = {"manifest_line": line, "language": language, "sample": sample_path.name}
            try:
                if not language:
                    raise ValueError("Language is required for every sample.")
                reference = normalize(row.get("ground_truth_text", ""))
                if not reference:
                    raise ValueError("Ground-truth transcription is empty.")
                hypothesis = normalize(extract(sample_path, language))
                ref_chars, hyp_chars = list(reference), list(hypothesis)
                ref_words, hyp_words = reference.split(), hypothesis.split()
                char_errors = edit_distance(ref_chars, hyp_chars)
                word_errors = edit_distance(ref_words, hyp_words)
                stats["character_errors"] += char_errors
                stats["reference_characters"] += len(ref_chars)
                stats["word_errors"] += word_errors
                stats["reference_words"] += len(ref_words)
                stats["empty_extractions"] += not bool(hypothesis)
                result.update({
                    "character_error_rate": char_errors / max(len(ref_chars), 1),
                    "word_error_rate": word_errors / max(len(ref_words), 1),
                    "empty_extraction": not bool(hypothesis),
                })
            except (OSError, ValueError, HTTPException) as exc:
                stats["errors"] += 1
                result["error"] = str(exc.detail) if isinstance(exc, HTTPException) else str(exc)
            sample_results.append(result)

    summaries = {}
    for language, stats in language_stats.items():
        summaries[language] = {
            **stats,
            "character_error_rate": stats["character_errors"] / max(stats["reference_characters"], 1),
            "word_error_rate": stats["word_errors"] / max(stats["reference_words"], 1),
        }
    return {"manifest": manifest.name, "by_language": summaries, "samples": sample_results}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True, help="CSV with image_path, language, ground_truth_text")
    parser.add_argument("--output", type=Path, help="Optional JSON output path")
    args = parser.parse_args()
    report = evaluate(args.manifest.resolve())
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    print(rendered)
    return int(any(values["errors"] for values in report["by_language"].values()))


if __name__ == "__main__":
    raise SystemExit(main())
