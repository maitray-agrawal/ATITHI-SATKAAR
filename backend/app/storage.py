from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime, timezone
from typing import Protocol

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from .config import settings
from .models import EventState, PlanVersionSummary
from .synthetic_data import create_initial_event_state


class VersionConflictError(RuntimeError):
    """Raised when a conditional write fails due to stale current_version."""


class OwnershipError(PermissionError):
    """Raised when a caller attempts to read or write another owner's event."""


class DuplicateSubmissionError(RuntimeError):
    """Raised when an identical Idempotency-Key submission is replayed."""


def default_event_id_for_owner(owner_id: str) -> str:
    """Derive a deterministic, safe default event_id scoped to the authenticated owner."""
    slug = re.sub(r"[^A-Za-z0-9_-]", "_", owner_id)[:40].strip("_") or "user"
    return f"evt-{slug}"


class StateStore(Protocol):
    """Owner-scoped, versioned persistence interface."""

    def load_state(
        self,
        event_id: str,
        owner_id: str,
        *,
        is_judge_demo: bool = False,
    ) -> EventState: ...

    def save_state(
        self,
        state: EventState,
        caller_owner_id: str,
        *,
        expected_version: int | None = None,
    ) -> EventState: ...

    def commit_version(
        self,
        state: EventState,
        expected_version: int,
        action: str,
        caller_owner_id: str,
    ) -> EventState: ...

    def load_version(
        self,
        event_id: str,
        version: int,
        caller_owner_id: str,
    ) -> EventState | None: ...

    def list_versions(
        self,
        event_id: str,
        caller_owner_id: str,
    ) -> list[PlanVersionSummary]: ...

    def register_idempotency_key(
        self,
        event_id: str,
        owner_id: str,
        idempotency_key: str,
    ) -> None: ...

    def reset_state(
        self,
        event_id: str,
        owner_id: str,
        seed: int = 2026,
    ) -> EventState: ...


