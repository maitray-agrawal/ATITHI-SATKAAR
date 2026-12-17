from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.auth import issue_signed_token
from app.main import create_app
from app.storage import LocalJsonStateStore


def _make_client(tmp_path: Path) -> tuple[TestClient, dict[str, str]]:
    store = LocalJsonStateStore(str(tmp_path / "state.json"))
    app = create_app(store=store)
    headers = {"Authorization": f"Bearer {issue_signed_token('owner-api-test')}"}
    return TestClient(app), headers


def test_api_initial_disruption_unlock_and_repair_flow(tmp_path: Path) -> None:
    client, headers = _make_client(tmp_path)

    # 1. Health (/health with OR-Tools trivial CP-SAT check) & initial synthetic state
    root_health = client.get("/health")
    assert root_health.status_code == 200
    root_json = root_health.json()
    assert root_json["status"] == "ok"
    assert root_json["ortools"]["status"] == "OPTIMAL"
    assert root_json["ortools"]["objective"] == 2
    assert root_json["ortools"]["x"] == 1

    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["resource_slug"] == "atithi-satkaar"
    assert health.json()["ortools"]["status"] == "OPTIMAL"

    state_resp = client.get("/api/state", headers=headers)
    assert state_resp.status_code == 200
    state = state_resp.json()
    assert len(state["guests"]) == 400
    assert len(state["tables"]) == 42
    assert state["has_valid_plan"] is False

    # 2. Initial solve
    init_resp = client.post("/api/solve/initial", headers=headers)
    assert init_resp.status_code == 200
    init_data = init_resp.json()
    assert init_data["result"]["accepted"] is True
    assert init_data["state"]["has_valid_plan"] is True
    assert init_data["state"]["plan_version"] == 1
    assert init_data["result"]["metrics"]["cold_warmth_guests"] == 0

    # 3. Lock a guest on T01
    t01_guest = next(
        g for g in init_data["state"]["guests"] if g["table_id"] == "T01"
    )
    lock_resp = client.patch(
        f"/api/guests/{t01_guest['id']}/state",
        headers=headers,
        json={"state": "CHECKED_IN"},
    )
    assert lock_resp.status_code == 200

    # 4. PATCH state cannot bypass single-guest unlock
    bypass_resp = client.patch(
        f"/api/guests/{t01_guest['id']}/state",
        headers=headers,
        json={"state": "ASSIGNED"},
    )
    assert bypass_resp.status_code == 403

    # 5. Owner unlocks one guest at a time via /unlock
    unlock_resp = client.post(
        f"/api/guests/{t01_guest['id']}/unlock",
        headers=headers,
        json={"reason": "Heater A failed, moving family to Zone B"},
    )
    assert unlock_resp.status_code == 200
    unlocked_guest = next(
        g for g in unlock_resp.json()["guests"] if g["id"] == t01_guest["id"]
    )
    assert unlocked_guest["state"] == "ASSIGNED"

    # 6. Simulate Heater Zone A failure + repair
    sim_resp = client.post(
        "/api/disruptions/simulate",
        headers=headers,
        json={"scenario": "heater_zone_a_failure", "auto_repair": True},
    )
    assert sim_resp.status_code == 200
    sim_data = sim_resp.json()
    assert sim_data["result"]["accepted"] is True
    assert sim_data["state"]["heater_zones_working"]["A"] is False
    assert sim_data["state"]["plan_version"] == 2


def test_failed_repair_preserves_valid_plan(tmp_path: Path) -> None:
    client, headers = _make_client(tmp_path)
    init_data = client.post("/api/solve/initial", headers=headers).json()
    assert init_data["result"]["accepted"] is True
    prev_version = init_data["state"]["plan_version"]

    # Force an impossible accessibility drop on a table with a locked accessible guest
    acc_guest = next(
        g
        for g in init_data["state"]["guests"]
        if g["needs_accessible_seat"] and g["table_id"]
    )
    lock_resp = client.patch(
        f"/api/guests/{acc_guest['id']}/state",
        headers=headers,
        json={"state": "SEATED"},
    )
    prev_version = lock_resp.json()["plan_version"]
    client.patch(
        f"/api/tables/{acc_guest['table_id']}/accessibility",
        headers=headers,
        json={"accessible_seat_count": 0},
    )

    repair_resp = client.post("/api/solve/repair", headers=headers)
    assert repair_resp.status_code == 200
    repair_data = repair_resp.json()
    assert repair_data["result"]["accepted"] is False
    assert repair_data["result"]["plan_updated"] is False
    assert repair_data["result"]["overall_status"] == "INFEASIBLE"
    # Plan version and previous guest assignment are preserved!
    assert repair_data["state"]["plan_version"] == prev_version
    preserved_guest = next(
        g for g in repair_data["state"]["guests"] if g["id"] == acc_guest["id"]
    )
    assert preserved_guest["table_id"] == acc_guest["table_id"]
    assert preserved_guest["seat_number"] == acc_guest["seat_number"]
