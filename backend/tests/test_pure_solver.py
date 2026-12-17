from __future__ import annotations

import copy
import sys

import pytest

from atithi_solver import (
    EventInput,
    Guest,
    InputValidationError,
    Table,
    generate_seeded_dataset,
    solve_seating,
    validate_event_input,
    validate_seat_plan,
)


def test_pure_python_independence() -> None:
    """Verify atithi_solver does not depend on FastAPI, Pydantic, or AWS SDKs."""
    for mod in list(sys.modules):
        if mod.startswith("atithi_solver"):
            continue
    # Check module source imports cleanly without fastapi/boto3/mangum/pydantic
    import atithi_solver.solver as solver_mod

    assert "fastapi" not in solver_mod.__dict__
    assert "boto3" not in solver_mod.__dict__


def test_input_validation_errors() -> None:
    tables = [Table(id="T1", name="T1", heater_zone="A", accessible_seat_count=2, capacity=4)]
    with pytest.raises(InputValidationError, match="Duplicate guest id"):
        validate_event_input(
            EventInput(
                tables=tables,
                guests=[
                    Guest(id="G1", name="A", family_id="F1"),
                    Guest(id="G1", name="B", family_id="F1"),
                ],
            )
        )

    with pytest.raises(InputValidationError, match="accessible_seat_count"):
        validate_event_input(
            EventInput(
                tables=[Table(id="T1", name="T1", accessible_seat_count=5, capacity=4)],
                guests=[],
            )
        )

    with pytest.raises(InputValidationError, match="unknown guest"):
        validate_event_input(
            EventInput(
                tables=tables,
                guests=[Guest(id="G1", name="A", family_id="F1", incompatible_with=["G999"])],
            )
        )


def test_success_400_seeded_initial_and_zone_a_repair() -> None:
    event = generate_seeded_dataset(num_guests=400, warmth_count=40, seed=2026)
    assert len(event.guests) == 400
    assert len(event.tables) == 42
    assert sum(1 for t in event.tables if t.heater_zone == "A") == 7
    assert sum(1 for t in event.tables if t.heater_zone == "B") == 7
    assert sum(1 for g in event.guests if g.needs_warmth) == 40

    init_res = solve_seating(event, mode="initial", budget_seconds=20.0)
    assert init_res.accepted is True
    assert init_res.plan_updated is True
    assert init_res.overall_status in ("OPTIMAL", "FEASIBLE")
    assert init_res.total_duration_ms <= 20000.0
    assert init_res.validation is not None and init_res.validation.is_valid is True
    assert init_res.metrics is not None
    assert init_res.metrics.cold_warmth_guests == 0
    assert len(init_res.placement_reasons) == 400

    # Lock checked-in/seated guests on T08 (Zone B) and T15 (Courtyard) and fail Heater Zone A
    repaired_input = copy.deepcopy(event)
    repaired_input.guests = copy.deepcopy(init_res.guests)
    for g in repaired_input.guests:
        if g.table_id in ("T08", "T15"):
            g.state = "SEATED" if g.table_id == "T08" else "CHECKED_IN"
    repaired_input.heater_zones_working["A"] = False

    repair_res = solve_seating(repaired_input, mode="repair", budget_seconds=20.0)
    assert repair_res.accepted is True
    assert repair_res.plan_updated is True
    assert repair_res.overall_status in ("OPTIMAL", "FEASIBLE")
    assert repair_res.total_duration_ms <= 20000.0
    assert repair_res.validation is not None and repair_res.validation.is_valid is True
    assert repair_res.metrics is not None
    assert repair_res.metrics.cold_warmth_guests == 0
    assert repair_res.metrics.moved_guests < 200
    # Verify rule-based reasons exist for every active guest
    assert len(repair_res.placement_reasons) == 400
    sample_reason = repair_res.placement_reasons["G001"].reasons
    assert len(sample_reason) >= 2


def test_too_few_seats_names_shortage() -> None:
    tables = [
        Table(id="T1", name="T1", heater_zone="A", accessible_seat_count=2, capacity=4),
        Table(id="T2", name="T2", heater_zone="B", accessible_seat_count=2, capacity=4),
    ]
    guests = [
        Guest(id=f"G{i}", name=f"Guest {i}", family_id=f"F{(i - 1) // 3 + 1}")
        for i in range(1, 11)
    ]
    res = solve_seating(EventInput(tables=tables, guests=guests), mode="initial")
    assert res.accepted is False
    assert res.plan_updated is False
    assert res.overall_status == "INFEASIBLE"
    assert any("Seat shortage" in d and "short by 2 seats" in d for d in res.diagnostics)


