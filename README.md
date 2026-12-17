# ATITHI-SATKAAR (अतिथि-सत्कार)

**Winter Event Resilience & Intelligent Seating System**  
*When the plan breaks, fix the problem, not the entire plan.*

- **Hackathon Track:** Shaadi Seating Solver
- **Repository & AWS Resource Name:** `atithi-satkaar`
- **Scale:** 400 synthetic guests, 42 tables, 10 seats each (420 seats)

---

## 1. Problem & Target User

### The Problem
Outdoor North Indian winter weddings (Shaadis) seat 400+ guests in family blocks across heated and open-air courtyard tables. Mid-reception disruptions—a patio heater zone failing, late elder VIP arrivals, or accessibility changes—break the initial plan after dozens or hundreds of guests have already **checked in** or **sat down**. Re-solving from scratch scrambles the hall and disrupts hospitality staff, while naive greedy swaps miss multi-block capacity swaps.

### Target User
Wedding hospitality planners and reception check-in leads who need to:
- Generate an initial constraint-safe seating plan (`400` guests, `42` tables, `<= 10` guests per family block).
- Repair disruptions in seconds while pinning `CHECKED_IN` / `SEATED` guests and minimizing existing guests moved.
- Dry-run late family additions (*Cost of a Yes*) before committing, with `Approve`, `Reject`, and lock-respecting `Undo`.

### Canonical Seeded Demo Fixture
Both `POST /api/demo/seed` and the 400-guest comparison/repair benchmarks use a saved pre-solved 400-guest, 42-table plan fixture ([demo_plan_400.json](backend/atithi_solver/fixtures/demo_plan_400.json), generated from `atithi_solver.generate_seeded_dataset(400, 40, 2026)` with 7 Zone A tables, 7 Zone B tables, 28 courtyard tables, and 40 warmth-needing guests). Using one saved baseline ensures deterministic, sub-second demo seeding and repeatable benchmark comparisons.

---

## 2. Demo & Judge Login

- **Deployment Status:** **Not yet deployed to AWS.** (`aws` and `sam` CLIs are not installed in this build environment, and no AWS resources or paid deployments were created without explicit approval.)
- **Local Live Demo URL:** `http://localhost:5173` (Vite frontend proxying `/health` and `/api/*` to FastAPI at `http://127.0.0.1:8000`).
- **Judge Login (Synthetic Data Only):**
  - Click **Judge Demo Login (Synthetic)** in the UI (or `POST /api/auth/judge-demo`).
  - Issues an expiring Bearer JWT (`sub="judge-demo-synthetic"`, `judge_demo=true`, `synthetic_only=true`).
  - Scoped strictly to synthetic data under the judge's `owner_id`; cross-owner access returns `403 Forbidden`.

---

## 3. Architecture & Where AWS Is Used

```mermaid
flowchart LR
    U["Planner / Judge Browser"] -->|"HTTPS + Cognito JWT"| AMP["AWS Amplify Hosting (React + TS + Vite)"]
    AMP -->|"GET /health, /api/*"| APIGW["Amazon API Gateway HTTP API (JWT Authorizer + Throttling)"]
    APIGW -->|"ASGI via Mangum"| LAM["AWS Lambda Container Image (FastAPI + OR-Tools CP-SAT, 2048 MB / 29 s)"]
    LAM -->|"PK/SK Conditional Writes"| DDB["Amazon DynamoDB (atithi-satkaar-state)"]
    LAM -->|"Structured JSON Logs (No Guest PII)"| CW["Amazon CloudWatch Logs & Dashboard"]
    COG["Amazon Cognito User Pool"] -.->|"RS256 JWT"| APIGW
```

