# Deployment and MLOps

## Local Docker Compose

1. Copy `.env.example` to `.env`, then set a strong `APP_DATABASE_PASSWORD`, `SECRET_KEY`, and a valid PostgreSQL URL for the environment.
2. Start the stack with `docker compose up -d --build`.
3. Check service state with `docker compose ps` and logs with `docker compose logs -f backend forecast-scheduler`.

Compose runs PostgreSQL, the API, the frontend, and a separate daily forecast scheduler. The scheduler defaults to 2:00 AM `Asia/Kolkata` and a 14-day horizon. It computes the next scheduled run after startup; it does not run immediately. The model artifact directory is mounted read-only at `/workspace/model-artifacts` for the API and scheduler.

The API runtime uses `DATABASE_URL` with a non-superuser `NOBYPASSRLS` role. For Supabase's shared pooler, the username format is `<role>.<project-ref>`. The scheduler uses `SCHEDULER_DATABASE_URL` when set. Explicit Alembic commands can use `MIGRATION_DATABASE_URL` with an owner/admin connection; do not expose that variable to the runtime deployment. The scheduler sets its service context to enumerate active businesses, then applies each business ID to its forecast session.

## Netlify frontend with hosted FastAPI backend

Netlify deploys the Vite frontend from `frontend/`. The existing FastAPI backend is Python and cannot run directly in Netlify's Node.js server runtime. `render.yaml` defines a Render Python web service for the API; connect the repository to Render as a Blueprint and apply the file. Its initial `free` plan is for validation and sleeps after 15 minutes without traffic, so the first request after idle can take about a minute. Upgrade the API service to an always-on plan before relying on it for production use.

When creating the Render service, provide `DATABASE_URL` using the restricted runtime database role and `CORS_ORIGINS` using the exact Netlify site origin (for example, `https://your-site.netlify.app`). Render generates `SECRET_KEY`. Do not add `MIGRATION_DATABASE_URL` to the runtime service. From a trusted shell with the project dependencies installed, apply migrations with the privileged connection and provision the first admin as described below.

After Render deploys, check `https://<render-service>.onrender.com/health`. In the Netlify site's environment variables, set `VITE_API_URL` to `https://<render-service>.onrender.com` without a trailing slash, make it available to Builds, and trigger a new frontend deploy. The browser then calls the Render API directly; `vercel.json` is not used by Netlify.

Configure `FORECAST_SCHEDULE_HOUR`, `FORECAST_SCHEDULE_TIMEZONE`, and `FORECAST_HORIZON_DAYS` to change the schedule. `SCHEDULED_FORECAST_ENGINE=auto` uses a trained XGBoost artifact when its optional runtime dependencies and artifact are available, then falls back to the seasonal baseline. Select `chronos2` or `timesfm25` only after installing the matching optional requirements and arranging model-weight caching and adequate compute for the scheduler container.

To run a one-time generation, use `docker compose run --rm forecast-scheduler python -m app.jobs.scheduled_forecasts --once`. The run logs per-product failures and continues with other products. Forecast writes are upserted by product, forecast date, and model name.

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
