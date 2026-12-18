# ATITHI-SATKAAR (`अतिथि-सत्कार`) — Night Hardening Report

**Branch:** `night/hardening` (branched from `main` at `06d18e4`; **NOT merged into `main`**)  
**Latest Phase Commits on `night/hardening`:**
- `ba58335` — Phase 1: harden solver budgets, compare budget, family splits, and baseline label
- `3ba4e45` — Phase 2: add seeded fuzzing, double-click, stale version, undo, and edge-case tests
- `857058b` — Phase 3: tighten judge-demo SAM throttling, path/query validation, CORS, and error safety
- `bccacce` — Phase 4: add Usher Run Sheet USP to `SPEC.md` and `BeforeAfterPanel` with fixed EN/HI templates
- `3a2f2f1` — Phase 5: add skippable <3s CSS/SVG heater failure, glide, lock pulse, and warm glow animations

No AWS deployment, AWS API calls, secret modifications, file deletions, or force pushes were performed.

---

## 1. What Changed by Phase

### Phase 1: Hardening (`ba58335`)
- **20 s total solver budget & 1.2 s seating reserve ([backend/atithi_solver/solver.py](backend/atithi_solver/solver.py)):**
  - Capped `solve_seating` `effective_budget = min(20.0, float(budget_seconds))`.
  - Increased Stage 2 reserve to `stage2_reserve = min(1.2, budget_seconds * 0.15)` (reserving `1.2 s` on `20 s` runs) with a final-stage CP-SAT overhead cushion (`min(0.4, budget_seconds * 0.05)`) so Stage 1 + Stage 2 + validation stay within 20 s.
- **Single shared budget for `/api/compare` ([backend/atithi_solver/solver.py](backend/atithi_solver/solver.py), [backend/app/main.py](backend/app/main.py), [backend/app/solver.py](backend/app/solver.py), [backend/app/models.py](backend/app/models.py)):**
  - Updated `compare_strategies` and `POST /api/compare` to share one wall-clock deadline (`budget_seconds = min(settings.solver_budget_seconds, 20.0)`) across `single-swap greedy`, `repair`, and `full_resolve` (`budget_seconds` and `total_duration_ms` returned in `ComparisonResponse`), instead of allowing up to `20 s + 20 s > 29 s`.
- **Keep `ASSIGNED` guests unlocked when splitting large families ([backend/atithi_solver/solver.py](backend/atithi_solver/solver.py)):**
  - Stopped `_split_large_family` from merging unlocked (`ASSIGNED`) guests into locked (`CHECKED_IN`/`SEATED`) chunks.
  - Updated repair-mode existing-block reuse so mixed locked+unlocked chunks in families `> 10` split into separate locked (`fixed_table_id`) and unlocked (`fixed_table_id=None`) blocks, keeping `ASSIGNED` guests free to relocate.
- **Consistent `"single-swap greedy"` labeling:**
  - Added `label: str` to `StrategyComparisonEntry` / `StrategyComparisonEntryModel` (`"single-swap greedy"` for `greedy_swap`) and updated docstrings, diagnostics, [backend/benchmarks/benchmark_comparison.py](backend/benchmarks/benchmark_comparison.py), [README.md](README.md), and [docs/WRITEUP.md](docs/WRITEUP.md).