class LocalJsonStateStore:
    """Thread-safe local JSON store enforcing owner_id isolation, idempotency, and conditional writes."""

    def __init__(self, path: str) -> None:
        self._base_path = path
        self._lock = threading.Lock()

    def _data_path(self) -> str:
        return self._base_path

    def _read_db_unlocked(self) -> dict:
        if not os.path.exists(self._base_path):
            return {"events": {}, "versions": {}, "idempotency": {}}
        with open(self._base_path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        if "events" not in raw:
            return {"events": {}, "versions": {}, "idempotency": {}}
        return raw

    def _write_db_unlocked(self, db: dict) -> None:
        os.makedirs(os.path.dirname(self._base_path), exist_ok=True)
        tmp_path = f"{self._base_path}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(db, fh, indent=2)
        os.replace(tmp_path, self._base_path)

    def load_state(
        self,
        event_id: str,
        owner_id: str,
        *,
        is_judge_demo: bool = False,
    ) -> EventState:
        with self._lock:
            db = self._read_db_unlocked()
            existing = db["events"].get(event_id)
            if existing is not None:
                state = EventState.model_validate(existing)
                if state.owner_id != owner_id:
                    raise OwnershipError("Access denied: event belongs to another owner.")
                if is_judge_demo and not state.is_synthetic:
                    raise OwnershipError("Judge demo accounts may only access synthetic data.")
                return state

            state = create_initial_event_state(event_id=event_id, owner_id=owner_id)
            db["events"][event_id] = state.model_dump(mode="json")
            self._write_db_unlocked(db)
            return state

    def save_state(
        self,
        state: EventState,
        caller_owner_id: str,
        *,
        expected_version: int | None = None,
    ) -> EventState:
        with self._lock:
            if state.owner_id != caller_owner_id:
                raise OwnershipError("Access denied: owner_id mismatch.")
            db = self._read_db_unlocked()
            existing = db["events"].get(state.event_id)
            if existing is not None and existing.get("owner_id") != caller_owner_id:
                raise OwnershipError("Access denied: event belongs to another owner.")
            if expected_version is not None:
                current_on_disk = int(existing.get("plan_version", 0)) if existing else 0
                if current_on_disk != expected_version:
                    raise VersionConflictError(
                        f"Version conflict: expected current_version={expected_version}, found {current_on_disk}."
                    )
            db["events"][state.event_id] = state.model_dump(mode="json")
            self._write_db_unlocked(db)
            return state

    def commit_version(
        self,
        state: EventState,
        expected_version: int,
        action: str,
        caller_owner_id: str,
    ) -> EventState:
        with self._lock:
            if state.owner_id != caller_owner_id:
                raise OwnershipError("Access denied: owner_id mismatch.")
            db = self._read_db_unlocked()
            existing = db["events"].get(state.event_id)
            if existing is not None and existing.get("owner_id") != caller_owner_id:
                raise OwnershipError("Access denied: event belongs to another owner.")
            current_on_disk = int(existing.get("plan_version", 0)) if existing else 0
            if current_on_disk != expected_version:
                raise VersionConflictError(
                    f"Version conflict: expected current_version={expected_version}, found {current_on_disk}."
                )

            new_version = expected_version + 1
            state.plan_version = new_version
            state.previous_version = expected_version if expected_version > 0 else None
            now_iso = datetime.now(timezone.utc).isoformat()

            evt_versions = db["versions"].setdefault(state.event_id, {})
            evt_versions[str(new_version)] = {
                "version": new_version,
                "parent_version": state.previous_version,
                "owner_id": caller_owner_id,
                "action": action,
                "created_at": now_iso,
                "has_valid_plan": state.has_valid_plan,
                "payload": state.model_dump(mode="json"),
            }
            db["events"][state.event_id] = state.model_dump(mode="json")
            self._write_db_unlocked(db)
            return state

    def load_version(
        self,
        event_id: str,
        version: int,
        caller_owner_id: str,
    ) -> EventState | None:
        with self._lock:
            db = self._read_db_unlocked()
            existing = db["events"].get(event_id)
            if existing is not None and existing.get("owner_id") != caller_owner_id:
                raise OwnershipError("Access denied: event belongs to another owner.")
            entry = db["versions"].get(event_id, {}).get(str(version))
            if not entry:
                return None
            if entry.get("owner_id") != caller_owner_id:
                raise OwnershipError("Access denied: event version belongs to another owner.")
            return EventState.model_validate(entry["payload"])

    def list_versions(
        self,
        event_id: str,
        caller_owner_id: str,
    ) -> list[PlanVersionSummary]:
        with self._lock:
            db = self._read_db_unlocked()
            existing = db["events"].get(event_id)
            if existing is not None and existing.get("owner_id") != caller_owner_id:
                raise OwnershipError("Access denied: event belongs to another owner.")
            evt_versions = db["versions"].get(event_id, {})
            items = [
                PlanVersionSummary(
                    version=int(v["version"]),
                    parent_version=v.get("parent_version"),
                    action=v["action"],
                    created_at=v["created_at"],
                    has_valid_plan=bool(v.get("has_valid_plan", False)),
                )
                for v in evt_versions.values()
                if v.get("owner_id") == caller_owner_id
            ]
            return sorted(items, key=lambda item: item.version)

    def register_idempotency_key(
        self,
        event_id: str,
        owner_id: str,
        idempotency_key: str,
    ) -> None:
        with self._lock:
            db = self._read_db_unlocked()
            key = f"{event_id}#{owner_id}#{idempotency_key}"
            seen = db.setdefault("idempotency", {})
            if key in seen:
                raise DuplicateSubmissionError("Duplicate submission rejected.")
            seen[key] = datetime.now(timezone.utc).isoformat()
            self._write_db_unlocked(db)

    def reset_state(
        self,
        event_id: str,
        owner_id: str,
        seed: int = 2026,
    ) -> EventState:
        with self._lock:
            db = self._read_db_unlocked()
            existing = db["events"].get(event_id)
            if existing is not None and existing.get("owner_id") != owner_id:
                raise OwnershipError("Access denied: event belongs to another owner.")
            state = create_initial_event_state(
                seed=seed, event_id=event_id, owner_id=owner_id
            )
            db["events"][event_id] = state.model_dump(mode="json")
            db["versions"][event_id] = {}
            self._write_db_unlocked(db)
            return state


class DynamoDBStateStore:
    """AWS DynamoDB store with per-event PK, version SKs, owner_id checks, and conditional writes."""

    def __init__(
        self,
        table_name: str,
        region: str,
        endpoint_url: str | None = None,
        table_resource: object | None = None,
    ) -> None:
        self._table_name = table_name
        if table_resource is not None:
            self._table = table_resource
        else:
            kwargs: dict[str, str] = {"region_name": region}
            if endpoint_url:
                kwargs["endpoint_url"] = endpoint_url
            self._dynamodb = boto3.resource("dynamodb", **kwargs)
            self._table = self._dynamodb.Table(table_name)
        self._current_sk = "CURRENT"

    @staticmethod
    def _pk(event_id: str) -> str:
        return f"EVENT#{event_id}"

    @staticmethod
    def _version_sk(version: int) -> str:
        return f"VERSION#{version:06d}"

    @staticmethod
    def _idemp_sk(owner_id: str, idempotency_key: str) -> str:
        return f"IDEMP#{owner_id}#{idempotency_key}"

    def load_state(
        self,
        event_id: str,
        owner_id: str,
        *,
        is_judge_demo: bool = False,
    ) -> EventState:
        try:
            resp = self._table.get_item(
                Key={"PK": self._pk(event_id), "SK": self._current_sk}
            )
        except ClientError as exc:
            raise RuntimeError("Storage read failed.") from exc

        item = resp.get("Item")
        if not item or "payload" not in item:
            state = create_initial_event_state(event_id=event_id, owner_id=owner_id)
            self.save_state(state, caller_owner_id=owner_id)
            return state

        state = EventState.model_validate_json(item["payload"])
        if state.owner_id != owner_id:
            raise OwnershipError("Access denied: event belongs to another owner.")
        if is_judge_demo and not state.is_synthetic:
            raise OwnershipError("Judge demo accounts may only access synthetic data.")
        return state

    def save_state(
        self,
        state: EventState,
        caller_owner_id: str,
        *,
        expected_version: int | None = None,
    ) -> EventState:
        if state.owner_id != caller_owner_id:
            raise OwnershipError("Access denied: owner_id mismatch.")
        payload = state.model_dump_json()
        now_iso = datetime.now(timezone.utc).isoformat()
        if expected_version is not None:
            cond_expr = (
                "attribute_not_exists(PK) OR (current_version = :expected AND owner_id = :owner)"
                if expected_version == 0
                else "current_version = :expected AND owner_id = :owner"
            )
            expr_vals: dict[str, object] = {
                ":expected": expected_version,
                ":owner": caller_owner_id,
            }
        else:
            cond_expr = "attribute_not_exists(PK) OR owner_id = :owner"
            expr_vals = {":owner": caller_owner_id}
        try:
            self._table.put_item(
                Item={
                    "PK": self._pk(state.event_id),
                    "SK": self._current_sk,
                    "event_id": state.event_id,
                    "owner_id": caller_owner_id,
                    "current_version": state.plan_version,
                    "previous_version": state.previous_version if state.previous_version is not None else 0,
                    "has_valid_plan": state.has_valid_plan,
                    "updated_at": now_iso,
                    "payload": payload,
                },
                ConditionExpression=cond_expr,
                ExpressionAttributeValues=expr_vals,
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                if expected_version is not None:
                    raise VersionConflictError(
                        "Conditional version or ownership check failed."
                    ) from exc
                raise OwnershipError("Access denied: event belongs to another owner.") from exc
            raise RuntimeError("Storage write failed.") from exc
        return state

    def commit_version(
        self,
        state: EventState,
        expected_version: int,
        action: str,
        caller_owner_id: str,
    ) -> EventState:
        if state.owner_id != caller_owner_id:
            raise OwnershipError("Access denied: owner_id mismatch.")

        new_version = expected_version + 1
        state.plan_version = new_version
        state.previous_version = expected_version if expected_version > 0 else None
        payload = state.model_dump_json()
        now_iso = datetime.now(timezone.utc).isoformat()

        # 1. Write immutable version item with attribute_not_exists(PK)
        try:
            self._table.put_item(
                Item={
                    "PK": self._pk(state.event_id),
                    "SK": self._version_sk(new_version),
                    "version": new_version,
                    "parent_version": state.previous_version if state.previous_version is not None else 0,
                    "owner_id": caller_owner_id,
                    "action": action,
                    "created_at": now_iso,
                    "has_valid_plan": state.has_valid_plan,
                    "payload": payload,
                },
                ConditionExpression="attribute_not_exists(PK)",
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise VersionConflictError("Version conflict: target version already exists.") from exc
            raise RuntimeError("Storage write failed.") from exc

        # 2. Conditionally advance CURRENT pointer verifying BOTH current_version and owner_id
        cond_expr = (
            "attribute_not_exists(PK) OR (current_version = :expected AND owner_id = :owner)"
            if expected_version == 0
            else "current_version = :expected AND owner_id = :owner"
        )
        try:
            self._table.put_item(
                Item={
                    "PK": self._pk(state.event_id),
                    "SK": self._current_sk,
                    "event_id": state.event_id,
                    "owner_id": caller_owner_id,
                    "current_version": new_version,
                    "previous_version": state.previous_version if state.previous_version is not None else 0,
                    "has_valid_plan": state.has_valid_plan,
                    "updated_at": now_iso,
                    "payload": payload,
                },
                ConditionExpression=cond_expr,
                ExpressionAttributeValues={
                    ":expected": expected_version,
                    ":owner": caller_owner_id,
                },
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise VersionConflictError(
                    "Version or ownership conflict during conditional commit."
                ) from exc
            raise RuntimeError("Storage write failed.") from exc

        return state

    def load_version(
        self,
        event_id: str,
        version: int,
        caller_owner_id: str,
    ) -> EventState | None:
        try:
            resp = self._table.get_item(
                Key={"PK": self._pk(event_id), "SK": self._version_sk(version)}
            )
        except ClientError as exc:
            raise RuntimeError("Storage read failed.") from exc
        item = resp.get("Item")
        if not item or "payload" not in item:
            return None
        if item.get("owner_id") != caller_owner_id:
            raise OwnershipError("Access denied: event version belongs to another owner.")
        return EventState.model_validate_json(item["payload"])

    def list_versions(
        self,
        event_id: str,
        caller_owner_id: str,
    ) -> list[PlanVersionSummary]:
        try:
            resp = self._table.query(
                KeyConditionExpression=Key("PK").eq(self._pk(event_id))
                & Key("SK").begins_with("VERSION#")
            )
        except ClientError as exc:
            raise RuntimeError("Storage read failed.") from exc
        items = []
        for item in resp.get("Items", []):
            if item.get("owner_id") != caller_owner_id:
                raise OwnershipError("Access denied: event versions belong to another owner.")
            parent_raw = item.get("parent_version")
            parent_val = int(parent_raw) if parent_raw and int(parent_raw) > 0 else None
            items.append(
                PlanVersionSummary(
                    version=int(item["version"]),
                    parent_version=parent_val,
                    action=str(item["action"]),
                    created_at=str(item["created_at"]),
                    has_valid_plan=bool(item.get("has_valid_plan", False)),
                )
            )
        return sorted(items, key=lambda v: v.version)

    def register_idempotency_key(
        self,
        event_id: str,
        owner_id: str,
        idempotency_key: str,
    ) -> None:
        try:
            self._table.put_item(
                Item={
                    "PK": self._pk(event_id),
                    "SK": self._idemp_sk(owner_id, idempotency_key),
                    "owner_id": owner_id,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                },
                ConditionExpression="attribute_not_exists(PK)",
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise DuplicateSubmissionError("Duplicate submission rejected.") from exc
            raise RuntimeError("Storage write failed.") from exc

    def reset_state(
        self,
        event_id: str,
        owner_id: str,
        seed: int = 2026,
    ) -> EventState:
        state = create_initial_event_state(
            seed=seed, event_id=event_id, owner_id=owner_id
        )
        return self.save_state(state, caller_owner_id=owner_id)


def build_state_store() -> StateStore:
    """Create configured state store backend."""
    if settings.storage_backend == "dynamodb":
        return DynamoDBStateStore(
            table_name=settings.dynamodb_table_name,
            region=settings.aws_region,
            endpoint_url=settings.dynamodb_endpoint_url,
        )
    return LocalJsonStateStore(path=settings.local_state_path)
