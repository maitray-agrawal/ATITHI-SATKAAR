from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi.testclient import TestClient

from app.auth import issue_signed_token
from app.main import create_app
from app.storage import LocalJsonStateStore


def _make_client(tmp_path: Path) -> tuple[TestClient, LocalJsonStateStore]:
    store = LocalJsonStateStore(str(tmp_path / "state.json"))
    app = create_app(store=store)
    return TestClient(app), store


def _auth_headers(owner_id: str, ttl_seconds: int = 3600) -> dict[str, str]:
    token = issue_signed_token(owner_id, ttl_seconds=ttl_seconds)
    return {"Authorization": f"Bearer {token}"}


def test_no_token_rejected_401(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    assert client.get("/health").status_code == 200
    assert client.get("/api/state").status_code == 401
    assert client.post("/api/solve/initial").status_code == 401
    assert (
        client.post(
            "/api/proposals/approve",
            json={"proposal": {"family_id": "F1", "guest_names": ["A"]}},
        ).status_code
        == 401
    )


def test_expired_token_rejected_401(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    expired_headers = _auth_headers("user-a", ttl_seconds=-120)
    resp = client.get("/api/state", headers=expired_headers)
    assert resp.status_code == 401
    assert "expired" in resp.json()["detail"].lower()


def test_another_users_event_rejected_403_and_never_uses_body_identity(
    tmp_path: Path,
) -> None:
    client, _ = _make_client(tmp_path)
    headers_a = _auth_headers("user-alpha")
    headers_b = _auth_headers("user-beta")

    # User A initializes event evt-alpha
    init_a = client.post(
        "/api/solve/initial?event_id=evt-alpha",
        headers=headers_a,
    )
    assert init_a.status_code == 200
    assert init_a.json()["state"]["owner_id"] == "user-alpha"

    # User B cannot read or mutate User A's event
    assert (
        client.get("/api/state?event_id=evt-alpha", headers=headers_b).status_code
        == 403
    )
    assert (
        client.post("/api/solve/repair?event_id=evt-alpha", headers=headers_b).status_code
        == 403
    )
    assert (
        client.post(
            "/api/proposals/approve?event_id=evt-alpha",
            headers=headers_b,
            json={
                "owner_id": "user-alpha",  # Must be ignored!
                "proposal": {"family_id": "FAM-SPOOF", "guest_names": ["Spoof"]},
            },
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/guests/G001/cancel?event_id=evt-alpha",
            headers=headers_b,
            json={},
        ).status_code
        == 403
    )


def test_judge_demo_login_sees_only_synthetic_data(tmp_path: Path) -> None:
    client, store = _make_client(tmp_path)
    # Judge demo login issues a valid expiring synthetic-only token
    login_resp = client.post("/api/auth/judge-demo")
    assert login_resp.status_code == 200
    body = login_resp.json()
    assert body["synthetic_only"] is True
    judge_headers = {"Authorization": f"Bearer {body['token']}"}

    # Judge can access their own synthetic event
    state_resp = client.get("/api/state", headers=judge_headers)
    assert state_resp.status_code == 200
    assert state_resp.json()["is_synthetic"] is True

    # Judge cannot access another user's event
    headers_a = _auth_headers("user-alpha")
    client.post("/api/solve/initial?event_id=evt-real", headers=headers_a)
    assert (
        client.get("/api/state?event_id=evt-real", headers=judge_headers).status_code
        == 403
    )

    # Even if an event owned by judge-demo were flagged non-synthetic, access is denied
    judge_state = store.load_state("evt-nonsynth", "judge-demo-synthetic")
    judge_state.is_synthetic = False
    store.save_state(judge_state, caller_owner_id="judge-demo-synthetic")
    assert (
        client.get("/api/state?event_id=evt-nonsynth", headers=judge_headers).status_code
        == 403
    )


def test_oversized_input_rejected_422_and_413(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    headers = _auth_headers("user-size")
    client.post("/api/solve/initial", headers=headers)

    # 1. List size > 10 guest_names -> 422
    too_many = client.post(
        "/api/proposals/cost-of-yes",
        headers=headers,
        json={
            "family_id": "FAM-BIG",
            "guest_names": [f"Guest {i}" for i in range(11)],
        },
    )
    assert too_many.status_code == 422

    # 2. Request payload > 256 KB -> 413
    huge_payload = '{"family_id":"FAM-HUGE","guest_names":["' + ("A" * (270 * 1024)) + '"]}'
    oversized = client.post(
        "/api/proposals/cost-of-yes",
        headers={**headers, "Content-Type": "application/json"},
        content=huge_payload,
    )
    assert oversized.status_code == 413


def test_concurrent_approval_and_duplicate_submission_rejected_409(
    tmp_path: Path,
) -> None:
    client, _ = _make_client(tmp_path)
    headers = _auth_headers("user-conc")

    init = client.post("/api/solve/initial", headers=headers)
    assert init.status_code == 200
    assert init.json()["state"]["plan_version"] == 1

    # 1. Duplicate Idempotency-Key submission -> second call gets 409
    r1 = client.post(
        "/api/proposals/approve",
        headers={**headers, "Idempotency-Key": "approve-once-key"},
        json={
            "expected_version": 1,
            "proposal": {"family_id": "FAM-IDEMP", "guest_names": ["Asha"]},
        },
    )
    assert r1.status_code == 200
    r2 = client.post(
        "/api/proposals/approve",
        headers={**headers, "Idempotency-Key": "approve-once-key"},
        json={
            "expected_version": 2,
            "proposal": {"family_id": "FAM-IDEMP-2", "guest_names": ["Bina"]},
        },
    )
    assert r2.status_code == 409

    # 2. Stale expected_version -> 409
    stale = client.post(
        "/api/proposals/approve",
        headers=headers,
        json={
            "expected_version": 1,
            "proposal": {"family_id": "FAM-STALE", "guest_names": ["Chetan"]},
        },
    )
    assert stale.status_code == 409

    # 3. Concurrent approval racing on expected_version=2 -> one 200, one 409
    def fire_approve(idx: int) -> int:
        resp = client.post(
            "/api/proposals/approve",
            headers=headers,
            json={
                "expected_version": 2,
                "proposal": {"family_id": f"FAM-RACE-{idx}", "guest_names": [f"Race{idx}"]},
            },
        )
        return resp.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = sorted(pool.map(fire_approve, [1, 2]))
    assert statuses == [200, 409]


def test_no_guest_details_in_logs(tmp_path: Path, caplog) -> None:
    client, _ = _make_client(tmp_path)
    headers = _auth_headers("user-logs")

    with caplog.at_level(logging.INFO, logger="atithi_satkaar"):
        init = client.post("/api/solve/initial", headers=headers).json()
        g0 = init["state"]["guests"][0]
        client.patch(
            f"/api/guests/{g0['id']}/state",
            headers=headers,
            json={"state": "CHECKED_IN"},
        )
        client.post(
            f"/api/guests/{g0['id']}/unlock",
            headers=headers,
            json={"reason": "Secret VIP guest reason"},
        )
        client.post("/api/events/heater-failure", headers=headers, json={"zone": "A"})

    joined = "\n".join(rec.getMessage() + str(getattr(rec, "cw_fields", "")) for rec in caplog.records)
    assert g0["name"] not in joined
    assert g0["family_id"] not in joined
    assert "Secret VIP guest reason" not in joined


def test_cognito_mode_never_falls_back_to_hs256_or_default_secret(monkeypatch) -> None:
    from dataclasses import replace
    import pytest
    from fastapi import HTTPException
    import app.auth as auth_mod

    cognito_settings = replace(
        auth_mod.settings,
        auth_mode="cognito",
        jwt_secret="",
        cognito_user_pool_id="ap-south-1_TestPool",
        cognito_app_client_id="testclientid",
        cognito_judge_username="",
        cognito_judge_password="",
    )
    monkeypatch.setattr(auth_mod, "settings", cognito_settings)

    with pytest.raises(HTTPException) as exc_info:
        auth_mod.issue_judge_demo_credentials()
    assert exc_info.value.status_code == 503

    with pytest.raises(HTTPException) as exc_token:
        auth_mod.issue_signed_token("any-user")
    assert exc_token.value.status_code == 500


def test_checkin_and_unlock_reject_stale_expected_version(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    headers = _auth_headers("user-ver-guard")
    init = client.post("/api/solve/initial", headers=headers).json()
    g0_id = init["state"]["guests"][0]["id"]
    assert init["state"]["plan_version"] == 1

    # Stale expected_version on check-in -> 409
    stale_checkin = client.patch(
        f"/api/guests/{g0_id}/state",
        headers=headers,
        json={"state": "CHECKED_IN", "expected_version": 0},
    )
    assert stale_checkin.status_code == 409

    # Valid expected_version=1 succeeds conditionally
    ok_checkin = client.patch(
        f"/api/guests/{g0_id}/state",
        headers=headers,
        json={"state": "CHECKED_IN", "expected_version": 1},
    )
    assert ok_checkin.status_code == 200
    assert ok_checkin.json()["plan_version"] == 1

    # Stale expected_version on unlock -> 409
    stale_unlock = client.post(
        f"/api/guests/{g0_id}/unlock",
        headers=headers,
        json={"reason": "Stale attempt", "expected_version": 0},
    )
    assert stale_unlock.status_code == 409

    # Valid expected_version=1 succeeds conditionally
    ok_unlock = client.post(
        f"/api/guests/{g0_id}/unlock",
        headers=headers,
        json={"reason": "Valid unlock", "expected_version": 1},
    )
    assert ok_unlock.status_code == 200
    assert ok_unlock.json()["plan_version"] == 1


def test_input_path_bounds_cors_and_sam_judge_throttling(tmp_path: Path) -> None:
    import app.config as cfg_mod

    client, _ = _make_client(tmp_path)
    headers = _auth_headers("user-bounds")

    # 1. Invalid path/query parameters rejected with 422
    assert client.get("/api/plans/versions/0", headers=headers).status_code == 422
    assert client.post("/api/demo/seed?seed=-5", headers=headers).status_code == 422
    assert (
        client.post(
            "/api/guests/bad$id/unlock",
            headers=headers,
            json={"reason": "test"},
        ).status_code
        == 422
    )
    assert (
        client.patch(
            "/api/tables/bad.table/accessibility",
            headers=headers,
            json={"accessible_seat_count": 1},
        ).status_code
        == 422
    )

    # 2. CORS never allows wildcard * or disallowed origins
    assert "*" not in cfg_mod.settings.cors_allow_origins
    disallowed = client.get(
        "/health",
        headers={"Origin": "https://evil.example.com"},
    )
    assert disallowed.status_code == 200
    assert "access-control-allow-origin" not in {
        k.lower(): v for k, v in disallowed.headers.items()
    }

    # 3. SAM template enforces tighter throttling on POST /api/auth/judge-demo
    tpl_path = Path(__file__).resolve().parents[2] / "infra" / "template.yaml"
    tpl_text = tpl_path.read_text(encoding="utf-8")
    assert '"POST /api/auth/judge-demo":' in tpl_text
    assert "ThrottlingBurstLimit: 5" in tpl_text
    assert "ThrottlingRateLimit: 2" in tpl_text