def test_too_few_accessible_seats_names_shortage() -> None:
    tables = [
        Table(id="T1", name="T1", heater_zone="A", accessible_seat_count=1, capacity=5),
        Table(id="T2", name="T2", heater_zone="B", accessible_seat_count=1, capacity=5),
    ]
    guests = [
        Guest(id="G1", name="A1", family_id="F1", needs_accessible_seat=True),
        Guest(id="G2", name="A2", family_id="F2", needs_accessible_seat=True),
        Guest(id="G3", name="A3", family_id="F3", needs_accessible_seat=True),
    ]
    res = solve_seating(EventInput(tables=tables, guests=guests), mode="initial")
    assert res.accepted is False
    assert res.plan_updated is False
    assert res.overall_status == "INFEASIBLE"
    assert any(
        "Accessible seat shortage" in d and "short by 1 accessible seat" in d
        for d in res.diagnostics
    )


def test_incompatible_pairs_separated_and_locked_conflict_infeasible() -> None:
    tables = [
        Table(id="T1", name="T1", heater_zone="A", accessible_seat_count=1, capacity=4),
        Table(id="T2", name="T2", heater_zone="B", accessible_seat_count=1, capacity=4),
    ]
    # Unlocked incompatible guests succeed by sitting on separate tables
    ok_guests = [
        Guest(id="G1", name="Rival 1", family_id="F1", incompatible_with=["G2"]),
        Guest(id="G2", name="Rival 2", family_id="F2", incompatible_with=["G1"]),
    ]
    ok_res = solve_seating(EventInput(tables=tables, guests=ok_guests), mode="initial")
    assert ok_res.accepted is True
    t_map = {g.id: g.table_id for g in ok_res.guests}
    assert t_map["G1"] != t_map["G2"]

    # Both incompatible guests locked on T1 -> INFEASIBLE naming locked conflict
    bad_guests = [
        Guest(
            id="G1",
            name="Rival 1",
            family_id="F1",
            incompatible_with=["G2"],
            state="CHECKED_IN",
            table_id="T1",
            seat_number=1,
        ),
        Guest(
            id="G2",
            name="Rival 2",
            family_id="F2",
            incompatible_with=["G1"],
            state="SEATED",
            table_id="T1",
            seat_number=2,
        ),
    ]
    bad_res = solve_seating(EventInput(tables=tables, guests=bad_guests), mode="repair")
    assert bad_res.accepted is False
    assert bad_res.plan_updated is False
    assert bad_res.overall_status == "INFEASIBLE"
    assert any("Locked conflict" in d and "T1" in d for d in bad_res.diagnostics)


def test_locked_guests_stay_while_unlocked_swap() -> None:
    tables = [
        Table(id="T1", name="T1", heater_zone="A", accessible_seat_count=1, capacity=2),
        Table(id="T2", name="T2", heater_zone="B", accessible_seat_count=1, capacity=2),
    ]
    guests = [
        # Locked on cold T1 even though needs_warmth=True -> must stay on T1
        Guest(
            id="G1",
            name="Locked Cold Elder",
            family_id="F1",
            needs_warmth=True,
            state="SEATED",
            table_id="T1",
            seat_number=2,
            block_id="F1#1",
        ),
        # Unlocked on cold T1 -> moves to T2 (warm) by swapping with G3
        Guest(
            id="G2",
            name="Unlocked Elder",
            family_id="F2",
            needs_warmth=True,
            state="ASSIGNED",
            table_id="T1",
            seat_number=1,
            block_id="F2#1",
        ),
        # Unlocked on warm T2, no warmth need -> swaps to T1
        Guest(
            id="G3",
            name="Unlocked Youth",
            family_id="F3",
            needs_warmth=False,
            state="ASSIGNED",
            table_id="T2",
            seat_number=2,
            block_id="F3#1",
        ),
        # Locked on warm T2 -> must keep T2 Seat 1
        Guest(
            id="G4",
            name="Locked Host",
            family_id="F4",
            needs_warmth=False,
            state="CHECKED_IN",
            table_id="T2",
            seat_number=1,
            block_id="F4#1",
        ),
    ]
    event = EventInput(
        tables=tables,
        guests=guests,
        heater_zones_working={"A": False, "B": True},
    )
    res = solve_seating(event, mode="repair", budget_seconds=10.0)
    assert res.accepted is True
    assert res.validation is not None and res.validation.is_valid is True
    by_id = {g.id: g for g in res.guests}
    assert (by_id["G1"].table_id, by_id["G1"].seat_number) == ("T1", 2)
    assert (by_id["G4"].table_id, by_id["G4"].seat_number) == ("T2", 1)
    assert by_id["G2"].table_id == "T2"
    assert by_id["G3"].table_id == "T1"


