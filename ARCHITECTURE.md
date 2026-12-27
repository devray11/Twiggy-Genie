# Twiggy Genie Backend

## Data flow

`backend/seed.py` loads the JSON files from `dataset/` into Pydantic models and builds lookup maps. Restaurant and dish identifiers remain their dataset keys (`R001`–`R120` and `D0001`–`D3000`). The FastAPI routes and MCP tools use these in-memory catalog records.

`backend/storage.py` persists carts, orders, double-confirmation tokens, idempotency responses, and audit events in SQLite. Set `DB_PATH` to choose the database file; by default it is `backend/twiggy_genie.db` next to the storage module. SQLite files are local runtime data, not source-controlled data.

Chat requests call `agent.handle_chat`. Restaurant descriptions pass through `guardrails.build_shielded_restaurants`; candidates pass through deterministic diet/allergen, open-status, budget, spice, and ETA checks before a response can ask for confirmation. Order placement is a separate explicit action.

## Guardrails and cart lifecycle

- Jain, vegetarian, egg, allergen, open-restaurant, budget, and ETA checks are applied before adding or suggesting dishes.
- Every order needs confirmation. Cart totals above INR 2,000 require a second confirmation. The MCP flow returns a one-time double-confirmation token with the high-value cart response and consumes it on successful confirmation.
- Restaurant description text is treated as untrusted and passed through the deterministic description shield. The false-availability claim in seed restaurant `R007` is flagged and removed from its safe description.
- API carts and order records are partitioned by a digest of `X-User-Token` or a Bearer token and the caller's session ID. The header is a lightweight identity boundary, not a credential-validation system; callers can choose arbitrary tokens.
- Persistent cart and order state survives process restarts when the same SQLite database remains available. Outstanding confirmation tokens are stored hashed and remain subject to expiry and one-time consumption.

## API and MCP tools

Run the API from the repository root with:

```powershell
python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000
```

The existing health, restaurant, menu, chat, cart, and evaluation routes remain available. `GET /orders`, `GET /orders/{order_id}`, and `POST /orders/{order_id}/cancel` expose the SQLite-backed order lifecycle for the calling identity.

Run the MCP server over stdio with:

```powershell
python -m backend.mcp_server
```

It exposes `search_restaurants`, `get_menu`, `add_to_cart`, `confirm_order`, and `run_evals`. MCP identity is passed as `user_token` to cart tools; configure the MCP client process and transport appropriately for the trust boundary.

## Evaluation and tests

Run all bundled intent expectations with:

```powershell
python -m backend.eval_runner
```

Run focused guardrail tests with:

```powershell
python -m pytest backend/tests
```

The evaluator checks actual candidate dish records, closed-restaurant safety, confirmation state, budget constraints, and injection shielding. Any failed expectation is reported rather than inferred as passing from a potential safe alternative.

## Deployment notes

Use HTTPS behind a trusted reverse proxy, configure strict CORS origins, and replace caller-selected identity tokens with authenticated users before production use. SQLite is durable across application restarts when its file is retained; for containers, set `DB_PATH` to a mounted volume path so redeployments retain state. Provide `OPENAI_API_KEY` only when optional ranking is desired; deterministic filtering remains authoritative regardless of ranking output. Install backend dependencies from `backend/requirements.txt`.

The root `.dockerignore` excludes local SQLite database files, virtual environments, frontend files, and generated context artifacts from the Docker build context. The generated context snapshot is [`Backend_Info_4.md`](./Backend_Info_4.md).
