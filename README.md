# ElectroLane — Sales Assistant AI Agent
An executable local MVP based on the supplied 25-slide product/technical blueprint. The demo business and data are fictional.

## Quick start (Windows / PowerShell)
Extract the ZIP, open its `sales_agent` directory in VS Code, and open a terminal there.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
python -m uvicorn backend.main:app --env-file .env --host 127.0.0.1 --port 8000
```

If activation is blocked, run `.\.venv\Scripts\python.exe -m pip install -r requirements.txt` and replace `python` in the start command with `.\.venv\Scripts\python.exe`. Python 3.12 is recommended. On Linux/macOS use `python3 -m venv .venv`, `source .venv/bin/activate`, then `cp .env.example .env`.

Open **http://127.0.0.1:8000**. API docs: **http://127.0.0.1:8000/docs**.

- Demo password: `DemoSales!2026`
- Staff roles: `rep@electrolane.demo`, `manager@electrolane.demo`, `admin@electrolane.demo`
- No API key is needed for the default deterministic demo tool planner. It executes real tools (not hardcoded chatbot responses). The mock planner is not an LLM.
- The database is initialized and seeded once in `data/sales.db`. Restarting preserves data. To reset **only disposable demo data**, stop the app and remove the database and its WAL/SHM companion files. Never do this with real customer records.
- Default password is only for a localhost demo. Change DEMO_PASSWORD before the initial seed; existing users are not reset by changing the environment variable.

## Docker / PostgreSQL + pgvector
Install Docker Desktop with Compose, then copy .env.example to .env as above.

```sh
docker compose up --build
```

The app binds to localhost on port 8000. PostgreSQL uses a named volume. The schema migration creates the pgvector extension, vector column and HNSW index. Postgres queries use pgvector neighbor ordering followed by the same relevance check as SQLite. Stop with `docker compose down`; the volume is preserved. Set POSTGRES_PASSWORD to a URL-safe strong secret before use (the default is for demos only). Docker and PostgreSQL were not installed in the development sandbox, so this deployment path is supplied but has not been executed there.

## Enable a genuine LLM
Choose an OpenAI-compatible provider/model that supports chat-completion function calls. Edit .env:

```dotenv
LLM_PROVIDER=openai
LLM_API_KEY=YOUR_OWN_KEY
LLM_MODEL=YOUR_TOOL_CAPABLE_MODEL
LLM_BASE_URL=https://api.openai.com/v1
```

Use the endpoint and model supported by your chosen provider. Keys remain server-side. Restart. The provider receives typed tool descriptions, returns structured tool calls, and the orchestrator validates arguments, runs actual database functions, sends tool results back to the provider, and limits execution to six distinct calls and an 18-second provider budget. The final answer is formatted deterministically from tool results rather than trusting the model's prose. This reduces unsupported facts; it also limits conversational flexibility. If credentials or provider calls fail, an explicit fallback appears in the chat, not fabricated results.

The provider protocol was exercised using a test HTTP response with an actual structured function call. A real paid-API smoke test requires your model/key and permitted network access:
```sh
python tests/live_smoke.py
```
No live third-party call was performed in development.

## Demonstrate the complete flow
1. At Customer chat, choose **Earbuds under ₹3,000**. The tool filters current in-stock products and returns AirBeat Lite and Plus, prices, facts and source dates.
2. Complete enquiry with a new synthetic address (e.g. demo1@example.invalid), budget 3000, timeline 14 days, and AirBeat Lite. Check consent and prepare quote. The stored quote is ₹1,799.00 + ₹323.82 tax + ₹75.00 shipping = ₹2,197.82. The lead, contact evidence, score, conversation, and follow-up task persist.
3. Switch to Staff console and log in as rep or manager. Open Leads, select the new lead. See score evidence, history, quote, drafts and pipeline controls. The agent tab can summarize the selected lead, calculate score, draft a reply or create a task.
4. Click **Draft quote email**. An immutable draft and pending approval are created; the rep cannot approve it. Sign in as manager/admin, open Approvals, review recipient/body/quote and approve or reject.
5. Open Outbox. Approved sends generate exactly one persisted simulated delivery event. No actual email is delivered. Quote status becomes sent; duplicate decisions and stale price/stock are blocked. Audit shows the action.
6. Schedule a due task from lead detail; worker polls every 15 seconds. Manager can also select Tasks > Process due tasks. An eligible due task creates a draft and pending approval; opted-out or closed leads are canceled. Customer can withdraw consent from the same session.

## Architecture and repository
```text
Customer chat / Staff console   (responsive HTML, CSS, JavaScript)
               | REST JSON
          FastAPI backend
             /        \
 Agent planner + registry  Business services / policy gates
 (mock or live LLM)         score, quote, CRM, approvals
             \        /
      relational database  (SQLite local / PostgreSQL + pgvector)
            |         |
   background worker    in-app delivery outbox
