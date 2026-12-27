# Twiggy Genie

Safe-commerce ordering demo with a FastAPI backend, a stdio MCP server, and a
Vite + React + TypeScript frontend. The backend persists carts, orders,
double-confirmation tokens, idempotency responses, and audit events in SQLite.
The default database is `backend/twiggy_genie.db`; set `DB_PATH` to use another
file.

## Local setup

Run these commands from the repository root in PowerShell:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r backend/requirements.txt
```

On macOS/Linux, activate the environment with
`source .venv/bin/activate` instead.

## Backend commands

All commands below run from the repository root.

Seed/data validation (loads the checked-in JSON files under `dataset/`):

```powershell
python -m backend.seed
```

Run the API locally:

```powershell
python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000 --reload
```

The health endpoint is `http://127.0.0.1:8000/health`.
The backend allows the deployed frontend origin and localhost Vite origins by
default. On Render, set `ALLOWED_ORIGINS` to a comma-separated list such as
`https://twiggy-genie-devray11.vercel.app,http://localhost:5173,http://127.0.0.1:5173`
to explicitly allow the deployed frontend and both local development origins.
The deployed frontend origin remains allowed even if it is omitted from this
setting; when the setting is provided, localhost origins must be included if
they are needed.

Run the MCP server over stdio:

```powershell
python -m backend.mcp_server
```

Optionally set `MCP_AUTH_TOKEN` before starting the server to require that
value as the `api_key` argument for every MCP tool call. For example:

```powershell
$env:MCP_AUTH_TOKEN = "replace-with-a-private-token"
python -m backend.mcp_server
```

Run the backend tests:

```powershell
python -m pytest backend/tests -q
```

Run all 40 intent evaluations:

```powershell
python -m backend.eval_runner
```

Write a fresh machine-readable report:

```powershell
python -m backend.eval_runner --json-output eval_report.json
```

[`eval_report.json`](./eval_report.json) is a sample from the real evaluator;
its measured duration is specific to the machine and run that generated it.

## Frontend build and deployment

For local development from the repository root:

```powershell
Set-Location frontend
npm ci
$env:VITE_API_URL = "http://127.0.0.1:8000"
npm run dev
```

Build the production bundle:

```powershell
Set-Location frontend
npm ci
npm run build
```

The Vercel project root should be `frontend/`. Its
[`vercel.json`](./frontend/vercel.json) sets `npm run build`, `dist`, and the
SPA rewrite. Set the Vercel environment variable `VITE_API_URL` to the public
HTTPS URL of the deployed backend for Preview and Production, then deploy:

```powershell
Set-Location frontend
npx vercel --prod
```

The completed frontend includes FU1–FU4 flows: city-adaptive discovery and
media constraints, guarded chat and cart checkout, order/audit traceability,
and the God Mode Eval Inspector with baseline gates, red-team probes, replayable
injection presets, and stage-latency telemetry. The backend remains
deterministic and safety-authoritative; optional AI reranking never bypasses
the checked-in guardrails.

Without `VITE_API_URL`, the frontend uses localhost in Vite development and
same-origin API requests in production.

## Backend Docker deployment

Build from the repository root so the image can include `dataset/`:

```powershell
docker build -f backend/Dockerfile -t twiggy-genie-api .
docker run --rm -p 8000:8000 twiggy-genie-api
```

The container listens on `0.0.0.0` and uses the platform-provided `PORT` when
available. Set `OPENAI_API_KEY` only if optional candidate reranking is wanted;
the deterministic safety filters remain authoritative. SQLite state survives
container restarts only when the database path is backed by persistent storage.
For example, mount a volume at `/data` and set `DB_PATH=/data/twiggy_genie.db`.
The root [`.dockerignore`](./.dockerignore) excludes local SQLite files,
virtual environments, frontend files, and generated context artifacts from the
build context.

## Context export

The generated backend/context snapshot is [`Backend_Info_4.md`](./Backend_Info_4.md).
It intentionally omits `frontend/` and dataset contents. The frontend source of
truth is the checked-in `frontend/` directory. The local
`backend-extract-info.py` exporter is excluded from Git submissions.
