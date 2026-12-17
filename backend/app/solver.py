from __future__ import annotations

import atithi_solver
from atithi_solver.models import (
    EventInput as PureEventInput,
    Guest as PureGuest,
    Table as PureTable,
)
from atithi_solver.solver import _build_blocks as _pure_build_blocks
from atithi_solver.validator import validate_seat_plan as _pure_validate_seat_plan

from .models import (
    ComparisonResponse,
    CostOfYesResponse,
    EventState,
    FlaggedWarmthGuest,
    Guest,
    MovedGuestDelta,
    SolveMetrics,
    SolveMode,
    SolveResult,
    StageReport,
    StrategyComparisonEntryModel,
    Table,
)


def to_pure_guest(g: Guest) -> PureGuest:
    return PureGuest(
        id=g.id,
        name=g.name,
        family_id=g.family_id,
        needs_warmth=g.needs_warmth,
        needs_accessible_seat=g.needs_accessible_seat,
        incompatible_with=list(g.incompatible_with),
        preferred_with=list(g.preferred_with),
        preferred_zone=g.preferred_zone,
        state=g.state,
        table_id=g.table_id,
        seat_number=g.seat_number,
        block_id=g.block_id,
    )


def from_pure_guest(pg: PureGuest) -> Guest:
    return Guest(
        id=pg.id,
        name=pg.name,
        family_id=pg.family_id,
        needs_warmth=pg.needs_warmth,
        needs_accessible_seat=pg.needs_accessible_seat,
        incompatible_with=list(pg.incompatible_with),
        preferred_with=list(pg.preferred_with),
        preferred_zone=pg.preferred_zone,
        state=pg.state,
        table_id=pg.table_id,
        seat_number=pg.seat_number,
        block_id=pg.block_id,
    )


def to_pure_table(t: Table) -> PureTable:
    return PureTable(
        id=t.id,
        name=t.name,
        heater_zone=t.heater_zone,
        accessible_seat_count=t.accessible_seat_count,
        capacity=t.capacity,
    )


def to_pure_event(state: EventState) -> PureEventInput:
    return PureEventInput(
        tables=[to_pure_table(t) for t in state.tables],
        guests=[to_pure_guest(g) for g in state.guests],
        heater_zones_working=dict(state.heater_zones_working),  # type: ignore[arg-type]
    )


def _compute_moved_details(
    before_guests: list[Guest],
    after_guests: list[Guest],
) -> list[MovedGuestDelta]:
    before_map = {g.id: g for g in before_guests}
    deltas: list[MovedGuestDelta] = []
    for curr in after_guests:
        prev = before_map.get(curr.id)
        if not prev or not curr.is_active or prev.table_id is None or prev.seat_number is None:
            continue
        if (curr.table_id, curr.seat_number) != (prev.table_id, prev.seat_number):
            deltas.append(
                MovedGuestDelta(
                    guest_id=curr.id,
                    guest_name=curr.name,
                    family_id=curr.family_id,
                    from_table=prev.table_id,
                    from_seat=prev.seat_number,
                    to_table=curr.table_id,
                    to_seat=curr.seat_number,
                )
            )
    return deltas


