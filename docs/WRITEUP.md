# ATITHI-SATKAAR (अतिथि-सत्कार) — Hackathon Write-Up

**Track:** Shaadi Seating Solver  
**Tagline:** *When the plan breaks, fix the problem, not the entire plan.*

## 1. Problem & Target User
During outdoor North Indian winter weddings (Shaadis), hospitality leads manage ~400 guests seated in family blocks across 42 tables (10 seats each = 420 seats). Mid-event disruptions—heater zone failures, late VIP family arrivals, or accessibility changes—occur after many guests have already checked in or sat down (`CHECKED_IN` / `SEATED`). Re-solving from scratch scrambles hundreds of guests, while naive greedy swaps miss multi-block capacity swaps.

## 2. Two-Stage Solver Design (`atithi_solver`)
- **Stage 1 (OR-Tools CP-SAT over `x[block, table]`):** Enforces one table per active family block (`<= 10` guests; families above 10 split), table capacity (`10`), incompatible blocks apart, accessible demand `<= accessible_seat_count`, and locked blocks pinned. Objectives solve lexicographically within a `20 s` budget:
  - **Initial:** (1) fewest warmth-needing guests at cold tables -> (2) fewest preference penalties.
  - **Repair:** (1) fewest warmth-needing guests at cold tables -> (2) fewest existing guests moved -> (3) fewest preference penalties.
- **Stage 2 (Deterministic Seat Matching) & Independent Validator:** Unmoved guests keep their exact seats when feasible without blocking accessible seats; non-accessible guests fill standard seats first. An independent validator (`validate_seat_plan`) verifies all 8 hard constraints before committing; failed solves never overwrite a valid plan.
- **Operational Workflows:**
  - *Heater Failure:* Marks zone `A` or `B` down, runs repair, and flags locked warmth-needing guests left cold for human single-guest unlock.
  - *Cost of a Yes:* Dry-runs a proposed late family in memory (zero DB writes) reporting `fits`, `existing_guests_moved`, `stayed`, `warmth_impact_delta`, and blocking constraints until `Approve` or `Reject`.
  - *Cancellation & Undo:* Cancellation frees the seat and moves nobody unless asked. `Undo` restores a prior version while pinning any newly locked guests.

## 3. Verified Measurements
- **Test Suites:** `36/36` backend `pytest` tests passed (`368.35s`) including DynamoDB `< 400 KB` (`216,449` bytes) item-size check and security tests (`401` missing/expired JWT, `403` cross-owner & non-synthetic judge access, `503`/`500` Cognito fail-closed check, `422`/`413` oversized input, `409` concurrent approval, duplicate `Idempotency-Key`, and stale `expected_version` check-in/unlock, with zero guest PII in logs). `2/2` frontend `vitest` tests and `tsc -b && vite build` passed.
- **5-Run Scale Benchmark (42 tables × 10 seats, peak Python heap via `tracemalloc`; C++ RSS excluded):**
  - `N=100`: Initial `1343.9 ms` mean / `1554.3 ms` max (5/5 `OPTIMAL`), Repair `880.1 ms` mean / `1166.8 ms` max (5/5 `OPTIMAL`), max Python heap `0.51 MiB`.
  - `N=200`: Initial `4920.0 ms` mean / `8937.2 ms` max (5/5 `OPTIMAL`), Repair `2148.9 ms` mean / `2413.4 ms` max (5/5 `OPTIMAL`), max Python heap `0.82 MiB`.
  - `N=400`: Initial `16824.9 ms` mean / `20012.2 ms` max (3 `OPTIMAL`, 2 `FEASIBLE`), Repair `6192.3 ms` mean / `7279.7 ms` max (5/5 `OPTIMAL`), max Python heap `1.63 MiB`.
- **3-Way Comparison (400 guests from saved fixture `demo_plan_400.json`, Zone A down, T08 & T15 locked = 20):**
  - `repair`: `OPTIMAL`, `37` moved, `0` cold, `51` pref penalties, `3813.62 ms`.
  - `full_resolve`: `OPTIMAL`, `367` moved, `0` cold, `47` pref penalties, `6151.88 ms`.
  - `single-swap greedy` (`greedy_swap`): `FEASIBLE`, `30` moved, `8` cold, `48` pref penalties, `13.60 ms`.
  - Trade-offs observed: `repair` saves all unlocked elders (`0` cold) while moving `37` guests vs `367` for `full_resolve`, whereas `single-swap greedy` is ~280× faster (`13.60 ms`) but leaves `8` warmth-needing guests cold because single same-size swaps miss multi-block capacity trades; `full_resolve` achieves fewer preference penalties (`47` vs `51`) by moving more guests.
- **Live Local End-to-End Flow:** Executed via FastAPI `TestClient` from Judge Demo login -> Seed (`400` guests, `161` checked in, `0` cold, `v1`) -> Heater A fail (`OPTIMAL`, `29` moved, `5` locked cold flagged, `v2`) -> Cost-of-a-Yes dry run (`fits=True`, `9` moved, `391` stayed, `persisted=False`) -> Approve (`v3`, `403` guests) -> Undo (`v4`, restored from `v2`).

## 4. Cloud Status & Known Limits
Infrastructure is defined in `infra/template.yaml` (API Gateway HTTP API + Cognito JWT authorizer + Lambda 2048 MB / 29 s container image + DynamoDB `PK`/`SK` + CloudWatch + Amplify `amplify.yml`), but **has not been deployed to AWS** (`aws` and `sam` CLIs are absent locally, Docker Desktop engine was offline, and AWS deployment requires explicit approval).
