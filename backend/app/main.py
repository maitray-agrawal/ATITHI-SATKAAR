from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timezone
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Path, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from mangum import Mangum
from ortools.sat.python import cp_model
from pydantic import BaseModel
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .auth import CallerIdentity, get_caller_identity, issue_judge_demo_credentials
from .config import settings
from .models import (
    AddLateFamilyRequest,
    ApproveProposalRequest,
    CancelGuestRequest,
    ComparisonResponse,
    CostOfYesResponse,
    DisruptionRequest,
    EventState,
    Guest,
    GuestStateUpdateRequest,
    HeaterFailureRequest,
    HeaterZoneUpdateRequest,
    PlanVersionSummary,
    RejectProposalRequest,
    RejectProposalResponse,
    SolveActionRequest,
    SolveResult,
    TableAccessibilityUpdateRequest,
    UndoPlanRequest,
    UnlockGuestRequest,
)
from .solver import (
    from_pure_guest,
    run_cost_of_yes_dry_run,
    run_strategy_comparison,
    run_undo_respecting_locks,
    solve_seating,
)
from .storage import (
    DuplicateSubmissionError,
    OwnershipError,
    StateStore,
    VersionConflictError,
    build_state_store,
    default_event_id_for_owner,
)


class CloudWatchJsonFormatter(logging.Formatter):
    """Emit structured JSON logs without guest PII or details."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "service": settings.resource_slug,
            "message": record.getMessage(),
        }
        extra = getattr(record, "cw_fields", None)
        if isinstance(extra, dict):
            payload.update(extra)
        return json.dumps(payload, ensure_ascii=False)


logger = logging.getLogger("atithi_satkaar")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(CloudWatchJsonFormatter())
    logger.addHandler(_handler)
logger.setLevel(logging.INFO)


class _PayloadTooLargeError(Exception):
    """Internal signal when streamed HTTP body exceeds max_bytes."""


class MaxRequestSizeMiddleware:
    """Pure ASGI middleware to reject oversized HTTP payloads before parsing."""

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = dict(scope.get("headers") or [])
        raw_len = headers.get(b"content-length")
        if raw_len is not None:
            try:
                if int(raw_len) > self.max_bytes:
                    resp = JSONResponse(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        content={"detail": "Request payload exceeds maximum allowed size."},
                    )
                    await resp(scope, receive, send)
                    return
            except ValueError:
                resp = JSONResponse(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    content={"detail": "Invalid Content-Length header."},
                )
                await resp(scope, receive, send)
                return

        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise _PayloadTooLargeError()
            return message

        try:
            await self.app(scope, limited_receive, send)
        except _PayloadTooLargeError:
            resp = JSONResponse(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                content={"detail": "Request payload exceeds maximum allowed size."},
            )
            await resp(scope, receive, send)


EVENT_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
IDEMP_KEY_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


def _resolve_event_id(event_id: str | None, caller: CallerIdentity) -> str:
    if event_id is None:
        return default_event_id_for_owner(caller.owner_id)
    if not EVENT_ID_PATTERN.match(event_id):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid event_id format.",
        )
    return event_id


def _enforce_idempotency(
    store: StateStore,
    event_id: str,
    caller: CallerIdentity,
    idempotency_key: str | None,
) -> None:
    if idempotency_key is None:
        return
    if not IDEMP_KEY_PATTERN.match(idempotency_key):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid Idempotency-Key format.",
        )
    store.register_idempotency_key(event_id, caller.owner_id, idempotency_key)


def _check_expected_version(state: EventState, expected_version: int | None) -> None:
    if expected_version is not None and expected_version != state.plan_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Stale plan version: expected {expected_version}, current is {state.plan_version}.",
        )


def _build_proposed_guests(state: EventState, payload: AddLateFamilyRequest) -> list[Guest]:
    next_num = len(state.guests) + 1
    new_guests: list[Guest] = []
    for idx, name in enumerate(payload.guest_names):
        gid = f"G{next_num + idx:03d}"
        new_guests.append(
            Guest(
                id=gid,
                name=name.strip() or f"Guest {gid}",
                family_id=payload.family_id.strip(),
                needs_warmth=payload.needs_warmth,
                needs_accessible_seat=payload.needs_accessible_seat if idx == 0 else False,
                incompatible_with=list(payload.incompatible_with) if idx == 0 else [],
                preferred_with=list(payload.preferred_with) if idx == 0 else [],
                preferred_zone=payload.preferred_zone,
                state="ASSIGNED",
            )
        )
    return new_guests


class SolveResponse(BaseModel):
    state: EventState
    result: SolveResult


class UndoPlanResponse(BaseModel):
    state: EventState
    restored_from_version: int
    repaired_due_to_locks: bool
    respected_locked_guest_ids: list[str]
    result: SolveResult


def create_app(store: StateStore | None = None) -> FastAPI:
    app_store = store or build_state_store()

    app = FastAPI(
        title=settings.app_name,
        description="Winter Event Resilience & Intelligent Seating System — Shaadi Seating Solver",
        version="1.0.0",
    )

    app.add_middleware(MaxRequestSizeMiddleware, max_bytes=settings.max_request_bytes)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_allow_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
    )

    @app.exception_handler(OwnershipError)
    async def ownership_exception_handler(_request: Request, exc: OwnershipError) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_403_FORBIDDEN, content={"detail": str(exc)})

    @app.exception_handler(VersionConflictError)
    async def conflict_exception_handler(_request: Request, exc: VersionConflictError) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_409_CONFLICT, content={"detail": str(exc)})

    @app.exception_handler(DuplicateSubmissionError)
    async def dup_exception_handler(_request: Request, exc: DuplicateSubmissionError) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_409_CONFLICT, content={"detail": str(exc)})

    @app.exception_handler(Exception)
    async def safe_unhandled_exception_handler(_request: Request, _exc: Exception) -> JSONResponse:
        logger.error("Unhandled API error", extra={"cw_fields": {"action": "unhandled_error"}})
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Internal server error."},
        )

    def _solve_trivial_ortools_health() -> dict[str, Any]:
        t0 = time.monotonic()
        model = cp_model.CpModel()
        x = model.NewBoolVar("x")
        y = model.NewBoolVar("y")
        model.Add(x + y <= 1)
        model.Maximize(2 * x + y)
        solver = cp_model.CpSolver()
        raw_status = solver.Solve(model)
        solve_ms = round((time.monotonic() - t0) * 1000.0, 2)
        status_name = solver.StatusName(raw_status)
        return {
            "status": "ok" if raw_status == cp_model.OPTIMAL else "degraded",
            "product": settings.app_name,
            "resource_slug": settings.resource_slug,
            "solver_budget_seconds": settings.solver_budget_seconds,
            "storage_backend": settings.storage_backend,
            "auth_mode": settings.auth_mode,
            "ortools": {
                "status": status_name,
                "objective": int(solver.ObjectiveValue())
                if raw_status in (cp_model.OPTIMAL, cp_model.FEASIBLE)
                else None,
                "x": int(solver.Value(x))
                if raw_status in (cp_model.OPTIMAL, cp_model.FEASIBLE)
                else None,
                "solve_ms": solve_ms,
            },
        }

    @app.get("/health")
    @app.get("/api/health")
    def health() -> dict[str, Any]:
        payload = _solve_trivial_ortools_health()
        logger.info(
            "Health check completed",
            extra={
                "cw_fields": {
                    "action": "health",
                    "status": payload["status"],
                    "ortools_status": payload["ortools"]["status"],
                    "solve_ms": payload["ortools"]["solve_ms"],
                }
            },
        )
        return payload

    @app.post("/api/auth/judge-demo")
    def judge_demo_login() -> dict[str, Any]:
        """Issue a synthetic-only expiring token for hackathon judges."""
        creds = issue_judge_demo_credentials()
        logger.info("Judge demo token issued", extra={"cw_fields": {"action": "judge_demo_login"}})
        return creds

    @app.get("/api/state", response_model=EventState)
    def get_state(
        event_id: str | None = Query(default=None),
        caller: CallerIdentity = Depends(get_caller_identity),
    ) -> EventState:
        eid = _resolve_event_id(event_id, caller)
        return app_store.load_state(
            eid, caller.owner_id, is_judge_demo=caller.is_judge_demo
        )

    @app.get("/api/plans/versions", response_model=list[PlanVersionSummary])
    def list_plan_versions(
        event_id: str | None = Query(default=None),
        caller: CallerIdentity = Depends(get_caller_identity),
    ) -> list[PlanVersionSummary]:
        eid = _resolve_event_id(event_id, caller)
        app_store.load_state(eid, caller.owner_id, is_judge_demo=caller.is_judge_demo)
        return app_store.list_versions(eid, caller.owner_id)

    @app.get("/api/plans/versions/{version}", response_model=EventState)
    def get_plan_version(
        version: int = Path(..., ge=1, le=1_000_000),
        event_id: str | None = Query(default=None),
        caller: CallerIdentity = Depends(get_caller_identity),
    ) -> EventState:
        eid = _resolve_event_id(event_id, caller)
        app_store.load_state(eid, caller.owner_id, is_judge_demo=caller.is_judge_demo)
        snap = app_store.load_version(eid, version, caller.owner_id)
        if snap is None:
            raise HTTPException(status_code=404, detail="Plan version not found.")
        return snap

    @app.post("/api/reset", response_model=EventState)
    def reset_state(
        seed: int = Query(default=2026, ge=0, le=2_147_483_647),
        event_id: str | None = Query(default=None),
        caller: CallerIdentity = Depends(get_caller_identity),
    ) -> EventState:
        eid = _resolve_event_id(event_id, caller)
        state = app_store.reset_state(eid, caller.owner_id, seed=seed)
        logger.info("Event reset", extra={"cw_fields": {"action": "reset", "event_id": eid}})
        return state

    @app.post("/api/demo/seed", response_model=SolveResponse)
    def seed_demo_wedding(
        seed: int = Query(default=2026, ge=0, le=2_147_483_647),
        event_id: str | None = Query(default=None),
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
        caller: CallerIdentity = Depends(get_caller_identity),
    ) -> SolveResponse:
        import atithi_solver
        from atithi_solver.reasons import build_placement_reasons

        eid = _resolve_event_id(event_id, caller)
        current_state = app_store.load_state(
            eid, caller.owner_id, is_judge_demo=caller.is_judge_demo
        )
        _enforce_idempotency(app_store, eid, caller, idempotency_key)
        expected_version = current_state.plan_version

        from .models import Table as ApiTable
        from .solver import convert_solve_result, to_pure_guest, to_pure_table

        if seed == 2026:
            fixture_event, fixture_res = atithi_solver.load_solved_demo_fixture()
            api_tables = [
                ApiTable(
                    id=t.id,
                    name=t.name,
                    heater_zone=t.heater_zone,
                    accessible_seat_count=t.accessible_seat_count,
                    capacity=t.capacity,
                )
                for t in fixture_event.tables
            ]
            api_guests = [from_pure_guest(pg) for pg in fixture_event.guests]
            result = convert_solve_result(fixture_res)
            solved_state = EventState(
                event_id=eid,
                owner_id=caller.owner_id,
                is_synthetic=True,
                heater_zones_working=dict(fixture_event.heater_zones_working),
                tables=api_tables,
                guests=api_guests,
                plan_version=expected_version,
                previous_version=current_state.previous_version,
                has_valid_plan=True,
                last_solve=result,
            )
        else:
            pure_seed = atithi_solver.generate_seeded_dataset(
                num_guests=400, warmth_count=40, seed=seed
            )
            fresh = EventState(
                event_id=eid,
                owner_id=caller.owner_id,
                is_synthetic=True,
                heater_zones_working={"A": True, "B": True},
                tables=[
                    ApiTable(
                        id=t.id,
                        name=t.name,
                        heater_zone=t.heater_zone,
                        accessible_seat_count=t.accessible_seat_count,
                        capacity=t.capacity,
                    )
                    for t in pure_seed.tables
                ],
                guests=[from_pure_guest(pg) for pg in pure_seed.guests],
                plan_version=expected_version,
                previous_version=current_state.previous_version,
                has_valid_plan=False,
            )
            solved_state, result = solve_seating(
                fresh,
                mode="initial",
                budget_seconds=settings.solver_budget_seconds,
            )
            if solved_state is None or not result.accepted:
                raise HTTPException(status_code=500, detail="Unable to seed demo wedding.")

        by_block: dict[str, list[Guest]] = {}
        for g in solved_state.guests:
            bid = g.block_id or g.family_id
            by_block.setdefault(bid, []).append(g)

        checked_in_count = 0
        target_checked_in = int(round(len(solved_state.guests) * 0.40))
        for bid in sorted(by_block.keys()):
            if checked_in_count >= target_checked_in:
                break
            for g in by_block[bid]:
                g.state = "CHECKED_IN"
                checked_in_count += 1

        pure_solved_guests = [to_pure_guest(g) for g in solved_state.guests]
        pure_tables = [to_pure_table(t) for t in solved_state.tables]
        refreshed_reasons = build_placement_reasons(
            pure_solved_guests,
            pure_solved_guests,
            pure_tables,
            solved_state.heater_zones_working,
        )
        solved_state.placement_reasons = {
            gid: list(pr.reasons) for gid, pr in refreshed_reasons.items()
        }

        if result.metrics is not None:
            result.metrics.locked_guests = checked_in_count
            result.metrics.locked_blocks = sum(
                1 for members in by_block.values() if any(m.is_locked for m in members)
            )

        saved = app_store.commit_version(
            solved_state,
            expected_version=expected_version,
            action="DEMO_SEED",
            caller_owner_id=caller.owner_id,
        )
        logger.info(
            "Demo wedding seeded",
            extra={
                "cw_fields": {
                    "action": "demo_seed",
                    "event_id": eid,
                    "plan_version": saved.plan_version,
                    "locked_count": checked_in_count,
                }
            },
        )
        return SolveResponse(state=saved, result=result)

    @app.post("/api/solve/initial", response_model=SolveResponse)
    def run_initial_solve(
        payload: SolveActionRequest = SolveActionRequest(),
        event_id: str | None = Query(default=None),
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
        caller: CallerIdentity = Depends(get_caller_identity),
    ) -> SolveResponse:
        eid = _resolve_event_id(event_id, caller)
        state = app_store.load_state(eid, caller.owner_id, is_judge_demo=caller.is_judge_demo)
        _check_expected_version(state, payload.expected_version)
        _enforce_idempotency(app_store, eid, caller, idempotency_key)

        expected_version = state.plan_version
        new_state, result = solve_seating(
            state,
            mode="initial",
            budget_seconds=settings.solver_budget_seconds,
        )
        logger.info(
            "Initial solve completed",
            extra={
                "cw_fields": {
                    "action": "solve_initial",
                    "event_id": eid,
                    "overall_status": result.overall_status,
                    "accepted": result.accepted,
                    "duration_ms": result.total_duration_ms,
                }
            },
        )
        if new_state is not None and result.accepted:
            saved = app_store.commit_version(
                new_state,
                expected_version=expected_version,
                action="SOLVE_INITIAL",
                caller_owner_id=caller.owner_id,
            )
            return SolveResponse(state=saved, result=result)

        state.last_solve = result
        saved = app_store.save_state(state, caller_owner_id=caller.owner_id)
        return SolveResponse(state=saved, result=result)

    @app.post("/api/solve/repair", response_model=SolveResponse)
    def run_repair_solve(
        payload: SolveActionRequest = SolveActionRequest(),
        event_id: str | None = Query(default=None),
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
        caller: CallerIdentity = Depends(get_caller_identity),
    ) -> SolveResponse:
        eid = _resolve_event_id(event_id, caller)
        state = app_store.load_state(eid, caller.owner_id, is_judge_demo=caller.is_judge_demo)
        if not state.has_valid_plan:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No valid baseline plan exists yet. Run initial solve first.",
            )
        _check_expected_version(state, payload.expected_version)
        _enforce_idempotency(app_store, eid, caller, idempotency_key)

        expected_version = state.plan_version
        new_state, result = solve_seating(
            state,
            mode="repair",
            budget_seconds=settings.solver_budget_seconds,
        )
        logger.info(
            "Repair solve completed",
            extra={
                "cw_fields": {
                    "action": "solve_repair",
                    "event_id": eid,
                    "overall_status": result.overall_status,
                    "accepted": result.accepted,
                    "duration_ms": result.total_duration_ms,
                }
            },
        )
        if new_state is not None and result.accepted:
            saved = app_store.commit_version(
                new_state,
                expected_version=expected_version,
                action="SOLVE_REPAIR",
                caller_owner_id=caller.owner_id,
            )
            return SolveResponse(state=saved, result=result)

        state.last_solve = result
        saved = app_store.save_state(state, caller_owner_id=caller.owner_id)
        return SolveResponse(state=saved, result=result)

    @app.post("/api/events/heater-failure", response_model=SolveResponse)
    def handle_heater_failure(
        payload: HeaterFailureRequest,
        event_id: str | None = Query(default=None),
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
        caller: CallerIdentity = Depends(get_caller_identity),
    ) -> SolveResponse:
        eid = _resolve_event_id(event_id, caller)
        state = app_store.load_state(eid, caller.owner_id, is_judge_demo=caller.is_judge_demo)
        if not state.has_valid_plan:
            raise HTTPException(
                status_code=400,
                detail="Run Initial Solve before simulating heater failure.",
            )
        _check_expected_version(state, payload.expected_version)
        _enforce_idempotency(app_store, eid, caller, idempotency_key)

        expected_version = state.plan_version
        state.heater_zones_working[payload.zone] = False

        new_state, result = solve_seating(
            state,
            mode="repair",
            budget_seconds=settings.solver_budget_seconds,
        )
        logger.info(
            "Heater failure repair completed",
            extra={
                "cw_fields": {
                    "action": "heater_failure",
                    "event_id": eid,
                    "zone": payload.zone,
                    "overall_status": result.overall_status,
                    "accepted": result.accepted,
                    "flagged_count": len(result.flagged_locked_warmth_guests),
                }
            },
        )
        if new_state is not None and result.accepted:
            saved = app_store.commit_version(
                new_state,
                expected_version=expected_version,
                action=f"HEATER_FAILURE_{payload.zone}",
                caller_owner_id=caller.owner_id,
            )
            return SolveResponse(state=saved, result=result)

        state.last_solve = result
        saved = app_store.save_state(state, caller_owner_id=caller.owner_id)
        return SolveResponse(state=saved, result=result)

    @app.post("/api/proposals/cost-of-yes", response_model=CostOfYesResponse)
    def cost_of_yes_dry_run(
        payload: AddLateFamilyRequest,
        event_id: str | None = Query(default=None),
        caller: CallerIdentity = Depends(get_caller_identity),
    ) -> CostOfYesResponse:
        eid = _resolve_event_id(event_id, caller)
        state = app_store.load_state(eid, caller.owner_id, is_judge_demo=caller.is_judge_demo)
        if not state.has_valid_plan:
            raise HTTPException(
                status_code=400,
                detail="Run Initial Solve before running Cost-of-a-Yes dry run.",
            )
        proposed = _build_proposed_guests(state, payload)
        return run_cost_of_yes_dry_run(
            state,
            proposed,
            budget_seconds=settings.solver_budget_seconds,
        )

    @app.post("/api/proposals/approve", response_model=SolveResponse)
    def approve_proposal(
        payload: ApproveProposalRequest,
        event_id: str | None = Query(default=None),
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
        caller: CallerIdentity = Depends(get_caller_identity),
    ) -> SolveResponse:
        eid = _resolve_event_id(event_id, caller)
        state = app_store.load_state(eid, caller.owner_id, is_judge_demo=caller.is_judge_demo)
        if not state.has_valid_plan:
            raise HTTPException(status_code=400, detail="No active valid plan to amend.")
        _check_expected_version(state, payload.expected_version)
        _enforce_idempotency(app_store, eid, caller, idempotency_key)

        expected_version = state.plan_version
        proposed = _build_proposed_guests(state, payload.proposal)
        candidate_input = state.model_copy(
            update={"guests": [*state.guests, *proposed]}
        )
        new_state, result = solve_seating(
            candidate_input,
            mode="repair",
            budget_seconds=settings.solver_budget_seconds,
        )
        if new_state is None or not result.accepted:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot approve proposal ({result.overall_status}).",
            )

        saved = app_store.commit_version(
            new_state,
            expected_version=expected_version,
            action="PROPOSAL_APPROVED",
            caller_owner_id=caller.owner_id,
        )
        logger.info(
            "Proposal approved",
            extra={
                "cw_fields": {
                    "action": "approve_proposal",
                    "event_id": eid,
                    "plan_version": saved.plan_version,
                }
            },
        )
        return SolveResponse(state=saved, result=result)

    @app.post("/api/proposals/reject", response_model=RejectProposalResponse)
    def reject_proposal(
        payload: RejectProposalRequest,
        _caller: CallerIdentity = Depends(get_caller_identity),
    ) -> RejectProposalResponse:
        return RejectProposalResponse(
            rejected=True,
            plan_updated=False,
            family_id=payload.family_id,
            reason=payload.reason,
        )

    @app.post("/api/guests/{guest_id}/cancel", response_model=EventState)
    def cancel_guest(
        guest_id: str = Path(..., min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$"),
        payload: CancelGuestRequest = CancelGuestRequest(),
        event_id: str | None = Query(default=None),
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
        caller: CallerIdentity = Depends(get_caller_identity),
    ) -> EventState:
        eid = _resolve_event_id(event_id, caller)
        state = app_store.load_state(eid, caller.owner_id, is_judge_demo=caller.is_judge_demo)
        _check_expected_version(state, payload.expected_version)
        _enforce_idempotency(app_store, eid, caller, idempotency_key)

        expected_version = state.plan_version
        guest = next((g for g in state.guests if g.id == guest_id), None)
        if guest is None:
            raise HTTPException(status_code=404, detail="Guest not found.")

        guest.state = "CANCELLED"
        guest.table_id = None
        guest.seat_number = None
        guest.block_id = None

        if payload.run_repair and state.has_valid_plan:
            repaired_state, result = solve_seating(
                state,
                mode="repair",
                budget_seconds=settings.solver_budget_seconds,
            )
            if repaired_state is not None and result.accepted:
                return app_store.commit_version(
                    repaired_state,
                    expected_version=expected_version,
                    action="CANCEL_WITH_REPAIR",
                    caller_owner_id=caller.owner_id,
                )

        return app_store.commit_version(
            state,
            expected_version=expected_version,
            action="CANCEL_GUEST",
            caller_owner_id=caller.owner_id,
        )

    @app.post("/api/plans/undo", response_model=UndoPlanResponse)
    def undo_plan(
        payload: UndoPlanRequest = UndoPlanRequest(),
        event_id: str | None = Query(default=None),
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
        caller: CallerIdentity = Depends(get_caller_identity),
    ) -> UndoPlanResponse:
        eid = _resolve_event_id(event_id, caller)
        current_state = app_store.load_state(
            eid, caller.owner_id, is_judge_demo=caller.is_judge_demo
        )
        if current_state.plan_version <= 1:
            raise HTTPException(
                status_code=400,
                detail="No previous committed plan version available to undo to.",
            )
        _check_expected_version(current_state, payload.expected_version)
        _enforce_idempotency(app_store, eid, caller, idempotency_key)

        target_ver = payload.target_version or current_state.previous_version or (
            current_state.plan_version - 1
        )
        target_state = app_store.load_version(eid, target_ver, caller.owner_id)
        if target_state is None:
            raise HTTPException(status_code=404, detail="Plan version not found.")

        expected_version = current_state.plan_version
        restored_state, result, repaired_due_to_locks = run_undo_respecting_locks(
            current_state,
            target_state,
            budget_seconds=settings.solver_budget_seconds,
        )
        if restored_state is None or not result.accepted:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot undo to target version while respecting current locks.",
            )

        locked_ids = [g.id for g in current_state.guests if g.is_active and g.is_locked]
        saved = app_store.commit_version(
            restored_state,
            expected_version=expected_version,
            action=f"UNDO_TO_V{target_ver}",
            caller_owner_id=caller.owner_id,
        )
        logger.info(
            "Plan undo committed",
            extra={
                "cw_fields": {
                    "action": "undo",
                    "event_id": eid,
                    "restored_from": target_ver,
                    "new_version": saved.plan_version,
                    "repaired_due_to_locks": repaired_due_to_locks,
                }
            },
        )
        return UndoPlanResponse(
            state=saved,
            restored_from_version=target_ver,
            repaired_due_to_locks=repaired_due_to_locks,
            respected_locked_guest_ids=locked_ids,
            result=result,
        )

    @app.post("/api/compare", response_model=ComparisonResponse)
    def compare_solvers(
        event_id: str | None = Query(default=None),
        caller: CallerIdentity = Depends(get_caller_identity),
    ) -> ComparisonResponse:
        eid = _resolve_event_id(event_id, caller)
        state = app_store.load_state(eid, caller.owner_id, is_judge_demo=caller.is_judge_demo)
        return run_strategy_comparison(
            state,
            budget_seconds=min(settings.solver_budget_seconds, 20.0),
        )

    @app.patch("/api/guests/{guest_id}/state", response_model=EventState)
    def update_guest_state(
        guest_id: str = Path(..., min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$"),
        payload: GuestStateUpdateRequest = ...,
        event_id: str | None = Query(default=None),
        caller: CallerIdentity = Depends(get_caller_identity),
    ) -> EventState:
        eid = _resolve_event_id(event_id, caller)
        state = app_store.load_state(eid, caller.owner_id, is_judge_demo=caller.is_judge_demo)
        _check_expected_version(state, payload.expected_version)
        expected_version = state.plan_version
        guest = next((g for g in state.guests if g.id == guest_id), None)
        if guest is None:
            raise HTTPException(status_code=404, detail="Guest not found.")

        if guest.is_locked and payload.state == "ASSIGNED":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Locked guest must be unlocked one guest at a time via /unlock.",
            )

        if payload.state in ("CHECKED_IN", "SEATED"):
            target_table = payload.table_id or guest.table_id
            if not target_table or not any(t.id == target_table for t in state.tables):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Cannot mark guest CHECKED_IN or SEATED without an assigned table.",
                )
            guest.table_id = target_table
            if payload.seat_number is not None:
                guest.seat_number = payload.seat_number
        elif payload.state == "CANCELLED":
            guest.table_id = None
            guest.seat_number = None
            guest.block_id = None

        guest.state = payload.state
        return app_store.save_state(
            state,
            caller_owner_id=caller.owner_id,
            expected_version=expected_version,
        )

    @app.post("/api/guests/{guest_id}/unlock", response_model=EventState)
    def unlock_single_guest(
        guest_id: str = Path(..., min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$"),
        payload: UnlockGuestRequest = ...,
        event_id: str | None = Query(default=None),
        caller: CallerIdentity = Depends(get_caller_identity),
    ) -> EventState:
        """Unlock exactly one CHECKED_IN or SEATED guest back to ASSIGNED."""
        eid = _resolve_event_id(event_id, caller)
        state = app_store.load_state(eid, caller.owner_id, is_judge_demo=caller.is_judge_demo)
        _check_expected_version(state, payload.expected_version)
        expected_version = state.plan_version
        guest = next((g for g in state.guests if g.id == guest_id), None)
        if guest is None:
            raise HTTPException(status_code=404, detail="Guest not found.")
        if not guest.is_locked:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Guest is not locked.",
            )

        guest.state = "ASSIGNED"
        saved = app_store.save_state(
            state,
            caller_owner_id=caller.owner_id,
            expected_version=expected_version,
        )
        logger.info("Single guest unlocked", extra={"cw_fields": {"action": "unlock", "event_id": eid}})
        return saved

    @app.patch("/api/heater-zones", response_model=EventState)
    def update_heater_zones(
        payload: HeaterZoneUpdateRequest,
        event_id: str | None = Query(default=None),
        caller: CallerIdentity = Depends(get_caller_identity),
    ) -> EventState:
        eid = _resolve_event_id(event_id, caller)
        state = app_store.load_state(eid, caller.owner_id, is_judge_demo=caller.is_judge_demo)
        state.heater_zones_working.update(payload.heater_zones_working)
        logger.info(
            "Heater zones updated",
            extra={"cw_fields": {"action": "heater_zones", "event_id": eid, "zones": state.heater_zones_working}},
        )
        return app_store.save_state(state, caller_owner_id=caller.owner_id)

    @app.patch("/api/tables/{table_id}/accessibility", response_model=EventState)
    def update_table_accessibility(
        table_id: str = Path(..., min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$"),
        payload: TableAccessibilityUpdateRequest = ...,
        event_id: str | None = Query(default=None),
        caller: CallerIdentity = Depends(get_caller_identity),
    ) -> EventState:
        eid = _resolve_event_id(event_id, caller)
        state = app_store.load_state(eid, caller.owner_id, is_judge_demo=caller.is_judge_demo)
        table = next((t for t in state.tables if t.id == table_id), None)
        if table is None:
            raise HTTPException(status_code=404, detail="Table not found.")
        if payload.accessible_seat_count > table.capacity:
            raise HTTPException(
                status_code=400,
                detail="accessible_seat_count cannot exceed table capacity.",
            )
        table.accessible_seat_count = payload.accessible_seat_count
        return app_store.save_state(state, caller_owner_id=caller.owner_id)

    @app.post("/api/guests/late-family", response_model=EventState)
    def add_late_family(
        payload: AddLateFamilyRequest,
        event_id: str | None = Query(default=None),
        caller: CallerIdentity = Depends(get_caller_identity),
    ) -> EventState:
        eid = _resolve_event_id(event_id, caller)
        state = app_store.load_state(eid, caller.owner_id, is_judge_demo=caller.is_judge_demo)
        if len(state.guests) + len(payload.guest_names) > 500:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Maximum guest list size exceeded.",
            )
        new_guests = _build_proposed_guests(state, payload)
        state.guests.extend(new_guests)
        return app_store.save_state(state, caller_owner_id=caller.owner_id)

    @app.post("/api/disruptions/simulate", response_model=SolveResponse | EventState)
    def simulate_disruption(
        payload: DisruptionRequest,
        event_id: str | None = Query(default=None),
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
        caller: CallerIdentity = Depends(get_caller_identity),
    ) -> Any:
        eid = _resolve_event_id(event_id, caller)
        state = app_store.load_state(eid, caller.owner_id, is_judge_demo=caller.is_judge_demo)
        if not state.has_valid_plan:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Run Initial Solve first so there is a live plan to disrupt.",
            )
        _check_expected_version(state, payload.expected_version)
        _enforce_idempotency(app_store, eid, caller, idempotency_key)
        expected_version = state.plan_version

        if payload.scenario == "heater_zone_a_failure":
            if not any(g.is_locked for g in state.guests if g.is_active):
                zone_a_tables = [t.id for t in state.tables if t.heater_zone == "A"][:2]
                zone_b_tables = [t.id for t in state.tables if t.heater_zone == "B"][:2]
                courtyard_tables = [t.id for t in state.tables if t.heater_zone == "none"][:1]
                checked_in_tables = set(zone_a_tables)
                seated_tables = set(zone_b_tables + courtyard_tables)
                for g in state.guests:
                    if g.is_active and g.table_id in checked_in_tables:
                        g.state = "CHECKED_IN"
                    elif g.is_active and g.table_id in seated_tables:
                        g.state = "SEATED"
            state.heater_zones_working["A"] = False
        elif payload.scenario == "heater_zone_b_failure":
            state.heater_zones_working["B"] = False
        elif payload.scenario == "both_heaters_restore":
            state.heater_zones_working["A"] = True
            state.heater_zones_working["B"] = True
        elif payload.scenario == "late_vip_arrivals":
            active_count = sum(1 for g in state.guests if g.is_active)
            total_cap = sum(t.capacity for t in state.tables)
            if active_count + 4 > total_cap:
                raise HTTPException(
                    status_code=400,
                    detail="Insufficient hall seat capacity for 4 additional late arrivals.",
                )
            next_num = len(state.guests) + 1
            fam = f"FAM-LATE-{state.plan_version + 1}"
            for i in range(4):
                gid = f"G{next_num + i:03d}"
                state.guests.append(
                    Guest(
                        id=gid,
                        name=f"Late Elder {i + 1}",
                        family_id=fam,
                        needs_warmth=True,
                        needs_accessible_seat=(i == 0),
                        preferred_zone="B",
                        state="ASSIGNED",
                    )
                )
        elif payload.scenario == "table_accessibility_drop":
            zone_a_tables = [t for t in state.tables if t.heater_zone == "A"]
            target = zone_a_tables[-1] if zone_a_tables else state.tables[0]
            target.accessible_seat_count = 0
        elif payload.scenario == "family_cancellations":
            zone_b_ids = {t.id for t in state.tables if t.heater_zone == "B"}
            cancelled_fam = None
            for g in state.guests:
                if g.is_active and not g.is_locked and g.table_id in zone_b_ids:
                    cancelled_fam = g.family_id
                    break
            if cancelled_fam:
                for g in state.guests:
                    if g.family_id == cancelled_fam and g.is_active and not g.is_locked:
                        g.state = "CANCELLED"
                        g.table_id = None
                        g.seat_number = None
                        g.block_id = None

        saved = app_store.save_state(state, caller_owner_id=caller.owner_id)
        if payload.auto_repair:
            new_state, result = solve_seating(
                saved,
                mode="repair",
                budget_seconds=settings.solver_budget_seconds,
            )
            if new_state is not None and result.accepted:
                saved = app_store.commit_version(
                    new_state,
                    expected_version=expected_version,
                    action=f"DISRUPTION_REPAIR_{payload.scenario}",
                    caller_owner_id=caller.owner_id,
                )
            else:
                saved.last_solve = result
                saved = app_store.save_state(saved, caller_owner_id=caller.owner_id)
            return SolveResponse(state=saved, result=result)

        return saved

    return app


app = create_app()
handler = Mangum(app, lifespan="off")