def convert_solve_result(
    pure_res: atithi_solver.SolveResult,
    moved_details: list[MovedGuestDelta] | None = None,
) -> SolveResult:
    metrics = (
        SolveMetrics(
            total_active_guests=pure_res.metrics.total_active_guests,
            total_cancelled_guests=pure_res.metrics.total_cancelled_guests,
            total_blocks=pure_res.metrics.total_blocks,
            total_tables=pure_res.metrics.total_tables,
            total_seats=pure_res.metrics.total_seats,
            cold_warmth_guests=pure_res.metrics.cold_warmth_guests,
            moved_guests=pure_res.metrics.moved_guests,
            moved_table_guests=pure_res.metrics.moved_table_guests,
            moved_seat_only_guests=pure_res.metrics.moved_seat_only_guests,
            preference_penalties=pure_res.metrics.preference_penalties,
            locked_guests=pure_res.metrics.locked_guests,
            locked_blocks=pure_res.metrics.locked_blocks,
        )
        if pure_res.metrics is not None
        else None
    )
    return SolveResult(
        mode=pure_res.mode,
        accepted=pure_res.accepted,
        plan_updated=pure_res.plan_updated,
        overall_status=pure_res.overall_status,
        total_duration_ms=pure_res.total_duration_ms,
        budget_seconds=pure_res.budget_seconds,
        stages=[
            StageReport(
                stage=st.stage,
                status=st.status,
                objective_value=st.objective_value,
                duration_ms=st.duration_ms,
                budget_allocated_ms=st.budget_allocated_ms,
            )
            for st in pure_res.stages
        ],
        metrics=metrics,
        flagged_locked_warmth_guests=[
            FlaggedWarmthGuest(
                guest_id=fw.guest_id,
                guest_name=fw.guest_name,
                family_id=fw.family_id,
                block_id=fw.block_id,
                state=fw.state,
                table_id=fw.table_id,
                seat_number=fw.seat_number,
                locked_by_guest_ids=list(fw.locked_by_guest_ids),
                message=fw.message,
            )
            for fw in pure_res.flagged_locked_warmth_guests
        ],
        moved_details=moved_details or [],
        diagnostics=list(pure_res.diagnostics),
    )


def build_blocks(
    guests: list[Guest],
    tables_by_id: dict[str, Table],
    mode: SolveMode,
):
    pure_guests = [to_pure_guest(g) for g in guests]
    pure_tables = {tid: to_pure_table(t) for tid, t in tables_by_id.items()}
    return _pure_build_blocks(pure_guests, pure_tables, mode)


def verify_plan(
    previous_guests: list[Guest],
    candidate_guests: list[Guest],
    tables: list[Table],
    _blocks: object = None,
) -> list[str]:
    report = _pure_validate_seat_plan(
        [to_pure_guest(g) for g in previous_guests],
        [to_pure_guest(g) for g in candidate_guests],
        [to_pure_table(t) for t in tables],
    )
    return report.violations


def solve_seating(
    state: EventState,
    mode: SolveMode,
    budget_seconds: float = 20.0,
) -> tuple[EventState | None, SolveResult]:
    """Run pure OR solver against EventState without mutating on failure."""
    pure_res = atithi_solver.solve_seating(
        to_pure_event(state),
        mode=mode,
        budget_seconds=budget_seconds,
    )
    after_guests = [from_pure_guest(pg) for pg in pure_res.guests]
    moved_details = (
        _compute_moved_details(state.guests, after_guests)
        if pure_res.accepted
        else []
    )
    api_res = convert_solve_result(pure_res, moved_details=moved_details)
    if not pure_res.accepted:
        return None, api_res

    reasons_map = {
        gid: list(pr.reasons) for gid, pr in pure_res.placement_reasons.items()
    }
    new_state = state.model_copy(
        update={
            "guests": after_guests,
            "plan_version": state.plan_version + 1,
            "has_valid_plan": True,
            "last_solve": api_res,
            "placement_reasons": reasons_map,
        }
    )
    return new_state, api_res


