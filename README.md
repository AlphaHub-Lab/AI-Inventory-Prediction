# Stockwise AI — Inventory Demand Forecasting & Waste Reduction

Stockwise AI is a connected React and FastAPI application for inventory operations. It combines live stock and sales data, explainable demand forecasts, expiry and waste prediction, approval-gated reordering, purchase orders, supplier tracking, and a grounded conversational decision assistant.

## Architecture

```text
React + TypeScript dashboard
        │ JWT / RBAC API
        ▼
FastAPI ── SQLAlchemy ── PostgreSQL (Docker)
   ├── forecasting and chronological model evaluation
   ├── expiry, waste, what-if and reorder engines
   └── chatbot intent router ── live data tools + RAG knowledge chunks
```

Core inventory, sales, checkout, users, analytics, receipt intake, imported store products, and reorder workflows use the shared application database with `business_id` tenant keys. Immutable master catalogs remain in per-type PostgreSQL databases and are read by the backend. Dedicated local databases remain supported for installations configured with dedicated topology.

Set `DATABASE_TOPOLOGY=dedicated` when the PostgreSQL cluster supports `CREATE DATABASE`. `auto` selects shared mode for Supabase, Neon, and serverless targets. Shared mode provisions businesses directly in the tenant-keyed application database and does not require `CREATE DATABASE`. Apply Alembic migrations through `0014_shared_reorder_basket` before using shared receipts, catalog imports, or reorder workflows. Schema changes are not run by the restricted API runtime at startup.

PostgreSQL migration `0009_tenant_row_level_security` enables and forces row-level security on tables carrying `business_id`, plus tenant-scoped business lookups. The API sets transaction-local `app.business_id`, `app.auth_email`, and `app.super_admin` values from the authenticated server-side session. Runtime database credentials must use a non-superuser role with `NOBYPASSRLS`; PostgreSQL superusers and `BYPASSRLS` roles ignore those policies. `MIGRATION_DATABASE_URL` is reserved for explicit Alembic commands and must not be set in the runtime deployment. Docker Compose uses a separate `inventory_app` role for the backend and reserves the `inventory` superuser for database administration. Set `APP_DATABASE_PASSWORD` before using Compose outside local development.

The desktop app reuses this renderer and API. Electron starts the FastAPI service on an ephemeral loopback-only port; PostgreSQL remains behind the API. The database is configured on first launch and stored encrypted in the OS credential store.

Quantitative chatbot answers are produced by live database tools. Policy/help answers retrieve cited chunks from the knowledge base; documents are split into bounded chunks at indexing time. With `CHATBOT_MODEL_LOCAL_ONLY=true`, the assistant uses the local `Qwen/Qwen2.5-3B-Instruct` model to phrase only the validated tool result and retrieved context. It uses CUDA when available, otherwise CPU, and falls back to deterministic responses if the model is unavailable. Model weights are cached under ignored `.hf_cache/` and are not committed. Install the optional runtime with `python -m pip install -r backend/requirements-chatbot-local.txt`; then download weights from the project root with `python -c "import os; os.environ['HF_HOME']=os.path.abspath('.hf_cache'); from huggingface_hub import snapshot_download; snapshot_download('Qwen/Qwen2.5-3B-Instruct')"`. The sample environment keeps this switch off until the model license is cleared for intended use.