### Where Each AWS Service Is Used
- **AWS Amplify Hosting** ([amplify.yml](amplify.yml)): Builds and hosts the React + TypeScript + Vite single-screen console (`frontend/`).
- **Amazon Cognito** ([infra/template.yaml](infra/template.yaml)): User Pool and App Client issuing RS256 JWTs whose `sub` claim sets event `owner_id`.
- **Amazon API Gateway HTTP API** ([infra/template.yaml](infra/template.yaml)): Enforces the Cognito JWT authorizer on `/api/{proxy+}`, keeps `/health`, `/api/health`, and `/api/auth/judge-demo` open, applies route throttling (`burst=50`, `rate=25`), explicit CORS, and JSON access logging.
- **AWS Lambda Container Image + ECR** ([backend/Dockerfile](backend/Dockerfile)): Defined in IaC (`public.ecr.aws/lambda/python:3.12` copying `app` and `atithi_solver`, `2048 MB` memory, `29 s` timeout).
- **Amazon DynamoDB** ([backend/app/storage.py](backend/app/storage.py)): Single table (`PK`, `SK`, `PAY_PER_REQUEST` + PITR) storing `CURRENT` state, immutable `VERSION#` snapshots, and `IDEMP#` keys with conditional writes on `current_version` and `owner_id` (every 400-guest version item fits under DynamoDB's 400 KB limit).
- **Amazon CloudWatch & AWS SAM** ([infra/template.yaml](infra/template.yaml)): Structured JSON logs (omitting guest PII), CloudWatch Dashboard, deploy-time `CorsAllowOrigin` parameter, and Cognito demo user parameters (`JudgeDemoUsername`, `JudgeDemoPassword` — never falling back to HS256 in `cognito` mode).

---

## 4. Measured Results (Verified Locally)

### Automated Test Suites
- **Backend (`pytest -v`):** **36 passed** in `368.35s` across pure OR solver tests, FastAPI integration tests, DynamoDB `(PK, SK)` conditional-write & `< 400 KB` (`216,449` bytes) item-size tests, optimisation workflow tests, and security tests (`401` no/expired token, `403` cross-owner & non-synthetic judge, `503`/`500` Cognito fail-closed check, `422`/`413` oversized input, `409` concurrent approval, duplicate `Idempotency-Key`, and stale `expected_version` check-in/unlock, zero guest details in logs).
- **Frontend (`vitest` + `tsc -b && vite build`):** **2 passed** (`domain.test.ts`); production Vite bundle built (`dist/assets/index-BSx75mtq.js` `169.68 kB`, `index-DKV2Q7Ru.css` `8.41 kB`).

### 5-Run Scale Benchmark (`backend/benchmarks/benchmark_solver.py`, 42 tables × 10 seats)
*(Peak memory measured via Python `tracemalloc` traced heap; native OR-Tools C++ allocations sit outside `tracemalloc`. Saved Demo Fixture `N=400`: `FEASIBLE` in `19958.5 ms`, `cold_warmth=0`.)*

| Guests | Initial Mean / Max Time | Initial Peak Python Heap | Initial Statuses (5 runs) | Repair Mean / Max Time | Repair Peak Python Heap | Repair Statuses (5 runs) |
|---|---|---|---|---|---|---|
| `100` | `1343.9 ms` / `1554.3 ms` | `0.51 MiB` | 5× `OPTIMAL` | `880.1 ms` / `1166.8 ms` | `0.39 MiB` | 5× `OPTIMAL` |
| `200` | `4920.0 ms` / `8937.2 ms` | `0.81 MiB` | 5× `OPTIMAL` | `2148.9 ms` / `2413.4 ms` | `0.82 MiB` | 5× `OPTIMAL` |
| `400` | `16824.9 ms` / `20012.2 ms` | `1.61 MiB` | 3× `OPTIMAL`, 2× `FEASIBLE` | `6192.3 ms` / `7279.7 ms` | `1.63 MiB` | 5× `OPTIMAL` |

### 3-Way Strategy Comparison (`backend/benchmarks/benchmark_comparison.py`, 400 guests, 42 tables)

| Scenario | Strategy | Status | Guests Moved | Guests Left Cold | Pref Penalties | Time (ms) |
|---|---|---|---|---|---|---|
| **Zone A Down** (T08 & T15 locked = 20) | `repair` | `OPTIMAL` | `37` | `0` | `51` | `3813.62` |
| | `full_resolve` | `OPTIMAL` | `367` | `0` | `47` | `6151.88` |
| | `single-swap greedy` (`greedy_swap`) | `FEASIBLE` | `30` | `8` | `48` | `13.60` |
| **Zone A Down** (T01 w/ elders & T08 locked = 20) | `repair` | `OPTIMAL` | `27` | `5` | `47` | `2459.73` |
| | `full_resolve` | `OPTIMAL` | `369` | `5` | `44` | `5245.42` |
| | `single-swap greedy` (`greedy_swap`) | `FEASIBLE` | `30` | `8` | `48` | `8.85` |
| **Zone A Down** (All 400 guests locked) | `repair` | `OPTIMAL` | `0` | `20` | `43` | `439.11` |
| | `full_resolve` | `OPTIMAL` | `0` | `20` | `43` | `293.47` |
| | `single-swap greedy` (`greedy_swap`) | `FEASIBLE` | `0` | `20` | `43` | `8.35` |

### Live Local End-to-End API Demo Run (from Clean Judge Demo Login using Saved Fixture)
- `GET /health` -> `ok`, OR-Tools `OPTIMAL` (`16.0 ms`)
- `POST /api/auth/judge-demo` -> `synthetic_only=True`
- `POST /api/demo/seed` -> `42` tables, `400` guests, `161` `CHECKED_IN` (`40.25%`), `cold_warmth=0`, `v1`
- `POST /api/events/heater-failure` (`zone="A"`) -> `OPTIMAL`, `29` moved, `5` cold warmth guests flagged (`v2`)
- `POST /api/proposals/cost-of-yes` (3 VIP guests) -> `fits=True`, `9` existing moved, `391` stayed, `persisted=False`
- `POST /api/proposals/approve` -> committed `v3` (`403` guests)
- `POST /api/plans/undo` -> restored from `v2`, committed `v4` (`repaired_due_to_locks=False`)

---

## 5. Known Limits

- **AWS Deployment Pending:** `aws` and `sam` CLIs are not installed locally, and cloud deployment requires explicit user approval; therefore live AWS URLs, ECR image size, and Lambda CloudWatch `Init Duration` / `Max Memory Used` are not yet measured.
- **Docker Engine Offline:** Docker Desktop's Linux engine pipe (`//./pipe/dockerDesktopLinuxEngine`) was not running during verification.
- **Browser DevTools Timeout:** Automated Chrome DevTools verification timed out waiting on the local Chrome remote-debugging approval prompt; live verification was completed via Vite proxy HTTP calls and `pytest`/`vitest`.
- **Stage 1 Optimality Proof at 95% Fill:** On some 400-guest seeds (`runs 2 and 4`), `stage1_preferences` hits the 20 s total budget with a valid `FEASIBLE` solution (`19.71 s` and `20.01 s` total including Stage 2) rather than proving `OPTIMAL`.
- **DynamoDB Re-Seed Cleanup:** `LocalJsonStateStore` clears `versions` on reset; `DynamoDBStateStore` advances `plan_version` monotonically (`DEMO_SEED` increments `current_version` rather than deleting prior immutable `VERSION#` items).

---

## 6. Local Setup Steps

```powershell
# 1. Backend (FastAPI + OR-Tools CP-SAT)
cd backend
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m pytest -v
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# 2. Frontend (React + TypeScript + Vite)
cd frontend
npm install
npm test
npm run dev -- --host 127.0.0.1 --port 5173
```
Open `http://localhost:5173` and click **Continue with Judge Demo Login (Synthetic Data Only)**.