```

- `backend/db.py`: database adapter, UUID text IDs, standard UTC timestamps, transactional connections, password hashing and migrations.
- `migrations/001.sql`: business/agent tables, foreign keys, uniqueness, indexes.
- `backend/core.py`: catalog constraints, hash-vector retrieval, Decimal pricing, qualification, CRM, task/draft/approval logic.
- `backend/agent.py`: Pydantic schemas, tool dispatch, scoped access, tool trace, deterministic demo planner, OpenAI-compatible real function calling.
- `backend/main.py`: versioned API, authentication, session ownership, consent capture, worker, CRUD, dashboard, export/deletion.
- `frontend/`: responsive browser UI served by FastAPI; no frontend build needed.
- `seed/demo.json`: fictional products, policies. `backend/seed.py` seeds users/leads.
- `tests/`: isolated acceptance suite, browser automation, live-provider smoke test.
- `docker-compose.yml`, `Dockerfile`, `.env.example`: local and container configuration.

## Validation
Run `python -m unittest discover -s tests -v`. The suite uses a fresh isolated SQLite database, no API keys, and no real email. The included TEST_RESULTS.txt records development results: 8/8 scenarios passed, 7/7 curated deterministic grounding checks, exact quote fixture, duplicate approval prevention, denial and opt-out, tenant-scope denial, malformed args and provider error, model tool protocol and document version update. These small fixture results do not prove production grounding or performance targets.

For browser testing, install `pip install -r requirements-test.txt`, then `python -m playwright install chromium`. Launch fresh demo server on port 8765 and run `python tests/browser_smoke.py` (or set TEST_BASE_URL). Browser binary was absent in development sandbox, so full browser automation could not be executed; static HTML, JS, CSS, health and OpenAPI were verified via live HTTP 200, and JS syntax was checked with Node.

## Implementation status against the deck
| Area | Status |
|---|---|
| Catalog, pricing, stocks, knowledge | Implemented and fixture-tested; simple text index with active versions, hashed lexical embeddings, PostgreSQL vector query path untested |
| Tool calls | Implemented mock planner and real OpenAI-compatible protocol, typed tools and traces; live model requires configured provider |
| CRM, lead consent, qualification, score, timeline, stage | Implemented; contact capture is explicit form, not model-generated consent; manager closure approval, scoped lead detail |
| Quote, drafts, tasks, approval, outbox | Implemented and fixture-tested; simulation by design, no external email |
| Frontend | Functional static JavaScript rather than React/TypeScript; dependency installation was blocked. HTTP and syntax verified, browser E2E suite supplied but not run |
| PostgreSQL deployment | Docker Compose + adapter + vector migration supplied; local tests used SQLite |
| Admin, metrics | Product/knowledge edits, dashboard, users-list API, audit, subject export/delete. No full user-role editor, CSV uploader, pilot analytics or integration administration UI |
| Security / production | Role/session/tenant checks, hashed passwords, parameterized SQL, rate limits, explicit consent, exact immutable draft review, audit. Not production hardened or independently security audited |

Additional limitations: no SMTP delivery, CRM/calendar integration, automatic retry/dead-letter system, real provider cost telemetry, multi-tenant provisioning UI, upload scanning, or automated retention job. Only a local demo tenant is login-selectable. A model never executes approval itself: human-authenticated approval endpoint is required for execution. Direct tool upsert is intentionally blocked in favor of validated consent capture; the execution tool is blocked in favor of the human decision endpoint. Knowledge embeddings are deterministic hash vectors, not a hosted semantic embedding model. No external business data, automatic discounts, order placement or payments. Delivery is a transaction to an outbox, not SMTP. Source references are IDs and timestamps, not external links. Demo pricing is INR, 18% tax and local shipping rule, not tax advice. The demo quote draft may be created before staff dispatch approval.

Before exposing publicly: configure unique admin credentials and durable secret storage, HTTPS, reverse-proxy request limits, full tenant provisioning, row-level security, migration/version management, real email integration with durable retry and deduplication, retention and consent review, benchmarks, backups and restore drills. Avoid running the demo with real customer data. For SQLite backup, use SQLite's online backup API or stop the server then copy the database; for PostgreSQL use encrypted `pg_dump` backups and tested restore procedures. No production deployment is performed.
