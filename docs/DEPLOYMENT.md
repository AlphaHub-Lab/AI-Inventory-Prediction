# Deployment and MLOps

## Local Docker Compose

1. Copy `.env.example` to `.env`, then set a strong `APP_DATABASE_PASSWORD`, `SECRET_KEY`, and a valid PostgreSQL URL for the environment.
2. Start the stack with `docker compose up -d --build`.
3. Check service state with `docker compose ps` and logs with `docker compose logs -f backend forecast-scheduler`.

Compose runs PostgreSQL, the API, the frontend, and a separate daily forecast scheduler. The scheduler defaults to 2:00 AM `Asia/Kolkata` and a 14-day horizon. It computes the next scheduled run after startup; it does not run immediately. The model artifact directory is mounted read-only at `/workspace/model-artifacts` for the API and scheduler.

The API runtime uses `DATABASE_URL` with a non-superuser `NOBYPASSRLS` role. For Supabase's shared pooler, the username format is `<role>.<project-ref>`. The scheduler uses `SCHEDULER_DATABASE_URL` when set. Explicit Alembic commands can use `MIGRATION_DATABASE_URL` with an owner/admin connection; do not expose that variable to the runtime deployment. The scheduler sets its service context to enumerate active businesses, then applies each business ID to its forecast session.

## Netlify frontend with hosted FastAPI backend (Docker on Render)

Netlify deploys the Vite frontend from `frontend/`. The FastAPI backend runs in Docker on Render (`render.yaml`, `runtime: docker`, `rootDir: backend`, `dockerfilePath: ./Dockerfile`, `dockerContext: .`).

- **OCR support baked into Docker:** `backend/Dockerfile` installs `tesseract-ocr` with English, Hindi, and Marathi language packs (`tesseract-ocr-eng`, `tesseract-ocr-hin`, `tesseract-ocr-mar`) so receipt scanning works on Render without manual OS setup.
- **Cold-start and plan note:** The initial `plan: free` setting in `render.yaml` is for validation only and sleeps after 15 minutes without traffic (~60 second cold start on the first request). Upgrade to `plan: starter` (always-on) for production and uncomment `preDeployCommand: alembic upgrade head` (paid plans only; requires a privileged migration connection, or run migrations explicitly from a trusted shell).
- **Required Render environment variables:** Provide `DATABASE_URL` using the restricted `stockwise_app` runtime database role and `CORS_ORIGINS` using the exact Netlify site origin(s) (for example, `https://your-site.netlify.app`). `ENVIRONMENT=production`, `DATABASE_TOPOLOGY=shared`, `RUNTIME_DB_ROLE=stockwise_app`, and `FORECAST_ENGINE=auto` are declared in `render.yaml`. Render generates `SECRET_KEY`. Do not add `MIGRATION_DATABASE_URL` to the runtime service.

### API connectivity: Same-site Netlify proxy vs direct CORS

1. **Same-site Netlify proxy (first-party cookies — best with always-on Render):** `netlify.toml` proxies `/api/*` and `/health` to `https://stockwise-api-4xni.onrender.com/...` with `status = 200` and `force = true` **before** the SPA `/* -> /index.html` fallback. Set `VITE_API_URL` to an empty string (`""`) in Netlify build environment variables so browser requests remain same-origin and authentication cookies behave as first-party `SameSite=Lax` cookies (avoiding third-party cookie blocking in modern browsers). Keep `CORS_ORIGINS` on Render set to the exact Netlify HTTPS origin so CSRF origin checks continue to pass.
   - **Important `504` timeout trade-off on Render `free`:** Netlify Edge proxies time out around **26–28 seconds**, whereas a sleeping Render `free` container often takes **38–55 seconds** to cold-start. On Render `free`, the very first proxied request after idle can return HTTP **`504`**. `frontend/src/lib/api.ts` automatically retries idempotent `GET`/`HEAD` requests once on `502`/`504`, but upgrading Render to `plan: starter` (always-on) removes cold-start `504`s entirely.