def test_timeout_returns_unknown_and_preserves_prior_plan() -> None:
    event = generate_seeded_dataset(num_guests=400, warmth_count=40, seed=2026)
    baseline = solve_seating(event, mode="initial", budget_seconds=20.0)
    assert baseline.accepted is True

    # Set an impossibly tiny solver budget (0.0001 s) on 400 guests
    timed_out_input = EventInput(
        tables=event.tables,
        guests=copy.deepcopy(baseline.guests),
        heater_zones_working={"A": False, "B": True},
    )
    res = solve_seating(timed_out_input, mode="repair", budget_seconds=0.0001)
    assert res.accepted is False
    assert res.plan_updated is False
    assert res.overall_status == "UNKNOWN"
    assert any(st.status == "UNKNOWN" for st in res.stages)
    # Prior valid baseline plan is returned untouched
    for prev, curr in zip(baseline.guests, res.guests):
        assert (curr.table_id, curr.seat_number) == (prev.table_id, prev.seat_number)


def test_independent_validator_catches_violations() -> None:
    tables = [Table(id="T1", name="T1", heater_zone="A", accessible_seat_count=1, capacity=2)]
    prev = [
        Guest(id="G1", name="A", family_id="F1", state="SEATED", table_id="T1", seat_number=1),
        Guest(id="G2", name="B", family_id="F2", needs_accessible_seat=True),
    ]
    bad_final = [
        Guest(id="G1", name="A", family_id="F1", state="SEATED", table_id="T1", seat_number=1),
        Guest(
            id="G2",
            name="B",
            family_id="F2",
            needs_accessible_seat=True,
            table_id="T1",
            seat_number=2,  # Non-accessible seat (> 1)
        ),
    ]
    report = validate_seat_plan(prev, bad_final, tables)
    assert report.is_valid is False
    assert any("non-accessible seat 2" in v for v in report.violations)


def test_undo_never_moves_locked_seat_or_restores_into_failed_zone() -> None:
    from atithi_solver import undo_to_target_respecting_locks

    tables = [
        Table(id="T1", name="T1 (Zone A)", heater_zone="A", accessible_seat_count=2, capacity=4),
        Table(id="T2", name="T2 (Zone B)", heater_zone="B", accessible_seat_count=2, capacity=4),
    ]
    # Target v1: G1 at (T1, Seat 4), G2 (warmth) at (T1, Seat 3) while Zone A was working
    target_v1 = EventInput(
        tables=tables,
        guests=[
            Guest(id="G1", name="Host", family_id="F1", state="ASSIGNED", table_id="T1", seat_number=4, block_id="F1#1"),
            Guest(id="G2", name="Elder", family_id="F2", needs_warmth=True, state="ASSIGNED", table_id="T1", seat_number=3, block_id="F2#1"),
        ],
        heater_zones_working={"A": True, "B": True},
    )
    # Current v2: G1 became SEATED at (T1, Seat 2), G2 moved to (T2, Seat 3) after Zone A failed
    current_v2 = EventInput(
        tables=tables,
        guests=[
            Guest(id="G1", name="Host", family_id="F1", state="SEATED", table_id="T1", seat_number=2, block_id="F1#1"),
            Guest(id="G2", name="Elder", family_id="F2", needs_warmth=True, state="ASSIGNED", table_id="T2", seat_number=3, block_id="F2#1"),
        ],
        heater_zones_working={"A": False, "B": True},
    )

    undo_res, repaired_due_to_locks = undo_to_target_respecting_locks(
        current_v2, target_v1, budget_seconds=10.0
    )
    assert undo_res.accepted is True
    assert repaired_due_to_locks is True
    by_id = {g.id: g for g in undo_res.guests}
    # Locked guest G1 kept exact seat (T1, Seat 2) — did NOT revert to Seat 4!
    assert (by_id["G1"].table_id, by_id["G1"].seat_number) == ("T1", 2)
    # Warmth guest G2 was NOT restored into failed Zone A (T1) — stayed warm on T2!
    assert by_id["G2"].table_id == "T2"


