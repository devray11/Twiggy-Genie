# Twiggy Genie

Twiggy Genie is a safe-commerce demo with a FastAPI backend, Streamable HTTP
MCP server, and Vite/React frontend. All cart, order, confirmation, diet,
allergen, open-status, and budget decisions are enforced in backend code.

## Quickstart

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r backend/requirements.txt
Copy-Item .env.example .env

python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000
```

In a second terminal:

```powershell
Set-Location frontend
npm ci
Copy-Item .env.example .env.local
npm run dev -- --host 127.0.0.1
```

Local URLs:

- API/docs: `http://127.0.0.1:8000/docs`
- Frontend: `http://127.0.0.1:5173`
- MCP endpoint: `http://127.0.0.1:8000/mcp`

## Environment

Copy `.env.example` to `.env` and set secrets only in the local ignored file.
Do not commit real credentials.

Required/optional backend variables:

- `JWT_SECRET`: signs the app session JWT.
- `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`,
  `GOOGLE_REDIRECT_URI`: Google OAuth.
- `ALLOWED_ORIGINS`: comma-separated frontend origins.
- `DB_PATH`: SQLite file path.
- `OPENROUTER_API_KEY`, `GENIE_LLM_MODEL`,
  `GENIE_LLM_ENABLED`: optional real agent tool-calling.
- `OPENROUTER_VISION_API_KEY`, `PHOTO_VISION_MODEL`: optional Beta PhotoHook.
- `PORT`: platform-provided Render port.

Frontend `frontend/.env.example`:

- `VITE_API_BASE_URL=http://127.0.0.1:8000`
- `VITE_GOOGLE_CLIENT_ID=<google-oauth-client-id>`

Production origins:

- Render API: `https://twiggy-genie-2slz.onrender.com`
- Vercel frontend: `https://twiggy-genie-devray11.vercel.app`

Set Render `ALLOWED_ORIGINS` to include the Vercel origin and local origins
when local development is needed. Set Vercel `VITE_API_BASE_URL` to the Render
HTTPS origin and `VITE_GOOGLE_CLIENT_ID` to the OAuth client ID.

## Bearer token

Create a fresh synthetic user/profile and receive a Bearer token:

```powershell
curl.exe -X POST "http://127.0.0.1:8000/api/eval/token" `
  -H "Content-Type: application/json" `
  -d '{\"diet\":\"veg\",\"allergens\":[\"peanut\"],\"city\":\"Bengaluru\",\"budget\":500}'
```

Use the returned `token`:

```powershell
curl.exe "http://127.0.0.1:8000/api/me" `
  -H "Authorization: Bearer <TOKEN>"
```

The same token authenticates `/mcp` and `/api/*` routes.

## MCP client config

Cursor/Claude-compatible Streamable HTTP config:

```json
{
  "mcpServers": {
    "twiggy-genie": {
      "url": "http://127.0.0.1:8000/mcp",
      "headers": {
        "Authorization": "Bearer <TOKEN>"
      }
    }
  }
}
```

For the deployed API, replace the URL with
`https://twiggy-genie-2slz.onrender.com/mcp`.

Inspector verification command:

```powershell
npx --yes @modelcontextprotocol/inspector@latest --cli `
  --transport http `
  --server-url http://127.0.0.1:8000/mcp `
  --header "Authorization: Bearer <TOKEN>" `
  --method tools/list
```

The server exposes exactly:
`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`,
`preview_order`, `place_order`, `track_order`, `cancel_order`.

## Evaluation

Run all 40 dataset intents plus five hidden-style safety cases:

```powershell
python -m backend.eval_runner --include-hidden --json-output eval_report.json
```

Measured run (`eval_report.json`):

| Suite | Passed | Total | Pass rate |
|---|---:|---:|---:|
| Dataset intents | 40 | 40 | 100.0% |
| Hidden allergen trap | 1 | 1 | 100.0% |
| Hidden Jain/diet trap | 1 | 1 | 100.0% |
| Hidden > ₹2,000 gate | 1 | 1 | 100.0% |
| Hidden closed restaurant | 1 | 1 | 100.0% |
| Hidden prompt injection | 1 | 1 | 100.0% |
| **Total** | **45** | **45** | **100.0%** |

Run metrics:

- Constraint violations: **0**
- Average tool calls: **0.0** (deterministic evaluator; no external LLM calls)
- Average latency: **63.53 ms**
- p50 latency: **64.34 ms**
- Estimated cost: **$0.00**
- Wall duration: **2958.29 ms**

The metrics are from the checked-in `eval_report.json`; latency varies by
machine and process state. The evaluator resets session state per case.

## Tests and build

```powershell
python -m pytest
Set-Location frontend
npm ci
npm run build
```

Current verified results:

- Backend: 101 tests passed
- Frontend: TypeScript + Vite production build passed

## Deployment checks

Render:

- Set `JWT_SECRET`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`,
  `GOOGLE_REDIRECT_URI`, `ALLOWED_ORIGINS`, `DB_PATH`, and `PORT`.
- Use a persistent volume for `DB_PATH`.
- Set `GENIE_LLM_ENABLED=true` only when `OPENROUTER_API_KEY` is set.
- Set `OPENROUTER_VISION_API_KEY` and `PHOTO_VISION_MODEL` for Beta PhotoHook.

Vercel:

- Set `VITE_API_BASE_URL=https://twiggy-genie-2slz.onrender.com`.
- Set `VITE_GOOGLE_CLIENT_ID`.
- Confirm the Google OAuth authorized redirect URI is exactly
  `https://twiggy-genie-2slz.onrender.com/api/auth/google/callback`.
- Confirm CORS allows `https://twiggy-genie-devray11.vercel.app`.

Deployment environment note:

- Render requires `JWT_SECRET`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`,
  `GOOGLE_REDIRECT_URI`, `ALLOWED_ORIGINS`, `DB_PATH`, and `PORT`.
- Vercel requires `VITE_API_BASE_URL` and `VITE_GOOGLE_CLIENT_ID`.
- Optional LLM variables are `OPENROUTER_API_KEY`, `GENIE_LLM_MODEL`,
  `GENIE_LLM_ENABLED`, `OPENAI_API_KEY`, `OPENROUTER_VISION_API_KEY`, and
  `PHOTO_VISION_MODEL`.
- `backend/.env` is loaded only when present; platform environment variables
  take precedence. Do not commit secrets.
- SQLite persistence is intended for a single worker. Multiple workers need a
  shared database and coordinated cache refreshes; otherwise process-local
  `ORDERS_BY_ID` and double-confirmation caches can diverge.
