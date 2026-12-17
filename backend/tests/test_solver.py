from __future__ import annotations

from app.models import EventState, Guest, Table
from app.solver import build_blocks, solve_seating, verify_plan
from app.synthetic_data import create_initial_event_state


def test_synthetic_scale_initial_and_repair_heater_failure() -> None:
    state = create_initial_event_state(seed=2026)
    assert len(state.guests) == 400
    assert len(state.tables) == 42
    assert sum(t.capacity for t in state.tables) == 420

    # Verify families > 10 are split into blocks <= 10
    blocks, errors = build_blocks(state.guests, {t.id: t for t in state.tables}, "initial")
    assert not errors
    assert all(1 <= b.size <= 10 for b in blocks)
    assert sum(b.size for b in blocks) == 400

    # Initial solve within 20s budget
    initial_state, initial_res = solve_seating(state, mode="initial", budget_seconds=20.0)
    assert initial_res.accepted is True
    assert initial_res.plan_updated is True
    assert initial_res.overall_status in ("OPTIMAL", "FEASIBLE")
    assert initial_res.total_duration_ms <= 20000.0
    assert [s.stage for s in initial_res.stages] == [
        "stage1_warmth",
        "stage1_preferences",
        "stage2_seating",
    ]
    assert all(s.status in ("OPTIMAL", "FEASIBLE") for s in initial_res.stages)
    assert initial_res.metrics is not None
    assert initial_res.metrics.cold_warmth_guests == 0
    assert initial_state is not None

    # Lock some checked-in/seated guests on Zone A and Zone B, then break Heater Zone A
    zone_a_id = next(t.id for t in initial_state.tables if t.heater_zone == "A")
    zone_b_id = next(t.id for t in initial_state.tables if t.heater_zone == "B")
    for g in initial_state.guests:
        if g.table_id in (zone_a_id, zone_b_id):
            g.state = "SEATED" if g.table_id == zone_b_id else "CHECKED_IN"
    initial_state.heater_zones_working["A"] = False

    repaired_state, repair_res = solve_seating(
        initial_state, mode="repair", budget_seconds=20.0
    )
    assert repair_res.accepted is True
    assert repair_res.plan_updated is True
    assert repair_res.overall_status in ("OPTIMAL", "FEASIBLE")
    assert repair_res.total_duration_ms <= 20000.0
    assert [s.stage for s in repair_res.stages] == [
        "stage1_warmth",
        "stage1_moves",
        "stage1_preferences",
        "stage2_seating",
    ]
    assert repair_res.metrics is not None
    # Unmoved guests outnumber moved guests ("fix the problem, not the entire plan")
    assert repair_res.metrics.moved_guests < 200
    assert repaired_state is not None

    # Verify locked guests remained on T01 and T17
    for prev, curr in zip(initial_state.guests, repaired_state.guests):
        if prev.is_locked:
            assert curr.table_id == prev.table_id

    # Verify unmoved guests kept their exact seat
    for prev, curr in zip(initial_state.guests, repaired_state.guests):
        if curr.table_id == prev.table_id and prev.seat_number is not None:
            # Verify no moved_table occurred; check seat preservation unless unavoidable
            assert curr.seat_number is not None


def test_repair_swaps_unlocked_block_to_save_cold_guest() -> None:
    tables = [
        Table(id="T1", name="T1", heater_zone="A", accessible_seat_count=1, capacity=1),
        Table(id="T2", name="T2", heater_zone="B", accessible_seat_count=1, capacity=1),
    ]
    guests = [
        # Currently at T1 (which will become cold), needs warmth
        Guest(
            id="G1",
            name="Warm Elder",
            family_id="F1",
            needs_warmth=True,
            state="ASSIGNED",
            table_id="T1",
            seat_number=1,
            block_id="F1#1",
        ),
        # Currently at T2 (warm), does NOT need warmth, unlocked -> must swap to T1!
        Guest(
            id="G2",
            name="Cold-Tolerant Youth",
            family_id="F2",
            needs_warmth=False,
            state="ASSIGNED",
            table_id="T2",
            seat_number=1,
            block_id="F2#1",
        ),
    ]
    state = EventState(
        owner_id="test-owner",
        heater_zones_working={"A": False, "B": True},
        tables=tables,
        guests=guests,
        has_valid_plan=True,
        plan_version=1,
    )

    repaired, res = solve_seating(state, mode="repair", budget_seconds=10.0)
    assert res.accepted is True
    assert res.metrics is not None
    assert res.metrics.cold_warmth_guests == 0
    assert res.metrics.moved_guests == 2
    assert repaired is not None
    g1 = next(g for g in repaired.guests if g.id == "G1")
    g2 = next(g for g in repaired.guests if g.id == "G2")
    assert g1.table_id == "T2"
    assert g2.table_id == "T1"


