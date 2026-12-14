# Receipt OCR Evaluation

The local OCR pipeline is implemented, but recognition accuracy has not been measured because representative receipt samples and a working local Tesseract installation are not available in this environment. Do not describe Hindi or Marathi OCR as validated until this evaluation is run on real, human-transcribed receipts.

## Prepare a private sample set

1. Gather permissioned English, Hindi, and Marathi receipts or supplier invoices representative of the businesses using the system. Include clear and difficult images, mixed English/Devanagari text, different print layouts, and both images and scanned PDFs.
2. Have a person transcribe the visible text exactly. Review transcriptions independently before treating them as ground truth.
3. Keep original documents and transcriptions outside Git. Receipts can contain personal and commercial information; do not upload them to external OCR services for this local evaluation.
4. Create a CSV manifest with these columns:

```csv
image_path,language,ground_truth_text
receipt-001.png,eng,"Fresh Market Invoice number 42"
receipt-002.jpg,hin,""
receipt-003.pdf,mar,""
```

Paths are relative to the manifest file. Use actual human transcriptions in every row; the empty strings above are placeholders and must be replaced.

## Run

Install the backend Python requirements and the Tesseract engine with the language packs for the chosen sample languages. The Docker image installs `eng`, `hin`, and `mar` packs. Then run from the repository root:

```powershell
.\.venv\Scripts\python.exe ml\evaluate_receipt_ocr.py `
  --manifest "C:\private-receipt-samples\manifest.csv" `
  --output "$env:TEMP\receipt-ocr-results.json"
```

The report gives sample counts, character error rate (CER), word error rate (WER), empty extractions, and processing errors by selected Tesseract language setting. Lower CER/WER is better. Compare individual `eng`, `hin`, and `mar` runs against `eng+hin+mar` on the same held-out documents. Do not tune image processing on the held-out set.

These text metrics do not validate extracted inventory fields, prices, quantities, dates, or product matches. Before enabling automatic field acceptance, add a separately human-labeled field-level evaluation and require manual review for low-confidence values. Stock changes remain gated by explicit user confirmation.
