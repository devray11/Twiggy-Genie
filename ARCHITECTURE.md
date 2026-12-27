# Twiggy Genie Architecture

## 1. Why `confirmation_id` lives in backend code

`preview_order` creates a backend confirmation record in SQLite. The record
contains:

- `confirmation_id`: a fresh UUID
- `user_id`: derived from the authenticated Bearer token
- `cart_snapshot_hash`: hash of item IDs, quantities, subtotal, and ETA
- `created_at` / `expires_at`: 15-minute TTL
- `used`: one-time consumption flag

`place_order` never trusts an LLM's text. It checks the record in code,
rejecting missing/unknown IDs, expiry, replay, cross-user use, and cart-hash
mismatch. The record is marked used only after all checks pass. This is a
server-side capability, not a frontend flag.

## 2. Ask vs. act, preview, and double confirmation

The agent receives structured context on every turn: city, diet, allergens,
budget, current cart, last shown catalog items, and active confirmation state.
The ask-vs-act gate is deterministic:

- Vague requests ask exactly one concise clarifying question.
- Clear requests call the exact 8 MCP tools backed by the same service/DB.
- `preview_order` always runs before `place_order`.
- The agent waits for explicit user confirmation before placing.
- If the preview subtotal is above INR 2,000, the agent requires a separate
  second explicit confirmation and passes `confirm_high_value=true`.

The MCP tool implementations and REST routes share the same backend guardrails.
The LLM can choose a tool, but it cannot bypass the code-enforced checks.

## 3. A real eval failure and exact fix

During development, the evaluator reported five failures after prior tests had
mutated session state. The failing cases showed `pending_confirmation` instead
of their expected clarification/closed-restaurant behavior. The root cause was
not the guardrail logic: eval sessions reused stale `SESSION_STORE` candidate,
profile, quantity, and cart state from earlier runs.

Exact fix in `backend/eval_runner.py`: before every case, clear
`SESSION_STORE.clear_cart(session_id)` and remove the session's
`last_candidates`, `last_safe_swaps`, `last_profiles`, and `last_quantity`
entries. The evaluator now resets state for each case and the 40 dataset
intents plus five hidden-style cases pass reproducibly.

## Data and transport

- `backend/seed.py` loads checked-in 120 restaurant / 3,000 dish data.
- `backend/storage.py` stores users, carts, orders, status history,
  confirmations, and idempotency responses in SQLite.
- `backend/app.py` exposes FastAPI REST and mounts Streamable HTTP MCP at
  `/mcp`.
- `backend/mcp_server.py` exposes only the exact eight tools.
- `backend/agent.py` uses OpenRouter tool calling only when
  `GENIE_LLM_ENABLED=true`; otherwise it uses the deterministic fallback.
