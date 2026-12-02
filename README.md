# FlipHQ — Marketing Data Integration Platform

Modular monolithic marketing data integration platform (FastAPI + PostgreSQL 16 + SQLAlchemy 2.0 + Celery + Redis + React/TypeScript) for connecting advertising sources, normalizing performance data into a strict-grain warehouse, and exporting idempotently to Google Sheets.

## Current Implementation Status

- **Slices 0.1–0.3 Implemented & Verified**:
  - Configurable provider API versions (`META_GRAPH_API_VERSION`, `GOOGLE_ADS_API_VERSION`, `LINKEDIN_API_VERSION`, `OPENAI_ADS_API_VERSION`, `GOOGLE_SHEETS_API_VERSION`).
  - `MultiFernet` credential encryption vault (`CredentialVault`) and secret-redacting structured logging (`structlog`).
  - Unpartitioned PostgreSQL 16 schema with composite `(id, org_id)` tenant foreign keys, exact report-grain `CHECK` & `UNIQUE` constraints, and fail-closed Row-Level Security (`FORCE ROW LEVEL SECURITY` + `NOBYPASSRLS` runtime role).
  - Decoupled `ingestion_runs` and `export_runs` with `export_batch_checkpoints` and a durable `outbox_events` relay.
  - Six separated connector contracts (`ConnectorAuthProvider`, `AccountDiscoveryService`, `FieldCatalogProvider`, `ReportExtractor`, `RecordNormalizer`, `ConnectorErrorClassifier`) and client-independent normalization/metric-aggregation guards.
  - Google Sheets `_fliphq_row_key` upsert planner (`RAW` writes, separate `repeatCell` formatting, worksheet locks, duplicate-key handling, and 9.5M/10M cell guardrails).
- **Provider Live Verification Status**:
  - `meta_ads`, `google_ads`, `linkedin_ads`, `openai_ads`, `google_sheets`: `DOCUMENTED_UNVERIFIED` (awaiting Slice 1 live credential testing).

## Quickstart (Backend & Tests)

```powershell
# Start PostgreSQL 16 & Redis 7
docker compose up -d

# Install dependencies & run test suite
cd backend
uv sync
uv run python -m pytest -v

# Run database migrations
uv run python -m alembic upgrade head

# Start FastAPI server
uv run python -m uvicorn app.main:app --reload
```