### Phase 2: Stress & Edge-Case Testing (`3ba4e45`)
- Added [backend/tests/test_phase2_resilience.py](backend/tests/test_phase2_resilience.py):
  - `test_many_seeded_scenarios_with_random_locks_and_failures_pass_validator`: fuzzes seeded `120`/`160`/`200`-guest runs (with random locks, cancellations, accessible drops, Zone A/B/both failures) plus 8 randomized `400`-guest runs from `demo_plan_400.json`; asserts every accepted plan passes `validate_seat_plan` independently and rejected solves preserve existing placements.
  - `test_double_clicks_and_stale_versions_across_mutating_endpoints`: verifies `409` on duplicate `Idempotency-Key` and stale `expected_version` across `/api/solve/initial`, `/api/events/heater-failure`, `/api/proposals/approve`, `/api/guests/{id}/cancel`, and `/api/plans/undo`.
  - `test_undo_after_checkin_preserves_new_checked_in_table_and_seat`: verifies `/api/plans/undo` preserves a guest's newly checked-in `(table_id, seat_number)`.
  - `test_both_heater_zones_failed_and_zero_free_seats_edge_cases`: verifies both Zone A + Zone B failure behavior and 0-free-seat rejection (`fits=False` dry run, `409` on approve, active plan preserved).

### Phase 3: Security (`857058b`)
- **SAM judge login throttling ([infra/template.yaml](infra/template.yaml)):**
  - Added route-level `RouteSettings` on `AtithiSatkaarHttpApi` throttling `"POST /api/auth/judge-demo"` to `ThrottlingBurstLimit: 5`, `ThrottlingRateLimit: 2` (10× tighter than default `50` / `25`). Validated via `sam validate -t infra/template.yaml --region ap-south-1` (`VALIDATE_EXIT=0`).
- **Path/query bounds, CORS, error safety ([backend/app/main.py](backend/app/main.py), [backend/app/config.py](backend/app/config.py), [backend/atithi_solver/solver.py](backend/atithi_solver/solver.py), [backend/tests/test_security.py](backend/tests/test_security.py)):**
  - Added `Path(..., min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")` on `guest_id` and `table_id` route parameters, `Query(ge=0, le=2_147_483_647)` on `seed`, and `Path(ge=1, le=1_000_000)` on `version`.
  - Enforced `http://`/`https://` scheme filtering alongside `*` exclusion in `Settings.cors_allow_origins`.
  - Caught non-validation exceptions separately in `evaluate_cost_of_yes` with generic `"Proposed update could not be validated."` messaging.

### Phase 4: USP — Usher Run Sheet (`bccacce`)
- Updated [SPEC.md](SPEC.md) first with the `USP: USHER RUN SHEET` section (`No AI, no sending, no PDF`).
- Added deterministic formatter [frontend/src/utils/usherRunSheet.ts](frontend/src/utils/usherRunSheet.ts) and UI inside [frontend/src/components/BeforeAfterPanel.tsx](frontend/src/components/BeforeAfterPanel.tsx) grouping moved guests by `(family_id, from_table, to_table)` from real solver `moved_details`, `tables`, `heater_zones_working`, and `placement_reasons`, showing `from table`, `to table`, solver `reason`, fixed English + Hindi messages, and copy buttons (`Copy EN`, `Copy HI`, `Copy Full Run Sheet`).
- Added unit tests in [frontend/src/domain.test.ts](frontend/src/domain.test.ts).

### Phase 5: Frontend Animations (`3a2f2f1`)
- Added [frontend/src/utils/animation.ts](frontend/src/utils/animation.ts), updated [frontend/src/App.tsx](frontend/src/App.tsx), [frontend/src/components/FloorMap.tsx](frontend/src/components/FloorMap.tsx), and [frontend/src/index.css](frontend/src/index.css):
  - Heater zone failure cools with an animated inline SVG snowflake (`2.2 s`).
  - Moved families glide over SVG arcs from exact measured old table tile centers to new table tile centers (`1.8 s`).
  - Tables with locked guests show a burgundy/gold lock pulse (`1.2 s × 2 = 2.4 s`).
  - Working warm tables show golden-amber warmth glow (`2.4 s`).
  - Total auto-clear animation duration is `2600 ms` (`< 3 s`), includes a **Skip animation** button, disables animations when `prefers-reduced-motion: reduce` matches (both in JS and CSS `@media`), and adds zero external libraries.

---

## 2. Real Test, Build & Security Audit Results

