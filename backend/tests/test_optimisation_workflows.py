from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.auth import issue_signed_token
from app.main import create_app
from app.models import EventState, Guest, Table
from app.solver import run_strategy_comparison
from app.storage import LocalJsonStateStore

OWNER_ID = "owner-workflow-test"
AUTH_HEADERS = {"Authorization": f"Bearer {issue_signed_token(OWNER_ID)}"}


def _make_client(
    tmp_path: Path, custom_state: EventState | None = None
) -> tuple[TestClient, LocalJsonStateStore]:
    store = LocalJsonStateStore(str(tmp_path / "state.json"))
    if custom_state is not None:
        store.save_state(custom_state, caller_owner_id=OWNER_ID)
    app = create_app(store=store)
    return TestClient(app), store


def test_heater_failure_flags_locked_warmth_guests(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    init_data = client.post("/api/solve/initial", headers=AUTH_HEADERS).json()
    assert init_data["result"]["accepted"] is True

    zone_a_ids = {
        t["id"]
        for t in init_data["state"]["tables"]
        if t["heater_zone"] == "A"
    }
    warmth_zone_a = next(
        g
        for g in init_data["state"]["guests"]
        if g["needs_warmth"] and g["table_id"] in zone_a_ids
    )
    client.patch(
        f"/api/guests/{warmth_zone_a['id']}/state",
        headers=AUTH_HEADERS,
        json={"state": "SEATED"},
    )

    fail_resp = client.post(
        "/api/events/heater-failure", headers=AUTH_HEADERS, json={"zone": "A"}
    )
    assert fail_resp.status_code == 200
    data = fail_resp.json()
    assert data["result"]["accepted"] is True
    flagged = data["result"]["flagged_locked_warmth_guests"]
    assert any(f["guest_id"] == warmth_zone_a["id"] for f in flagged)
    post_guest = next(
        g for g in data["state"]["guests"] if g["id"] == warmth_zone_a["id"]
    )
    assert post_guest["table_id"] == warmth_zone_a["table_id"]


def test_cost_of_yes_dry_run_writes_nothing_and_approve_reject(tmp_path: Path) -> None:
    client, store = _make_client(tmp_path)
    init_data = client.post("/api/solve/initial", headers=AUTH_HEADERS).json()
    v1 = init_data["state"]["plan_version"]
    eid = init_data["state"]["event_id"]
    assert v1 == 1

    dry_ok = client.post(
        "/api/proposals/cost-of-yes",
        headers=AUTH_HEADERS,
        json={
            "family_id": "FAM-COY-OK",
            "guest_names": ["Kaka Ji", "Kaki Ji", "Chintu"],
            "needs_warmth": True,
            "needs_accessible_seat": True,
        },
    )
    assert dry_ok.status_code == 200
    ok_body = dry_ok.json()
    assert ok_body["dry_run"] is True
    assert ok_body["persisted"] is False
    assert ok_body["fits"] is True
    assert ok_body["proposed_guest_count"] == 3
    assert len(ok_body["proposed_guests_preview"]) == 3
    assert store.load_state(eid, OWNER_ID).plan_version == v1
    assert len(store.load_state(eid, OWNER_ID).guests) == 400
    assert len(store.list_versions(eid, OWNER_ID)) == 1

    rej = client.post(
        "/api/proposals/reject",
        headers=AUTH_HEADERS,
        json={"family_id": "FAM-COY-OK", "reason": "No extra guests"},
    )
    assert rej.status_code == 200
    assert rej.json()["rejected"] is True
    assert rej.json()["plan_updated"] is False
    assert len(store.list_versions(eid, OWNER_ID)) == 1

    for batch in range(2):
        app_resp = client.post(
            "/api/proposals/approve",
            headers=AUTH_HEADERS,
            json={
                "proposal": {
                    "family_id": f"FAM-BATCH-{batch}",
                    "guest_names": [f"B{batch}-{i}" for i in range(8)],
                    "needs_warmth": False,
                    "needs_accessible_seat": False,
                }
            },
        )
        assert app_resp.status_code == 200

    assert store.load_state(eid, OWNER_ID).plan_version == 3
    assert len(store.load_state(eid, OWNER_ID).guests) == 416

    dry_no_fit = client.post(
        "/api/proposals/cost-of-yes",
        headers=AUTH_HEADERS,
        json={
            "family_id": "FAM-OVERFLOW",
            "guest_names": [f"Overflow {i}" for i in range(6)],
            "needs_warmth": True,
            "needs_accessible_seat": False,
        },
    )
    assert dry_no_fit.status_code == 200
    no_fit_body = dry_no_fit.json()
    assert no_fit_body["fits"] is False
    assert any("Seat shortage" in msg for msg in no_fit_body["blocking_constraints"])
    assert store.load_state(eid, OWNER_ID).plan_version == 3
    assert len(store.load_state(eid, OWNER_ID).guests) == 416


def test_cancellation_moves_nobody_unless_asked(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    init_data = client.post("/api/solve/initial", headers=AUTH_HEADERS).json()
    before_guests = init_data["state"]["guests"]
    target = before_guests[10]

    cancel_resp = client.post(
        f"/api/guests/{target['id']}/cancel",
        headers=AUTH_HEADERS,
        json={"run_repair": False},
    )
    assert cancel_resp.status_code == 200
    after_state = cancel_resp.json()
    assert after_state["plan_version"] == 2

    for prev, curr in zip(before_guests, after_state["guests"]):
        if curr["id"] == target["id"]:
            assert curr["state"] == "CANCELLED"
            assert curr["table_id"] is None
            assert curr["seat_number"] is None
        else:
            assert (curr["table_id"], curr["seat_number"]) == (
                prev["table_id"],
                prev["seat_number"],
            )


def test_undo_restores_previous_version_and_respects_new_locks(tmp_path: Path) -> None:
    tables = [
        Table(id="T1", name="T1", heater_zone="B", accessible_seat_count=1, capacity=2),
        Table(id="T2", name="T2", heater_zone="A", accessible_seat_count=1, capacity=2),
    ]
    eid = "evt-owner-workflow-test"
    base_state = EventState(
        event_id=eid,
        owner_id=OWNER_ID,
        heater_zones_working={"A": True, "B": True},
        tables=tables,
        guests=[
            Guest(id="G1", name="Host", family_id="F1", state="ASSIGNED"),
            Guest(id="G2", name="Elder", family_id="F2", needs_warmth=True, state="ASSIGNED"),
        ],
    )
    client, store = _make_client(tmp_path, custom_state=base_state)
    v1_resp = client.post(f"/api/solve/initial?event_id={eid}", headers=AUTH_HEADERS).json()
    v1_guests = {g["id"]: g for g in v1_resp["state"]["guests"]}

    v2_resp = client.post(
        f"/api/proposals/approve?event_id={eid}",
        headers=AUTH_HEADERS,
        json={"proposal": {"family_id": "F3", "guest_names": ["New Guest"], "needs_warmth": True}},
    ).json()
    assert v2_resp["state"]["plan_version"] == 2
    g3_v2 = next(g for g in v2_resp["state"]["guests"] if g["family_id"] == "F3")

    client.patch(
        f"/api/guests/{g3_v2['id']}/state?event_id={eid}",
        headers=AUTH_HEADERS,
        json={"state": "SEATED"},
    )

    undo_resp = client.post(
        f"/api/plans/undo?event_id={eid}",
        headers=AUTH_HEADERS,
        json={"target_version": 1},
    )
    assert undo_resp.status_code == 200
    undo_data = undo_resp.json()
    assert undo_data["restored_from_version"] == 1
    assert undo_data["state"]["plan_version"] == 3
    assert g3_v2["id"] in undo_data["respected_locked_guest_ids"]
    g3_after = next(g for g in undo_data["state"]["guests"] if g["id"] == g3_v2["id"])
    assert g3_after["state"] == "SEATED"
    assert g3_after["table_id"] == g3_v2["table_id"]
    assert len(store.list_versions(eid, OWNER_ID)) == 3
    assert "G1" in v1_guests


def test_all_guests_locked_heater_failure_and_compare(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    init_data = client.post("/api/solve/initial", headers=AUTH_HEADERS).json()
    assert init_data["result"]["accepted"] is True

    state = client.get("/api/state", headers=AUTH_HEADERS).json()
    for g in state["guests"]:
        if g["state"] != "CANCELLED":
            client.patch(
                f"/api/guests/{g['id']}/state",
                headers=AUTH_HEADERS,
                json={"state": "SEATED"},
            )

    fail_resp = client.post(
        "/api/events/heater-failure", headers=AUTH_HEADERS, json={"zone": "A"}
    ).json()
    assert fail_resp["result"]["accepted"] is True
    assert fail_resp["result"]["metrics"]["moved_guests"] == 0
    assert fail_resp["result"]["metrics"]["locked_guests"] == 400
    assert (
        len(fail_resp["result"]["flagged_locked_warmth_guests"])
        == fail_resp["result"]["metrics"]["cold_warmth_guests"]
    )

    cmp_resp = client.post("/api/compare", headers=AUTH_HEADERS)
    assert cmp_resp.status_code == 200
    cmp_data = cmp_resp.json()
    assert cmp_data["locked_guests"] == 400
    for entry in cmp_data["entries"]:
        assert entry["accepted"] is True
        assert entry["guests_moved"] == 0


def test_comparison_three_strategies_on_identical_input() -> None:
    tables = [
        Table(id="T1", name="T1", heater_zone="A", accessible_seat_count=1, capacity=4),
        Table(id="T2", name="T2", heater_zone="B", accessible_seat_count=1, capacity=4),
    ]
    guests = [
        Guest(id="G1", name="W1", family_id="F1", needs_warmth=True, table_id="T1", seat_number=2, block_id="F1#1"),
        Guest(id="G2", name="W2", family_id="F1", needs_warmth=True, table_id="T1", seat_number=3, block_id="F1#1"),
        Guest(id="G3", name="W3", family_id="F1", needs_warmth=True, table_id="T1", seat_number=4, block_id="F1#1"),
        Guest(id="G4", name="W4", family_id="F1", needs_warmth=True, table_id="T1", seat_number=1, block_id="F1#1"),
        Guest(id="G5", name="C1", family_id="F2", needs_warmth=False, table_id="T2", seat_number=2, block_id="F2#1"),
        Guest(id="G6", name="C2", family_id="F2", needs_warmth=False, table_id="T2", seat_number=3, block_id="F2#1"),
        Guest(id="G7", name="C3", family_id="F3", needs_warmth=False, table_id="T2", seat_number=4, block_id="F3#1"),
        Guest(id="G8", name="C4", family_id="F3", needs_warmth=False, table_id="T2", seat_number=1, block_id="F3#1"),
    ]
    state = EventState(
        event_id="evt-cmp",
        owner_id=OWNER_ID,
        heater_zones_working={"A": False, "B": True},
        tables=tables,
        guests=guests,
        has_valid_plan=True,
        plan_version=1,
    )
    cmp = run_strategy_comparison(state)
    by_name = {e.strategy: e for e in cmp.entries}
    assert by_name["repair"].guests_left_cold == 0
    assert by_name["full_resolve"].guests_left_cold == 0
    assert by_name["greedy_swap"].guests_left_cold == 4
    assert by_name["greedy_swap"].label == "single-swap greedy"
    assert cmp.budget_seconds <= 20.0
    assert cmp.total_duration_ms < 29000.0


def test_compare_api_uses_shared_budget_and_single_swap_greedy_label(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    seed_resp = client.post("/api/demo/seed", headers=AUTH_HEADERS)
    assert seed_resp.status_code == 200
    client.patch("/api/heater-zones", headers=AUTH_HEADERS, json={"heater_zones_working": {"A": False, "B": True}})

    cmp_resp = client.post("/api/compare", headers=AUTH_HEADERS)
    assert cmp_resp.status_code == 200
    data = cmp_resp.json()
    assert data["budget_seconds"] <= 20.0
    assert data["total_duration_ms"] < 29000.0
    by_name = {e["strategy"]: e for e in data["entries"]}
    assert by_name["greedy_swap"]["label"] == "single-swap greedy"


def test_demo_seed_loads_40_percent_checked_in_and_reasons(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    resp = client.post("/api/demo/seed", headers=AUTH_HEADERS)
    assert resp.status_code == 200
    data = resp.json()
    guests = data["state"]["guests"]
    tables = data["state"]["tables"]
    assert len(guests) == 400
    assert len(tables) == 42
    checked_in = sum(1 for g in guests if g["state"] == "CHECKED_IN")
    assert 150 <= checked_in <= 175
    assert len(data["state"]["placement_reasons"]) == 400
    assert len(data["state"]["placement_reasons"]["G001"]) >= 1