**Model license:** upstream currently marks this checkpoint under the Qwen Research License Agreement, which permits non-commercial use and requires a separate license for commercial use. Production local inference is disabled until `QWEN_COMMERCIAL_LICENSE_CONFIRMED=true`; set this only after the business has obtained and reviewed the applicable license. This setting is an operator attestation and does not verify legal documents. See the [upstream model page](https://huggingface.co/Qwen/Qwen2.5-3B-Instruct) and [license text](https://huggingface.co/Qwen/Qwen2.5-3B-Instruct/blob/main/LICENSE).

Receipt ingestion parses selectable-text PDFs and structured CSV, Excel, JSON, and TXT invoice files. Image uploads and image-only PDF pages use local Tesseract OCR with PDFium rendering. Docker installs English (`eng`), Hindi (`hin`), and Marathi (`mar`) trained data; choose the OCR language with `RECEIPT_OCR_LANG` (for example `eng`, `hin`, `mar`, or `eng+hin+mar`). Other deployments need matching trained-data files, backend Python requirements, and a Tesseract executable on `PATH`. Scanned PDFs are limited to 10 pages. Extracted fields require human review and missing fields remain unset; OCR output may be inaccurate. Confirmation requires a verified invoice date, positive quantity and unit cost, and a selling price when creating a new local product. Batch/lot values can remain unknown. Hindi and Marathi recognition accuracy has not yet been measured on representative receipts.

To measure OCR CER/WER by language against human-transcribed, permissioned samples, follow [RECEIPT_OCR_EVALUATION.md](docs/RECEIPT_OCR_EVALUATION.md). Keep receipts and transcriptions outside Git.

## Database ERD

- `users` hold one of three roles (`admin`, `business_owner`, `associate`); `user_permissions` stores explicit associate grants and `audit_logs` record sensitive operations.
- `businesses` store the business type and database routing names. Core ORM records, receipts, and imported store products use tenant-keyed tables in the shared application database. Master product lookup uses the separate read-only per-type catalog databases. Apply migration `0013_shared_receipts_purchases` before using shared receipt or catalog-import endpoints.
- `categories` and `suppliers` each have many `products`; a product has batches, inventory transactions, sales, forecasts, waste predictions, expiry alerts, and reorder recommendations.
- Approved recommendations are converted by an authorized business owner into `purchase_orders` and `purchase_order_items`.
- `chatbot_conversations` contain `chatbot_messages`; `knowledge_documents` are chunked into `knowledge_chunks` for retrieval.
- `model_runs` holds model/version, chronological train period, horizon, and MAE/RMSE/MAPE/R².

## Quick start — local development

Prerequisites: Python 3.12+, Node 20+, and Docker Desktop with Docker Compose. PostgreSQL is the only supported database.

```powershell
Copy-Item .env.example .env
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
pip install -r backend\requirements-chatbot-local.txt
docker compose up -d --wait db
Set-Location backend
uvicorn app.main:app --reload --port 8000
```

The database starts empty. To load the demo catalog and sample history, run `python -m app.seed` from `backend` after PostgreSQL is ready.

In a second terminal:

```powershell
Set-Location frontend
npm install
npm run dev
```

Open `http://localhost:5173`; API documentation is at `http://localhost:8000/docs`.

Seed accounts:

These credentials are for local demo seeding only. Do not use them in production. To provision a production administrator, follow [First administrator account](docs/DEPLOYMENT.md#first-administrator-account).

| Role | Email | Password |
| --- | --- | --- |
| Administrator | `admin@inventory.example.com` | `Admin123!` |
| Business Owner | `manager@inventory.example.com` | `Manager123!` |
| Associate | `staff@inventory.example.com` | `Staff123!` |

There is no public registration route. Administrators provision businesses, owners, and associates. Business owners grant associates their operational permissions.

## Desktop application

The Electron desktop client packages the existing React renderer and a per-platform PyInstaller build of the FastAPI service. It does not create or migrate a production database on the user's machine. Connect it to a provisioned PostgreSQL database with the existing Stockwise schema. The connection URL is encrypted with Electron `safeStorage`; the randomly generated JWT signing key stays in the same encrypted application-data file and is passed only to the local backend process.

Desktop requirements: Python 3.12, Node.js 22.12 or newer, npm, and a reachable PostgreSQL database. To use the local Docker database, first follow Quick start through `docker compose up -d --wait db`, then apply migrations and seed data from the project root:

For an existing shared database, set `MIGRATION_DATABASE_URL` in the migration shell to an owner/admin connection. The running API must keep using the restricted `DATABASE_URL`.

```powershell
Set-Location backend
alembic upgrade head
python -m app.seed
Set-Location ..
```

Install backend build/runtime dependencies and npm packages:

```powershell
python -m pip install -r requirements-desktop.txt
npm install
npm --prefix frontend install
npm run desktop
```

On first launch, enter the central/admin database PostgreSQL connection URL. Remote connections must include `sslmode=require` or a stronger TLS mode. The API binds only to `127.0.0.1`; Electron chooses an available port, checks `/health` including a database query, and only then loads the renderer. Use **File → Change Database Connection…** to replace the saved URL. Upload, download, export, and print workflows continue to use Chromium's native file and print support. External web links open in the system browser.

Development scripts:

| Command | Purpose |
| --- | --- |
| `npm run web` | Run the existing Vite renderer only |
| `npm run desktop` | Run Vite and the Electron desktop shell; requires backend Python dependencies |
| `npm run build:renderer` | Type-check and build the web renderer |
| `npm run build:backend` | Install desktop Python requirements and bundle the API for the current OS |
| `npm run build` | Build the Windows installer on Windows, macOS artifacts on macOS, or Linux packages on Linux |
| `npm run build:win` | Build the Windows NSIS installer (Windows host) |
| `npm run build:mac` | Build the macOS app, DMG, and update ZIP (macOS host) |
| `npm run build:linux` | Build AppImage and DEB packages (Linux host) |

Desktop artifacts are written to `release/`. PyInstaller and Electron Builder create native binaries, so build the backend and installer on each target operating system. macOS distribution outside local use requires Apple signing/notarization credentials. Windows signing is recommended for public distribution. GitHub release publishing and update checks use the repository configured in `package.json`; publish signed artifacts with `GH_TOKEN` set in the release environment. The app checks for updates only when the user chooses **Help → Check for Updates…** and asks before downloading and restarting.

The desktop client requires a live PostgreSQL connection. It has no offline database or synchronization implementation. Remote database credentials are required at first launch; there are no production credentials in the app bundle. Encrypted connection settings, generated forecasting models, and desktop logs are stored in the OS application-data directory (`connection.enc`, `models/`, and `logs/desktop.log`). Database schema creation and migrations remain an operator/deployment responsibility.

For the conversion assessment and application-specific workflow checklist, see [DESKTOP_ASSESSMENT.md](DESKTOP_ASSESSMENT.md).

The deterministic seed contains 30 products, 8 suppliers, 365 days of sales per product (10,950 rows), expiring inventory, promotions, holidays, forecasts, policies, and operational insights. Re-running seed preserves an existing database rather than overwriting it.

Phase 3 data readiness, including the supplied grocery basket file assessment and limits for forecasting use, is recorded in [DATA_READINESS.md](DATA_READINESS.md). The read-only `/api/sales/daily` endpoint aggregates sales to business/date/product/location/source grain; `/api/sales/data-quality` reports sales, SKU calendar coverage, product, and stock-movement quality. Historical stock, purchase cost, and stockout state stay unknown where source records do not contain them.

Inventory reorder recommendations use forecast demand over supplier lead time, a configurable product service level (50–99.9%; default 95%), and an auditable safety-stock calculation `z(service level) × standard deviation of daily demand × √lead time`. The variability calculation runs only when the full trailing 90 calendar days are represented, including explicit zero-sale rows; otherwise it uses the product's configured safety-stock fallback and reports the coverage limitation. Inventory position includes on-hand stock plus approved/ordered purchase-order quantities; draft orders are excluded. Supplier MOQ and maximum-stock constraints are reported in the recommendation explanation when they conflict. The current schema has no reliable reservation, pack-size, lead-time-variability, or forecast-error history, so these are disclosed as unavailable and are not estimated. Migration `0011_inventory_service_level` adds the service-level field and database range check.

## Docker deployment

```powershell
Copy-Item .env.example .env
docker compose up --build
```

The Compose setup runs PostgreSQL, the FastAPI server, and a production Nginx web bundle. The application connects only to PostgreSQL. Change `SECRET_KEY`, database credentials, and CORS origins in `.env` before production. Runtime uses the restricted `DATABASE_URL`; explicit Alembic commands use `MIGRATION_DATABASE_URL` when configured (an owner/admin connection) with `cd backend; alembic upgrade head`. Do not provide the migration URL to the running application in production.

## Training, testing, and benchmarking

```powershell
# Import a complete product catalog and dated sales history into the selected business.
python ml\import_supermarket_data.py `
  --sales-csv "C:\path\to\indian_supermarket_sales_history_12_months_synthetic.csv" `
  --catalog-csv "C:\path\to\indian_supermarket_sku_dataset.csv" `
  --database-url postgresql+psycopg://... `
  --business-id <business-uuid>

# Validate the daily sales panel and catalog before import.
python ml\validate_sales_dataset.py `
  --sales-csv "C:\path\to\indian_supermarket_sales_history_12_months_synthetic.csv" `
  --catalog-csv "C:\path\to\indian_supermarket_sku_dataset.csv"

# Train the SKU-aware forecaster and compare it with a seasonal-naive baseline.
python ml\train_forecasts.py --database-url "postgresql+psycopg://..." --business-id <business-uuid>

# Re-copy the supplied chatbot data, if needed
.\scripts\prepare_data.ps1

# Forecast evaluation — chronological 80/20 holdout, never random splitting
python ml\train_forecasts.py

# Backend unit/integration tests (run after seeding)
Set-Location backend
pytest tests -q

# Frontend component test and production build
Set-Location ..\frontend
npm test
npm run build

# Browser tests (install Chromium once; API workflows use a disposable SQLite database)
npm run test:e2e:install
npm run test:e2e

# Held-out chatbot benchmark (never used as training data)
Set-Location ..\backend
python ..\chatbot\benchmark.py --input ..\data\chatbot_benchmark.csv --output ..\data\benchmark_results.json
```

The demand model uses expanding-window rolling-origin validation with recursive 7-day and 28-day forecasts (up to three non-overlapping origins per horizon); MAPE is calculated on nonzero-sales days and WAPE is also reported because this dataset contains zero-sales days. Origin cutoffs and counts are written to the local training metrics file, and per-business scores are stored in `model_runs`. The selected artifact is used by online forecasts for imported SKUs. During cold start, the seasonal fallback can produce 7- or 14-day forecasts from the first recorded sales days by averaging over the observed calendar span (up to 28 days); outputs from this short history remain provisional. The trained SKU model requires a matching SKU profile and 28 consecutive days of recent sales. Model artifacts and the local supermarket database are generated locally and ignored by Git.

An optional Chronos-2 zero-shot inference path can be selected with `FORECAST_ENGINE=chronos2`. Install `ml/requirements-chronos.txt` in the API environment and configure `CHRONOS_DEVICE` (`cpu` by default) and `CHRONOS_MODEL_ID`; the model weights download from Hugging Face on first use unless already cached. The application stores Hugging Face weights under the ignored `.hf_cache/` directory by default. This path uses only the product's last 28 consecutive recorded daily values and declines to forecast with Chronos when that history is incomplete. Its outputs are labeled `chronos2_zero_shot` with the configured model ID. Compare it against the rolling-origin baselines on a complete, dated SKU panel before selecting it for a business. The basket files do not qualify as that evaluation data.

TimesFM 2.5 is available as a second optional zero-shot engine with `FORECAST_ENGINE=timesfm25`. Install `ml/requirements-timesfm.txt` in the API environment; this PyTorch install and model weights add substantial disk and memory requirements, so the normal backend install remains unchanged. It uses the same 28-consecutive-day data gate as Chronos-2 and stores forecasts as `timesfm25_zero_shot`. Both pretrained engines can be compared using the rolling-origin evaluation pipeline; no accuracy claim is made until a valid dated SKU panel is evaluated. TimesFM 2.5 weights are Apache-2.0 licensed; TimesFM 3.0 weights have different non-commercial restrictions, so this integration pins the 2.5 checkpoint by default. See the [TimesFM repository](https://github.com/google-research/timesfm) for its current API and license details.

The chatbot benchmark writes intent accuracy, tool success, a tool-or-citation evidence proxy, and response latency to JSON. This proxy is not a semantic check for unsupported claims. It uses `data/chatbot_benchmark.csv`; its companion `data/chatbot_training_dataset.txt` remains a development reference for intent/retrieval examples.

The local Qwen + RAG smoke evaluation and metric limits are recorded in [LOCAL_CHATBOT_EVALUATION.md](docs/LOCAL_CHATBOT_EVALUATION.md). Its fixture results are not production performance claims.

## API surface

`/api/auth`, `/api/users`, `/api/categories`, `/api/suppliers`, `/api/products`, `/api/inventory`, `/api/sales` (CSV import/export), `/api/forecasts`, `/api/dashboard`, `/api/analytics`, `/api/waste`, `/api/expiry`, `/api/reorders`, `/api/what-if`, `/api/purchase-orders`, `/api/knowledge`, `/api/models/runs`, and `/api/chat`.

Model evaluation history is available at `/api/models/runs`; retrospective forecast accuracy is available in Model Evaluation and at `/api/models/monitoring` for users with `ai.forecast`. The monitoring view reports completed forecast windows, MAE, WAPE, sample counts, and insufficient-data status. See [deployment and MLOps notes](docs/DEPLOYMENT.md), the [XGBoost model card](docs/MODEL_CARD_XGBOOST.md), and [physical database documentation](database/PHYSICAL_DATABASES.md).

All protected endpoints require a JWT. Write operations are audited; catalog, user, insight refresh, purchase-order status, and recommendation approval endpoints enforce server-side roles. The chat endpoint is rate-limited to 20 requests per minute per client.

## Example chats

- “Which products are likely to expire this week?” → live expiry list and dated items.
- “How much rice should I order next week?” → lead-time forecast, safety stock, current quantity, and explainable recommended order.
- “What will demand for milk be over the next 7 days?” → stored forecast calculation.
- “Explain safety stock.” → retrieved policy text with source citation.
- “What if Basmati Rice demand increases by 20%?” → revised lead-time demand, stockout risk, and recommended order.

## Known limitations and planned enhancements

- Imported supermarket SKUs use the persisted XGBoost forecaster; products without a matching trained SKU profile use the seasonal baseline. The local model artifact is generated by the training command and is intentionally not committed.
- RAG uses lexical chunk ranking locally to avoid a mandatory external service. Its `KnowledgeChunk` boundary is designed to be replaced by pgvector embeddings.
- A provider-specific LLM function-calling adapter is intentionally configuration-driven rather than bundled; tools remain the authority for numbers.
- Product details support receiving multiple inventory lots in one submission. Purchase orders track per-line quantities received and allow partial deliveries with supplier lot numbers and optional expiry dates; receipt entries update stock, batches, and movement history together. Playwright covers sign-in/navigation with API stubs and runs multi-lot intake plus partial-to-complete PO receiving through the real FastAPI routes against a fresh, disposable SQLite database; no hosted database is used by these browser tests.
