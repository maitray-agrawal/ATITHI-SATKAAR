from __future__ import annotations

import boto3
import pytest
from botocore.stub import ANY, Stubber

from app.storage import DynamoDBStateStore, OwnershipError, VersionConflictError
from app.synthetic_data import create_initial_event_state


def test_dynamodb_versioned_conditional_write_and_read() -> None:
    """Verify DynamoDBStateStore writes each plan version as its own item with owner_id conditional writes."""
    resource = boto3.resource("dynamodb", region_name="ap-south-1")
    table = resource.Table("atithi-satkaar-state")
    client = resource.meta.client

    owner = "owner-sub-123"
    state = create_initial_event_state(seed=2026, event_id="evt-1", owner_id=owner)
    state.has_valid_plan = True

    with Stubber(client) as stubber:
        stubber.add_response(
            "put_item",
            {},
            {
                "TableName": "atithi-satkaar-state",
                "Item": {
                    "PK": "EVENT#evt-1",
                    "SK": "VERSION#000001",
                    "version": 1,
                    "parent_version": 0,
                    "owner_id": owner,
                    "action": "SOLVE_INITIAL",
                    "created_at": ANY,
                    "has_valid_plan": True,
                    "payload": ANY,
                },
                "ConditionExpression": "attribute_not_exists(PK)",
            },
        )
        stubber.add_response(
            "put_item",
            {},
            {
                "TableName": "atithi-satkaar-state",
                "Item": {
                    "PK": "EVENT#evt-1",
                    "SK": "CURRENT",
                    "event_id": "evt-1",
                    "owner_id": owner,
                    "current_version": 1,
                    "previous_version": 0,
                    "has_valid_plan": True,
                    "updated_at": ANY,
                    "payload": ANY,
                },
                "ConditionExpression": "attribute_not_exists(PK) OR (current_version = :expected AND owner_id = :owner)",
                "ExpressionAttributeValues": {":expected": 0, ":owner": owner},
            },
        )

        expected_v1 = state.model_copy(update={"plan_version": 1, "previous_version": None})
        stubber.add_response(
            "get_item",
            {
                "Item": {
                    "PK": {"S": "EVENT#evt-1"},
                    "SK": {"S": "VERSION#000001"},
                    "owner_id": {"S": owner},
                    "version": {"N": "1"},
                    "payload": {"S": expected_v1.model_dump_json()},
                }
            },
            {
                "TableName": "atithi-satkaar-state",
                "Key": {
                    "PK": "EVENT#evt-1",
                    "SK": "VERSION#000001",
                },
            },
        )

        store = DynamoDBStateStore(
            table_name="atithi-satkaar-state",
            region="ap-south-1",
            table_resource=table,
        )
        committed = store.commit_version(
            state, expected_version=0, action="SOLVE_INITIAL", caller_owner_id=owner
        )
        assert committed.plan_version == 1
        loaded_v1 = store.load_version("evt-1", 1, caller_owner_id=owner)
        assert loaded_v1 is not None
        assert loaded_v1.plan_version == 1
        assert len(loaded_v1.guests) == 400
        stubber.assert_no_pending_responses()


def test_dynamodb_conditional_write_conflict_and_owner_check() -> None:
    resource = boto3.resource("dynamodb", region_name="ap-south-1")
    table = resource.Table("atithi-satkaar-state")
    client = resource.meta.client
    owner = "owner-sub-123"
    state = create_initial_event_state(seed=2026, event_id="evt-1", owner_id=owner)

    store = DynamoDBStateStore(
        table_name="atithi-satkaar-state",
        region="ap-south-1",
        table_resource=table,
    )

    with pytest.raises(OwnershipError):
        store.commit_version(
            state, expected_version=0, action="APPROVE", caller_owner_id="other-user"
        )

    with Stubber(client) as stubber:
        stubber.add_response(
            "put_item",
            {},
            {"TableName": "atithi-satkaar-state", "Item": ANY, "ConditionExpression": ANY},
        )
        stubber.add_client_error(
            "put_item",
            service_error_code="ConditionalCheckFailedException",
            service_message="The conditional request failed",
        )
        with pytest.raises(VersionConflictError):
            store.commit_version(
                state, expected_version=1, action="APPROVE", caller_owner_id=owner
            )

    # Verify save_state with expected_version also enforces DynamoDB ConditionExpression
    with Stubber(client) as stubber:
        stubber.add_client_error(
            "put_item",
            service_error_code="ConditionalCheckFailedException",
            service_message="The conditional request failed",
        )
        with pytest.raises(VersionConflictError):
            store.save_state(state, caller_owner_id=owner, expected_version=1)


def test_dynamodb_400_guest_version_item_under_400kb() -> None:
    """Verify a full 400-guest solved plan version item fits well below DynamoDB's 400 KB limit."""
    import json
    import atithi_solver
    from atithi_solver.reasons import build_placement_reasons
    from app.models import EventState, Table as ApiTable
    from app.solver import convert_solve_result, from_pure_guest

    fixture_event, fixture_res = atithi_solver.load_solved_demo_fixture()
    reasons = build_placement_reasons(
        fixture_event.guests,
        fixture_event.guests,
        fixture_event.tables,
        fixture_event.heater_zones_working,
    )
    state = EventState(
        event_id="evt-size-check",
        owner_id="owner-size-check",
        is_synthetic=True,
        heater_zones_working=dict(fixture_event.heater_zones_working),
        tables=[
            ApiTable(
                id=t.id,
                name=t.name,
                heater_zone=t.heater_zone,
                accessible_seat_count=t.accessible_seat_count,
                capacity=t.capacity,
            )
            for t in fixture_event.tables
        ],
        guests=[from_pure_guest(pg) for pg in fixture_event.guests],
        plan_version=1,
        has_valid_plan=True,
        last_solve=convert_solve_result(fixture_res),
        placement_reasons={gid: list(pr.reasons) for gid, pr in reasons.items()},
    )
    payload_bytes = state.model_dump_json().encode("utf-8")
    ddb_item = {
        "PK": "EVENT#evt-size-check",
        "SK": "VERSION#000001",
        "version": 1,
        "parent_version": 0,
        "owner_id": "owner-size-check",
        "action": "DEMO_SEED",
        "created_at": "2026-12-17T10:30:00+00:00",
        "has_valid_plan": True,
        "payload": payload_bytes.decode("utf-8"),
    }
    total_item_bytes = len(json.dumps(ddb_item).encode("utf-8"))
    assert len(state.guests) == 400
    assert total_item_bytes < 400 * 1024
    assert total_item_bytes < 400_000