- **Latest Full Test & Build Run (after Phase 5 final edit):**
  - **Frontend (`vitest run`):** `5 passed` (`src/domain.test.ts`, `5.84s`).
  - **Frontend Build (`tsc -b && vite build`):** Passed in `4.01s` (`dist/index.html` `0.44 kB`, `dist/assets/index-B8smIyex.css` `11.80 kB`, `dist/assets/index-B6YyT5Jr.js` `178.71 kB`).
  - **Backend (`backend/.venv/Scripts/python.exe -m pytest -v`):** **`45 passed, 2 warnings` in `549.06s` (`0:09:09`)**, 0 failed, 0 skipped. Warnings: `StarletteDeprecationWarning` (`httpx` / `TestClient`) and `DeprecationWarning` in `mangum/adapter.py`.
- **SAM Validation (Phase 3):**
  - `sam validate -t infra/template.yaml --region ap-south-1`: exited `0` (`is a valid SAM Template`; `--lint` was not run).
- **Security Audits (Phase 3):**
  - **`pip-audit` (`--path backend\.venv\Lib\site-packages` via temporary audit venv):** `No known vulnerabilities found` (`PIP_AUDIT_EXIT=0`).
  - **`npm audit --omit=dev` (production dependencies):** `found 0 vulnerabilities`.
  - **`npm audit` (devDependencies included):** `6 vulnerabilities (3 moderate, 3 critical)` in dev-only packages (`@vitest/mocker <=4.1.11`, `vitest <=4.1.10`, `esbuild <=0.24.2`, `vite <=6.4.5`, `vite-node <=2.2.0-beta.2`, `tinypool <=2.1.1`). All require `npm audit fix --force` breaking major jumps (`vitest@5.1.2`, `vite@8.4.4`), so `package.json` was left untouched.
  - **Git history secret scan (`docker run --rm -v "${PWD}:/repo" zricethezav/gitleaks:latest detect --source="/repo" --verbose`):** `7 commits scanned (~631.60 KB) in 5.67s — no leaks found`.

---

## 3. Failures, Limitations & Open Questions / What You Must Check

1. **Unfixed Dev-Dependency `npm audit` Vulnerabilities:**
   - Decide whether to accept dev-only `vitest` (`<=4.1.10` / `tinypool`) & `vite`/`esbuild` advisories for the Vite 5 / React 18 / Vitest 2 stack, or intentionally schedule a major upgrade (`vitest@5` / `vite@8`) and re-verify compatibility.
2. **Pre-existing AWS / Cognito Deployment Blockers (Untouched on Purpose):**
   - `AWS::Cognito::UserPoolUser` (`AtithiSatkaarJudgeDemoUser` in [infra/template.yaml](infra/template.yaml)) still spawns in `FORCE_CHANGE_PASSWORD` status without a password; after stack deploy, you must run `aws cognito-idp admin-set-user-password --permanent` before `POST /api/auth/judge-demo` can succeed in `cognito` mode.
   - `AWS` CLI credentials and region are not yet configured locally, and `CorsAllowOrigin` / `JudgeDemoPassword` remain required deploy parameters.
3. **Interactive Visual Browser Spot-Check:**
   - Phase 4 (Usher Run Sheet copy buttons, Hindi typography layout) and Phase 5 (SVG family glide arcs, snowflake transition, lock pulse, Skip button, `prefers-reduced-motion`) were verified via `vitest`, TypeScript `tsc -b`, and Vite production build; run `npm run dev` with the local backend and click through **Fail heater zone** to visually confirm the 42-table responsive layout at your demo screen resolution.
4. **Open Question Recorded (Not Waited On):**
   - Before merging `night/hardening` into `main`, confirm whether you want `STRATEGY_LABELS` JSON key `label` or stage names surfaced anywhere else in documentation/video scripts, and verify you approve merging `SPEC.md`'s added `USP: USHER RUN SHEET` section into `main`.