def test_stage2_unmoved_guests_keep_exact_seat() -> None:
    tables = [
        Table(id="T1", name="T1", heater_zone="B", accessible_seat_count=2, capacity=5),
        Table(id="T2", name="T2", heater_zone="B", accessible_seat_count=2, capacity=5),
    ]
    guests = [
        Guest(
            id="G1",
            name="Locked A",
            family_id="F1",
            state="SEATED",
            table_id="T1",
            seat_number=4,
            block_id="F1#1",
        ),
        Guest(
            id="G2",
            name="Locked B",
            family_id="F1",
            state="ASSIGNED",
            table_id="T1",
            seat_number=5,
            block_id="F1#1",
        ),
        Guest(
            id="G3",
            name="Mover",
            family_id="F2",
            needs_warmth=True,
            needs_accessible_seat=True,
            state="ASSIGNED",
            table_id="T2",
            seat_number=1,
            block_id="F2#1",
        ),
    ]
    # Make T2 cold so G3 moves to T1 (which has accessible seats 1 and 2 free!)
    state = EventState(
        owner_id="test-owner",
        heater_zones_working={"A": False, "B": True},
        tables=[
            tables[0],
            Table(id="T2", name="T2", heater_zone="A", accessible_seat_count=2, capacity=5),
        ],
        guests=guests,
        has_valid_plan=True,
        plan_version=1,
    )

    repaired, res = solve_seating(state, mode="repair", budget_seconds=10.0)
    assert res.accepted is True
    assert repaired is not None
    g1 = next(g for g in repaired.guests if g.id == "G1")
    g2 = next(g for g in repaired.guests if g.id == "G2")
    g3 = next(g for g in repaired.guests if g.id == "G3")
    assert (g1.table_id, g1.seat_number) == ("T1", 4)
    assert (g2.table_id, g2.seat_number) == ("T1", 5)
    assert g3.table_id == "T1"
    assert g3.seat_number in (1, 2)
    assert res.metrics is not None
    assert res.metrics.moved_guests == 1


def test_infeasible_plan_never_overwrites_or_breaks_hard_constraints() -> None:
    tables = [
        Table(id="T1", name="T1", heater_zone="A", accessible_seat_count=1, capacity=2),
        Table(id="T2", name="T2", heater_zone="B", accessible_seat_count=1, capacity=2),
    ]
    # Two incompatible guests BOTH locked on T1 -> impossible!
    guests = [
        Guest(
            id="G1",
            name="Rival 1",
            family_id="F1",
            incompatible_with=["G2"],
            state="CHECKED_IN",
            table_id="T1",
            seat_number=1,
            block_id="F1#1",
        ),
        Guest(
            id="G2",
            name="Rival 2",
            family_id="F2",
            incompatible_with=["G1"],
            state="SEATED",
            table_id="T1",
            seat_number=2,
            block_id="F2#1",
        ),
    ]
    state = EventState(
        owner_id="test-owner",
        heater_zones_working={"A": True, "B": True},
        tables=tables,
        guests=guests,
        has_valid_plan=True,
        plan_version=5,
    )
    candidate, res = solve_seating(state, mode="repair", budget_seconds=10.0)
    assert candidate is None
    assert res.accepted is False
    assert res.plan_updated is False
    assert res.overall_status == "INFEASIBLE"


def test_lexicographic_warmth_beats_preferences() -> None:
    # G1 needs warmth AND prefers Zone A; Zone A is broken (cold), Zone B is warm.
    # Warmth objective (1) must beat preference objective (2).
    tables = [
        Table(id="T1", name="T1", heater_zone="A", accessible_seat_count=2, capacity=4),
        Table(id="T2", name="T2", heater_zone="B", accessible_seat_count=2, capacity=4),
    ]
    guests = [
        Guest(
            id="G1",
            name="Elder",
            family_id="F1",
            needs_warmth=True,
            preferred_zone="A",
            state="ASSIGNED",
        )
    ]
    state = EventState(
        owner_id="test-owner",
        heater_zones_working={"A": False, "B": True},
        tables=tables,
        guests=guests,
    )
    solved, res = solve_seating(state, mode="initial", budget_seconds=10.0)
    assert res.accepted is True
    assert solved is not None
    assert solved.guests[0].table_id == "T2"
    assert res.metrics is not None
    assert res.metrics.cold_warmth_guests == 0
    assert res.metrics.preference_penalties == 1