2. **Direct cross-origin CORS mode (avoids Netlify's ~28 s proxy timeout on Render `free`):** Set `VITE_API_URL` to `https://<render-service>.onrender.com` (without a trailing slash) and trigger a Netlify rebuild. The browser calls Render directly with a `65 s` client timeout and relies on `ENVIRONMENT=production`, explicit `CORS_ORIGINS`, and `SameSite=None; Secure` cookies. `vercel.json` is not used by Netlify.

After Render deploys, verify `https://<render-service>.onrender.com/health` (and `https://<your-site>.netlify.app/health` when using the proxy).

### Scheduled forecast job on Render

`render.yaml` defines a separate **`stockwise-forecast-scheduler`** `type: cron` service running `python -m app.jobs.scheduled_forecasts --once` daily at `30 20 * * *` UTC (`02:00 Asia/Kolkata`). Configure its `DATABASE_URL` with the restricted runtime role (and confirm `ENVIRONMENT=production`, `DATABASE_TOPOLOGY=shared`, and `FORECAST_ENGINE=auto`). If the API container runs without `INSTALL_ML_DEPS=true` or without a validated artifact at `STOCKWISE_MODEL_DIR=/app/model-artifacts`, the scheduler runs cleanly with `seasonal_baseline` and logs accurate monitoring output.

## Forecasting runtime, optional ML deps, and external ML workers

By default, `backend/Dockerfile` builds with `INSTALL_ML_DEPS=false` to keep the API image small enough for Render Free/low-RAM instances.

- **Optional XGBoost dependencies in the API image:** For Render `starter`+ plans with sufficient RAM, pass `--build-arg INSTALL_ML_DEPS=true` (or uncomment `dockerBuildArgs.INSTALL_ML_DEPS: "true"` in `render.yaml`) to install `libgomp1` and the forecasting packages matching `ml/requirements.txt` (`pandas`, `numpy`, `scikit-learn`, `xgboost`, `joblib`).
- **External ML worker architecture:** For heavier forecasting (`chronos2`, `timesfm25`, or large XGBoost retraining), run the scheduler/worker separately (for example `docker compose run --rm forecast-scheduler python -m app.jobs.scheduled_forecasts --once` or a dedicated worker instance with mounted artifacts and `HF_HOME` cache) instead of embedding model weights inside the web API container.
- **Honest forecast engine status:** `FORECAST_ENGINE=auto` never hides a fallback to `seasonal_baseline`. Inspect `GET /api/forecasts/engine-status` (requires `ai.forecast` permission) or the `forecast_engine_status` object inside `GET /api/system/info` to see `requested_engine`, `active_engine`, `fallback_active`, `fallback_reason`, `ml_dependencies_available`, and `artifact_present`.

Configure `FORECAST_SCHEDULE_HOUR`, `FORECAST_SCHEDULE_TIMEZONE`, and `FORECAST_HORIZON_DAYS` to change the schedule. Forecast writes are upserted by product, forecast date, and model name.

## Authentication and cryptography

Token signing and password verification use **`PyJWT[crypto]`** and direct **`bcrypt`** (`backend/app/security.py`), replacing the unmaintained `python-jose` and `passlib` dependencies.

- Access and refresh JWTs use `HS256` and include `sub`, `role`, `sid`, `type`, `iat`, `jti`, and `exp` claims.
- Password hashing and verification enforce bcrypt's 72-byte UTF-8 maximum explicitly.
- Existing `$2a$`/`$2b$`/`$2y$` bcrypt hashes remain compatible without forced password resets.

## Alembic frozen baseline, live parity alignment, and legacy database cleanup

- **Verify live parity first (read-only):** Run `database/verify_baseline_parity.sql` against `postgres` using `MIGRATION_DATABASE_URL` (after taking a backup).
- **Align & stamp existing `0014` databases:**
  ```powershell
  Set-Location backend
  # Test on a staging copy first!
  alembic stamp --purge 0001_baseline_schema
  alembic upgrade head   # runs 0002_align_live_parity (UUID business_id, NOT NULLs, CHECKs, split users RLS)
  ```
- **Legacy database cleanup:** The script to archive and drop retired per-business/legacy databases is located at `database/cleanup_legacy_dbs.sql`. It is **manual-only** with all destructive statements commented out and pre-drop dependency checks included. **Always take and verify a full database backup before running it.**

## Retraining and model tracking

Validate the dated SKU panel before training. Retraining uses rolling-origin evaluation at 7 and 28 days and promotes a candidate only when its WAPE does not exceed the seasonal baseline at either horizon. A rejected candidate leaves the serving artifact unchanged. The training API is role restricted; the CLI trainer also accepts an explicit database URL, business ID, and SKU prefix.

Install optional tracking support with `python -m pip install -r ml/requirements-mlops.txt`, set `MLFLOW_TRACKING_URI` and optionally `MLFLOW_EXPERIMENT_NAME`, then run training. Tracking failures are recorded in the local metrics JSON and do not undo a completed validated model promotion. Use a secured, reachable MLflow tracking server and artifact store for shared deployments.

## Monitoring

The daily scheduler logs retrospective accuracy after generation. The Model Evaluation page and `GET /api/models/monitoring?days=30&min_samples=20&max_wape_pct=80` show per-model MAE, WAPE, actual units, sample count, and `healthy`, `alert`, or `insufficient_data` status. The endpoint requires the `ai.forecast` permission. Accuracy appears only for completed forecast dates. Thresholds should be calibrated to each business and reviewed alongside sample counts; small samples do not produce an alert.

API schema and interactive docs are available at `/docs` when the backend is running. For database topology, migrations, and row-level security, see [PHYSICAL_DATABASES.md](../database/PHYSICAL_DATABASES.md).

## First administrator account

Production deployments do not use the development demo accounts. After applying the database migrations, set `BOOTSTRAP_ADMIN_EMAIL`, `BOOTSTRAP_ADMIN_FULL_NAME`, and `BOOTSTRAP_ADMIN_PASSWORD` as temporary secrets in the backend environment, then run `python -m app.bootstrap_admin` from `backend`. The command creates the first administrator, or updates the password when that same administrator already exists. It refuses to create a second bootstrap administrator or promote an existing non-admin account. Remove the bootstrap password from the environment after provisioning; never commit it to Git.

## Validation commands

```powershell
Set-Location backend
pytest tests -q
Set-Location ..\frontend
npm test
npm run build
```

For browser smoke tests, install the Chromium runtime once with `npm run test:e2e:install` from `frontend`, then run `npm run test:e2e`. Playwright starts and shuts down Vite and an isolated FastAPI process backed by a fresh temporary SQLite database. Checkout and receiving workflows use real API routes; sign-in/navigation role visibility and additional receipt form validations also use API stubs. The temporary database is removed during teardown, and the hosted database is not used.