def run_cost_of_yes_dry_run(
    state: EventState,
    proposed_guests: list[Guest],
    budget_seconds: float = 20.0,
) -> CostOfYesResponse:
    """Evaluate adding proposed_guests as a dry run without persisting anything."""
    pure_res = atithi_solver.evaluate_cost_of_yes(
        to_pure_event(state),
        [to_pure_guest(g) for g in proposed_guests],
        budget_seconds=budget_seconds,
    )
    proposed_ids = {g.id for g in proposed_guests}
    after_guests = [from_pure_guest(pg) for pg in pure_res.solve_result.guests]
    preview = (
        [g for g in after_guests if g.id in proposed_ids]
        if pure_res.fits
        else []
    )
    moved_details = (
        _compute_moved_details(state.guests, after_guests)
        if pure_res.fits
        else []
    )
    existing_active = sum(
        1 for g in state.guests if g.is_active and g.table_id is not None
    )
    existing_stayed = (
        max(0, existing_active - pure_res.existing_guests_moved)
        if pure_res.fits
        else existing_active
    )
    return CostOfYesResponse(
        dry_run=True,
        persisted=False,
        fits=pure_res.fits,
        overall_status=pure_res.overall_status,
        proposed_family_id=pure_res.proposed_family_id,
        proposed_guest_count=pure_res.proposed_guest_count,
        existing_guests_moved=pure_res.existing_guests_moved,
        existing_guests_stayed=existing_stayed,
        cold_warmth_before=pure_res.cold_warmth_before,
        cold_warmth_after=pure_res.cold_warmth_after,
        warmth_impact_delta=pure_res.warmth_impact_delta,
        blocking_constraints=list(pure_res.blocking_constraints),
        flagged_locked_warmth_guests=[
            FlaggedWarmthGuest(
                guest_id=fw.guest_id,
                guest_name=fw.guest_name,
                family_id=fw.family_id,
                block_id=fw.block_id,
                state=fw.state,
                table_id=fw.table_id,
                seat_number=fw.seat_number,
                locked_by_guest_ids=list(fw.locked_by_guest_ids),
                message=fw.message,
            )
            for fw in pure_res.flagged_locked_warmth_guests
        ],
        moved_details=moved_details,
        proposed_guests_preview=preview,
        stages=[
            StageReport(
                stage=st.stage,
                status=st.status,
                objective_value=st.objective_value,
                duration_ms=st.duration_ms,
                budget_allocated_ms=st.budget_allocated_ms,
            )
            for st in pure_res.solve_result.stages
        ],
    )


def run_strategy_comparison(
    state: EventState,
    budget_seconds: float = 20.0,
) -> ComparisonResponse:
    """Run repair, full re-solve, and single-swap greedy under one shared budget."""
    cmp = atithi_solver.compare_strategies(
        to_pure_event(state),
        budget_seconds=budget_seconds,
    )
    return ComparisonResponse(
        total_active_guests=cmp.total_active_guests,
        locked_guests=cmp.locked_guests,
        budget_seconds=cmp.budget_seconds,
        total_duration_ms=cmp.total_duration_ms,
        entries=[
            StrategyComparisonEntryModel(
                strategy=e.strategy,
                label=e.label,
                status=e.status,
                accepted=e.accepted,
                guests_moved=e.guests_moved,
                guests_left_cold=e.guests_left_cold,
                preference_penalties=e.preference_penalties,
                duration_ms=e.duration_ms,
                diagnostics=list(e.diagnostics),
            )
            for e in cmp.entries
        ],
    )


def run_undo_respecting_locks(
    current_state: EventState,
    target_state: EventState,
    budget_seconds: float = 20.0,
) -> tuple[EventState | None, SolveResult, bool]:
    """Restore target_state placements while respecting all current locks."""
    pure_res, repaired_due_to_locks = atithi_solver.undo_to_target_respecting_locks(
        to_pure_event(current_state),
        to_pure_event(target_state),
        budget_seconds=budget_seconds,
    )
    after_guests = [from_pure_guest(pg) for pg in pure_res.guests]
    moved_details = _compute_moved_details(current_state.guests, after_guests)
    api_res = convert_solve_result(pure_res, moved_details=moved_details)
    if not pure_res.accepted:
        return None, api_res, repaired_due_to_locks

    reasons_map = {
        gid: list(pr.reasons) for gid, pr in pure_res.placement_reasons.items()
    }
    new_state = current_state.model_copy(
        update={
            "guests": after_guests,
            "has_valid_plan": True,
            "last_solve": api_res,
            "placement_reasons": reasons_map,
        }
    )
    return new_state, api_res, repaired_due_to_locks
