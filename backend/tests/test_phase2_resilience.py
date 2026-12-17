from __future__ import annotations

import copy
import random
from pathlib import Path

from fastapi.testclient import TestClient

from app.auth import issue_signed_token
from app.main import create_app
from app.models import EventState, Guest, Table
from app.storage import LocalJsonStateStore
from atithi_solver import (
    EventInput,
    generate_seeded_dataset,
    load_solved_demo_fixture,
    solve_seating,
    validate_seat_plan,
)

OWNER_ID = "owner-phase2-test"
AUTH_HEADERS = {"Authorization": f"Bearer {issue_signed_token(OWNER_ID)}"}


def _make_client(
    tmp_path: Path, custom_state: EventState | None = None
) -> tuple[TestClient, LocalJsonStateStore]:
    store = LocalJsonStateStore(str(tmp_path / "state.json"))
    if custom_state is not None:
        store.save_state(custom_state, caller_owner_id=OWNER_ID)
    app = create_app(store=store)
    return TestClient(app), store


def test_many_seeded_scenarios_with_random_locks_and_failures_pass_validator() -> None:
    """Every accepted plan across random seeds, locks, and failures must satisfy validate_seat_plan."""
    # 1. Fresh seeded datasets at 120 and 200 guests across 6 seeds
    for idx, (n_guests, seed) in enumerate(
        [(120, 101), (120, 202), (160, 303), (160, 404), (200, 505), (200, 606)]
    ):
        rng = random.Random(seed)
        raw = generate_seeded_dataset(num_guests=n_guests, warmth_count=max(12, n_guests // 10), seed=seed)
        init_res = solve_seating(raw, mode="initial", budget_seconds=12.0)
        assert init_res.accepted is True
        val_init = validate_seat_plan(raw.guests, init_res.guests, raw.tables)
        assert val_init.is_valid is True, val_init.violations

        guests_mut = copy.deepcopy(init_res.guests)
        lock_prob = [0.15, 0.35, 0.55, 0.70, 0.40, 0.25][idx]
        for g in guests_mut:
            if g.is_active and rng.random() < lock_prob:
                g.state = rng.choice(["CHECKED_IN", "SEATED"])
            elif g.is_active and rng.random() < 0.04:
                g.state = "CANCELLED"
                g.table_id = None
                g.seat_number = None
                g.block_id = None

        tables_mut = copy.deepcopy(raw.tables)
        if idx % 3 == 2:
            # Drop accessible seats on one table lacking locked accessible guests
            locked_acc_tables = {
                g.table_id for g in guests_mut if g.is_active and g.is_locked and g.needs_accessible_seat
            }
            for t in tables_mut:
                if t.id not in locked_acc_tables and t.accessible_seat_count > 0:
                    t.accessible_seat_count = 0
                    break

        zones = [
            {"A": False, "B": True},
            {"A": True, "B": False},
            {"A": False, "B": False},
        ][idx % 3]

        rep_res = solve_seating(
            EventInput(tables=tables_mut, guests=guests_mut, heater_zones_working=zones),
            mode="repair",
            budget_seconds=12.0,
        )
        assert rep_res.overall_status in ("OPTIMAL", "FEASIBLE", "INFEASIBLE", "UNKNOWN")
        if rep_res.accepted:
            assert rep_res.validation is not None and rep_res.validation.is_valid is True
            ind = validate_seat_plan(guests_mut, rep_res.guests, tables_mut)
            assert ind.is_valid is True, ind.violations
        else:
            # Rejected plans never alter existing seat assignments
            for prev_g, cur_g in zip(guests_mut, rep_res.guests):
                assert (cur_g.table_id, cur_g.seat_number) == (prev_g.table_id, prev_g.seat_number)

    # 2. 400-guest solved fixture fuzzed across 8 seeds with random locks & heater failures
    base, init_400 = load_solved_demo_fixture()
    for seed in range(1, 9):
        rng = random.Random(9000 + seed)
        guests_400 = copy.deepcopy(init_400.guests)
        lock_ratio = 0.1 + 0.1 * (seed % 7)
        for g in guests_400:
            if g.is_active and rng.random() < lock_ratio:
                g.state = rng.choice(["CHECKED_IN", "SEATED"])
        zone_case = [
            {"A": False, "B": True},
            {"A": True, "B": False},
            {"A": False, "B": False},
        ][seed % 3]
        res = solve_seating(
            EventInput(tables=base.tables, guests=guests_400, heater_zones_working=zone_case),
            mode="repair",
            budget_seconds=20.0,
        )
        assert res.overall_status in ("OPTIMAL", "FEASIBLE", "INFEASIBLE", "UNKNOWN")
        if res.accepted:
            assert res.validation is not None and res.validation.is_valid is True
            ind = validate_seat_plan(guests_400, res.guests, base.tables)
            assert ind.is_valid is True, ind.violations


def test_double_clicks_and_stale_versions_across_mutating_endpoints(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)

    # Double-click on /api/solve/initial
    r1 = client.post(
        "/api/solve/initial",
        headers={**AUTH_HEADERS, "Idempotency-Key": "dbl-init-1"},
    )
    assert r1.status_code == 200
    v1 = r1.json()["state"]["plan_version"]
    assert v1 == 1

    r1_dup = client.post(
        "/api/solve/initial",
        headers={**AUTH_HEADERS, "Idempotency-Key": "dbl-init-1"},
    )
    assert r1_dup.status_code == 409
    assert client.get("/api/state", headers=AUTH_HEADERS).json()["plan_version"] == 1

    # Stale version on /api/events/heater-failure
    stale_hf = client.post(
        "/api/events/heater-failure",
        headers={**AUTH_HEADERS, "Idempotency-Key": "stale-hf-1"},
        json={"zone": "A", "expected_version": 0},
    )
    assert stale_hf.status_code == 409

    # Valid + double-click on /api/events/heater-failure
    hf_ok = client.post(
        "/api/events/heater-failure",
        headers={**AUTH_HEADERS, "Idempotency-Key": "dbl-hf-1"},
        json={"zone": "A", "expected_version": 1},
    )
    assert hf_ok.status_code == 200
    assert hf_ok.json()["state"]["plan_version"] == 2

    hf_dup = client.post(
        "/api/events/heater-failure",
        headers={**AUTH_HEADERS, "Idempotency-Key": "dbl-hf-1"},
        json={"zone": "A", "expected_version": 2},
    )
    assert hf_dup.status_code == 409

    # Stale version + double-click on /api/proposals/approve
    proposal = {
        "family_id": "FAM-DBL-1",
        "guest_names": ["Meera", "Raj"],
        "needs_warmth": True,
        "needs_accessible_seat": False,
    }
    assert (
        client.post(
            "/api/proposals/approve",
            headers={**AUTH_HEADERS, "Idempotency-Key": "stale-app"},
            json={"proposal": proposal, "expected_version": 1},
        ).status_code
        == 409
    )
    app_ok = client.post(
        "/api/proposals/approve",
        headers={**AUTH_HEADERS, "Idempotency-Key": "dbl-app-1"},
        json={"proposal": proposal, "expected_version": 2},
    )
    assert app_ok.status_code == 200
    assert app_ok.json()["state"]["plan_version"] == 3
    assert (
        client.post(
            "/api/proposals/approve",
            headers={**AUTH_HEADERS, "Idempotency-Key": "dbl-app-1"},
            json={"proposal": proposal, "expected_version": 3},
        ).status_code
        == 409
    )

    # Stale version + double-click on /api/guests/{id}/cancel
    target_gid = next(
        g["id"] for g in app_ok.json()["state"]["guests"] if g["family_id"] == "FAM-DBL-1"
    )
    assert (
        client.post(
            f"/api/guests/{target_gid}/cancel",
            headers={**AUTH_HEADERS, "Idempotency-Key": "stale-cancel"},
            json={"expected_version": 2},
        ).status_code
        == 409
    )
    c_ok = client.post(
        f"/api/guests/{target_gid}/cancel",
        headers={**AUTH_HEADERS, "Idempotency-Key": "dbl-cancel-1"},
        json={"expected_version": 3},
    )
    assert c_ok.status_code == 200
    assert c_ok.json()["plan_version"] == 4
    assert (
        client.post(
            f"/api/guests/{target_gid}/cancel",
            headers={**AUTH_HEADERS, "Idempotency-Key": "dbl-cancel-1"},
            json={"expected_version": 4},
        ).status_code
        == 409
    )

    # Stale version + double-click on /api/plans/undo
    assert (
        client.post(
            "/api/plans/undo",
            headers={**AUTH_HEADERS, "Idempotency-Key": "stale-undo"},
            json={"expected_version": 3},
        ).status_code
        == 409
    )
    undo_ok = client.post(
        "/api/plans/undo",
        headers={**AUTH_HEADERS, "Idempotency-Key": "dbl-undo-1"},
        json={"expected_version": 4},
    )
    assert undo_ok.status_code == 200
    assert undo_ok.json()["state"]["plan_version"] == 5
    assert (
        client.post(
            "/api/plans/undo",
            headers={**AUTH_HEADERS, "Idempotency-Key": "dbl-undo-1"},
            json={"expected_version": 5},
        ).status_code
        == 409
    )


def test_undo_after_checkin_preserves_new_checked_in_table_and_seat(tmp_path: Path) -> None:
    tables = [
        Table(id="T1", name="T1 (Zone A)", heater_zone="A", accessible_seat_count=1, capacity=2),
        Table(id="T2", name="T2 (Zone B)", heater_zone="B", accessible_seat_count=1, capacity=2),
    ]
    guests = [
        Guest(id="G1", name="Elder", family_id="F1", needs_warmth=True, state="ASSIGNED"),
        Guest(id="G2", name="Youth", family_id="F2", needs_warmth=False, state="ASSIGNED"),
    ]
    custom = EventState(event_id="evt-undo-checkin", owner_id=OWNER_ID, tables=tables, guests=guests)
    client, _ = _make_client(tmp_path, custom_state=custom)
    eid = "evt-undo-checkin"

    v1 = client.post(f"/api/solve/initial?event_id={eid}", headers=AUTH_HEADERS).json()
    assert v1["state"]["plan_version"] == 1
    g2_v1 = next(g for g in v1["state"]["guests"] if g["id"] == "G2")

    # Approve a late family, shifting or placing another guest, then check G2 in at a different seat
    v2 = client.post(
        f"/api/proposals/approve?event_id={eid}",
        headers=AUTH_HEADERS,
        json={"proposal": {"family_id": "F3", "guest_names": ["VIP"], "needs_warmth": False}},
    ).json()
    assert v2["state"]["plan_version"] == 2
    alt_table = "T2" if g2_v1["table_id"] == "T1" else "T1"
    # Move & CHECKED_IN G2 onto seat 2 of its current table (different from v1 if moved, or explicit seat)
    g2_v2 = next(g for g in v2["state"]["guests"] if g["id"] == "G2")
    new_seat = 2 if (g2_v2["seat_number"] or 1) != 2 else 1
    chk = client.patch(
        f"/api/guests/G2/state?event_id={eid}",
        headers=AUTH_HEADERS,
        json={
            "state": "CHECKED_IN",
            "table_id": alt_table if alt_table != v1["state"]["guests"][0]["table_id"] else g2_v2["table_id"],
            "seat_number": new_seat,
        },
    )
    assert chk.status_code == 200
    g2_locked = next(g for g in chk.json()["guests"] if g["id"] == "G2")

    undo_resp = client.post(
        f"/api/plans/undo?event_id={eid}",
        headers=AUTH_HEADERS,
        json={"target_version": 1},
    )
    assert undo_resp.status_code == 200
    undo_data = undo_resp.json()
    assert "G2" in undo_data["respected_locked_guest_ids"]
    g2_after = next(g for g in undo_data["state"]["guests"] if g["id"] == "G2")
    assert g2_after["state"] == "CHECKED_IN"
    assert (g2_after["table_id"], g2_after["seat_number"]) == (
        g2_locked["table_id"],
        g2_locked["seat_number"],
    )


def test_both_heater_zones_failed_and_zero_free_seats_edge_cases(tmp_path: Path) -> None:
    # 1. Both zones failed on full 400-guest seeded plan
    client, _ = _make_client(tmp_path)
    seed_resp = client.post("/api/demo/seed", headers=AUTH_HEADERS).json()
    assert seed_resp["result"]["accepted"] is True

    fail_a = client.post("/api/events/heater-failure", headers=AUTH_HEADERS, json={"zone": "A"}).json()
    assert fail_a["result"]["accepted"] is True

    fail_b = client.post("/api/events/heater-failure", headers=AUTH_HEADERS, json={"zone": "B"}).json()
    assert fail_b["result"]["accepted"] is True
    assert fail_b["state"]["heater_zones_working"] == {"A": False, "B": False}
    warmth_total = sum(1 for g in fail_b["state"]["guests"] if g["needs_warmth"] and g["state"] != "CANCELLED")
    assert fail_b["result"]["metrics"]["cold_warmth_guests"] == warmth_total
    # With no warm tables remaining anywhere, repair moves nobody needlessly
    assert fail_b["result"]["metrics"]["moved_guests"] == 0
    assert len(fail_b["result"]["flagged_locked_warmth_guests"]) > 0

    # 2. Zero free seats: fill 100% of a 2-table (4 seats total) hall
    full_tables = [
        Table(id="T1", name="T1 (Warm B)", heater_zone="B", accessible_seat_count=1, capacity=2),
        Table(id="T2", name="T2 (Cold)", heater_zone="none", accessible_seat_count=1, capacity=2),
    ]
    full_guests = [
        Guest(id="G1", name="A1", family_id="F1", needs_warmth=False, state="ASSIGNED"),
        Guest(id="G2", name="A2", family_id="F1", needs_warmth=False, state="ASSIGNED"),
        Guest(id="G3", name="B1", family_id="F2", needs_warmth=True, state="ASSIGNED"),
        Guest(id="G4", name="B2", family_id="F2", needs_warmth=True, state="ASSIGNED"),
    ]
    full_state = EventState(
        event_id="evt-full",
        owner_id=OWNER_ID,
        tables=full_tables,
        guests=full_guests,
    )
    full_client, _ = _make_client(tmp_path / "full", custom_state=full_state)
    eid = "evt-full"
    init_full = full_client.post(f"/api/solve/initial?event_id={eid}", headers=AUTH_HEADERS).json()
    assert init_full["result"]["accepted"] is True
    assert init_full["result"]["metrics"]["cold_warmth_guests"] == 0

    # Adding 1 guest when 0 free seats remain -> Cost-of-a-Yes rejects clearly; approve returns 409
    coy = full_client.post(
        f"/api/proposals/cost-of-yes?event_id={eid}",
        headers=AUTH_HEADERS,
        json={"family_id": "F-EXTRA", "guest_names": ["Extra Guest"], "needs_warmth": True},
    )
    assert coy.status_code == 200
    coy_data = coy.json()
    assert coy_data["fits"] is False
    assert coy_data["persisted"] is False
    assert any("Seat shortage" in msg for msg in coy_data["blocking_constraints"])

    app_fail = full_client.post(
        f"/api/proposals/approve?event_id={eid}",
        headers=AUTH_HEADERS,
        json={
            "proposal": {"family_id": "F-EXTRA", "guest_names": ["Extra Guest"], "needs_warmth": True}
        },
    )
    assert app_fail.status_code == 409
    assert len(full_client.get(f"/api/state?event_id={eid}", headers=AUTH_HEADERS).json()["guests"]) == 4
