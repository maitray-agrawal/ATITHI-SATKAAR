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
- **Test Suites:** `32/32` backend `pytest` tests passed (`254.39s`) including security tests (`401` missing/expired JWT, `403` cross-owner & non-synthetic judge access, `422`/`413` oversized input, `409` concurrent approval & duplicate `Idempotency-Key`, and zero guest PII in logs). `2/2` frontend `vitest` tests and `tsc -b && vite build` passed.
- **5-Run Scale Benchmark (42 tables × 10 seats):**
  - `N=100`: Initial `353.5 ms` mean (5/5 `OPTIMAL`), Repair `234.6 ms` mean (5/5 `OPTIMAL`), max traced Python heap `0.51 MiB`.
  - `N=200`: Initial `3310.0 ms` mean (5/5 `OPTIMAL`), Repair `1330.9 ms` mean (5/5 `OPTIMAL`), max traced Python heap `0.82 MiB`.
  - `N=400`: Initial `12771.6 ms` mean / `19542.0 ms` max (4 `OPTIMAL`, 1 `FEASIBLE`), Repair `4223.7 ms` mean / `6243.2 ms` max (5/5 `OPTIMAL`), max traced Python heap `1.63 MiB`.
- **3-Way Comparison (400 guests, Zone A down, T08 & T15 locked = 19):**
  - `repair`: `OPTIMAL`, `39` moved, `0` cold, `52` pref penalties, `4651.39 ms`.
  - `full_resolve`: `OPTIMAL`, `348` moved, `0` cold, `47` pref penalties, `7213.85 ms`.
  - `greedy_swap`: `FEASIBLE`, `20` moved, `10` cold, `48` pref penalties, `17.85 ms`.
  - Trade-offs observed: `repair` saves all unlocked elders (`0` cold) while moving `39` guests vs `348` for `full_resolve`, whereas `greedy_swap` is ~260× faster (`17.85 ms`) but leaves `10` warmth-needing guests cold because single same-size swaps miss multi-block capacity trades; `full_resolve` achieves fewer preference penalties (`47` vs `52`) by moving more guests.
- **Live Local End-to-End Flow:** Executed via Vite proxy (`127.0.0.1:5173`) to FastAPI (`127.0.0.1:8000`) from Judge Demo login -> Seed (`400` guests, `161` checked in, `0` cold) -> Heater A fail (`27` moved, `5` locked cold flagged) -> Cost-of-a-Yes dry run (`fits=True`, `2` moved, `persisted=False`) -> Approve (`v3`, `403` guests) -> Undo (`v4`, restored from `v2`).

## 4. Cloud Status & Known Limits
Infrastructure is defined in `infra/template.yaml` (API Gateway HTTP API + Cognito JWT authorizer + Lambda 2048 MB / 29 s container image + DynamoDB `PK`/`SK` + CloudWatch + Amplify `amplify.yml`), but **has not been deployed to AWS** (`aws` and `sam` CLIs are absent locally, Docker Desktop engine was offline, and AWS deployment requires explicit approval).