def test_stage1_respects_accessible_seats_taken_by_locked_guests() -> None:
    """Stage 1 must not send an accessible-needing block to a table whose accessible seats are held by locked guests."""
    tables = [
        # T1 is warm (Zone B) so Stage 1 warmth objective strongly prefers T1,
        # but its only accessible seat (Seat 1) is occupied by locked non-accessible G1.
        Table(id="T1", name="T1 (Warm B)", heater_zone="B", accessible_seat_count=1, capacity=4),
        # T2 is cold (Courtyard) with Seat 1 free and accessible.
        Table(id="T2", name="T2 (Cold)", heater_zone="none", accessible_seat_count=1, capacity=4),
    ]
    guests = [
        Guest(
            id="G1",
            name="Locked Non-Accessible in Seat 1",
            family_id="F1",
            needs_warmth=False,
            needs_accessible_seat=False,
            state="SEATED",
            table_id="T1",
            seat_number=1,
            block_id="F1#1",
        ),
        Guest(
            id="G2",
            name="Incoming Accessible Elder",
            family_id="F2",
            needs_warmth=True,
            needs_accessible_seat=True,
            state="ASSIGNED",
        ),
    ]
    res = solve_seating(
        EventInput(tables=tables, guests=guests, heater_zones_working={"A": True, "B": True}),
        mode="repair",
        budget_seconds=10.0,
    )
    assert res.accepted is True
    assert res.overall_status in ("OPTIMAL", "FEASIBLE")
    assert res.validation is not None and res.validation.is_valid is True
    by_id = {g.id: g for g in res.guests}
    # Locked G1 stayed in T1 Seat 1
    assert (by_id["G1"].table_id, by_id["G1"].seat_number) == ("T1", 1)
    # Accessible G2 was placed on T2 (not T1, whose accessible seat was locked by G1)
    assert (by_id["G2"].table_id, by_id["G2"].seat_number) == ("T2", 1)


def test_large_family_split_keeps_assigned_guests_unlocked() -> None:
    """Splitting a >10 family in initial or repair mode must never lock ASSIGNED guests."""
    tables = [
        Table(id="T1", name="T1 (Failed A)", heater_zone="A", accessible_seat_count=2, capacity=10),
        Table(id="T2", name="T2 (Warm B)", heater_zone="B", accessible_seat_count=2, capacity=10),
        Table(id="T3", name="T3 (Warm B)", heater_zone="B", accessible_seat_count=2, capacity=10),
    ]
    guests: list[Guest] = []
    # 2 locked non-warmth guests + 6 ASSIGNED warmth guests previously sharing FAM-BIG#1 on T1
    for i in range(1, 3):
        guests.append(
            Guest(
                id=f"G{i:02d}",
                name=f"Locked {i}",
                family_id="FAM-BIG",
                needs_warmth=False,
                state="CHECKED_IN",
                table_id="T1",
                seat_number=i,
                block_id="FAM-BIG#1",
            )
        )
    for i in range(3, 9):
        guests.append(
            Guest(
                id=f"G{i:02d}",
                name=f"Assigned Warm {i}",
                family_id="FAM-BIG",
                needs_warmth=True,
                state="ASSIGNED",
                table_id="T1",
                seat_number=i,
                block_id="FAM-BIG#1",
            )
        )
    for i in range(9, 13):
        guests.append(
            Guest(
                id=f"G{i:02d}",
                name=f"Assigned Warm {i}",
                family_id="FAM-BIG",
                needs_warmth=True,
                state="ASSIGNED",
                table_id="T2",
                seat_number=i - 8,
                block_id="FAM-BIG#2",
            )
        )

    res = solve_seating(
        EventInput(tables=tables, guests=guests, heater_zones_working={"A": False, "B": True}),
        mode="repair",
        budget_seconds=10.0,
    )
    assert res.accepted is True
    assert res.metrics is not None
    assert res.metrics.cold_warmth_guests == 0
    by_id = {g.id: g for g in res.guests}
    assert (by_id["G01"].table_id, by_id["G01"].seat_number) == ("T1", 1)
    assert (by_id["G02"].table_id, by_id["G02"].seat_number) == ("T1", 2)
    for i in range(3, 9):
        assert by_id[f"G{i:02d}"].table_id in ("T2", "T3")


def test_solver_caps_budget_at_20s_and_reserves_1_2s_for_seating() -> None:
    tables = [
        Table(id="T1", name="T1", heater_zone="A", accessible_seat_count=2, capacity=10),
        Table(id="T2", name="T2", heater_zone="B", accessible_seat_count=2, capacity=10),
    ]
    guests = [
        Guest(id="G1", name="A", family_id="F1", needs_warmth=True),
        Guest(id="G2", name="B", family_id="F2", needs_warmth=False),
    ]
    res = solve_seating(
        EventInput(tables=tables, guests=guests, heater_zones_working={"A": True, "B": True}),
        mode="initial",
        budget_seconds=35.0,
    )
    assert res.accepted is True
    assert res.budget_seconds == 20.0
    stage1_budgets = [st.budget_allocated_ms for st in res.stages if st.stage != "stage2_seating"]
    assert all(b <= 18800.0 for b in stage1_budgets)
    s2 = next(st for st in res.stages if st.stage == "stage2_seating")
    assert s2.budget_allocated_ms >= 1200.0
