from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

GuestState = Literal["ASSIGNED", "CHECKED_IN", "SEATED", "CANCELLED"]
HeaterZone = Literal["A", "B", "none"]
PreferredZone = Literal["A", "B", "any"]
StageStatus = Literal["OPTIMAL", "FEASIBLE", "INFEASIBLE", "UNKNOWN"]
SolveMode = Literal["initial", "repair"]

VALID_GUEST_STATES: frozenset[str] = frozenset(
    {"ASSIGNED", "CHECKED_IN", "SEATED", "CANCELLED"}
)
VALID_HEATER_ZONES: frozenset[str] = frozenset({"A", "B", "none"})
VALID_PREFERRED_ZONES: frozenset[str] = frozenset({"A", "B", "any"})


class InputValidationError(ValueError):
    """Raised when domain inputs violate structural or schema invariants."""


@dataclass
class Guest:
    id: str
    name: str
    family_id: str
    needs_warmth: bool = False
    needs_accessible_seat: bool = False
    incompatible_with: list[str] = field(default_factory=list)
    preferred_with: list[str] = field(default_factory=list)
    preferred_zone: PreferredZone = "any"
    state: GuestState = "ASSIGNED"
    table_id: str | None = None
    seat_number: int | None = None
    block_id: str | None = None

    @property
    def is_locked(self) -> bool:
        return self.state in ("CHECKED_IN", "SEATED")

    @property
    def is_active(self) -> bool:
        return self.state != "CANCELLED"


@dataclass
class Table:
    id: str
    name: str
    heater_zone: HeaterZone = "none"
    accessible_seat_count: int = 2
    capacity: int = 10

    def is_warm(self, heater_zones_working: dict[str, bool]) -> bool:
        if self.heater_zone == "none":
            return False
        return bool(heater_zones_working.get(self.heater_zone, False))


@dataclass
class EventInput:
    tables: list[Table]
    guests: list[Guest]
    heater_zones_working: dict[Literal["A", "B"], bool] = field(
        default_factory=lambda: {"A": True, "B": True}
    )


@dataclass
class StageReport:
    stage: str
    status: StageStatus
    objective_value: int | None
    duration_ms: float
    budget_allocated_ms: float


@dataclass
class SolveMetrics:
    total_active_guests: int
    total_cancelled_guests: int
    total_blocks: int
    total_tables: int
    total_seats: int
    cold_warmth_guests: int
    moved_guests: int
    moved_table_guests: int
    moved_seat_only_guests: int
    preference_penalties: int
    locked_guests: int
    locked_blocks: int


@dataclass
class PlacementReason:
    guest_id: str
    table_id: str
    seat_number: int
    block_id: str
    reasons: list[str]


@dataclass
class ValidationReport:
    is_valid: bool
    violations: list[str]
    checked_constraints: list[str]


@dataclass
class FlaggedWarmthGuest:
    guest_id: str
    guest_name: str
    family_id: str
    block_id: str
    state: GuestState
    table_id: str
    seat_number: int | None
    locked_by_guest_ids: list[str]
    message: str


@dataclass
class SolveResult:
    mode: SolveMode
    accepted: bool
    plan_updated: bool
    overall_status: StageStatus
    total_duration_ms: float
    budget_seconds: float
    stages: list[StageReport]
    guests: list[Guest]
    metrics: SolveMetrics | None = None
    placement_reasons: dict[str, PlacementReason] = field(default_factory=dict)
    validation: ValidationReport | None = None
    flagged_locked_warmth_guests: list[FlaggedWarmthGuest] = field(default_factory=list)
    diagnostics: list[str] = field(default_factory=list)


@dataclass
class CostOfYesResult:
    fits: bool
    overall_status: StageStatus
    proposed_family_id: str
    proposed_guest_count: int
    existing_guests_moved: int
    cold_warmth_before: int
    cold_warmth_after: int
    warmth_impact_delta: int
    blocking_constraints: list[str]
    flagged_locked_warmth_guests: list[FlaggedWarmthGuest]
    solve_result: SolveResult


@dataclass
class StrategyComparisonEntry:
    strategy: Literal["repair", "full_resolve", "greedy_swap"]
    status: StageStatus
    accepted: bool
    guests_moved: int
    guests_left_cold: int
    preference_penalties: int
    duration_ms: float
    diagnostics: list[str] = field(default_factory=list)
    label: str = ""


@dataclass
class StrategyComparisonResult:
    total_active_guests: int
    locked_guests: int
    entries: list[StrategyComparisonEntry]
    budget_seconds: float = 20.0
    total_duration_ms: float = 0.0


def validate_event_input(event: EventInput) -> None:
    """Validate domain objects and cross-references before solving."""
    if not event.tables:
        raise InputValidationError("At least one table is required.")

    tables_by_id: dict[str, Table] = {}
    for t in event.tables:
        if not t.id:
            raise InputValidationError("Table id must be non-empty.")
        if t.id in tables_by_id:
            raise InputValidationError(f"Duplicate table id: {t.id}")
        if t.heater_zone not in VALID_HEATER_ZONES:
            raise InputValidationError(
                f"Table {t.id} has invalid heater_zone: {t.heater_zone}"
            )
        if t.capacity <= 0:
            raise InputValidationError(
                f"Table {t.id} must have positive capacity (got {t.capacity})."
            )
        if not (0 <= t.accessible_seat_count <= t.capacity):
            raise InputValidationError(
                f"Table {t.id} accessible_seat_count ({t.accessible_seat_count}) "
                f"must be in [0, {t.capacity}]."
            )
        tables_by_id[t.id] = t

    guests_by_id: dict[str, Guest] = {}
    for g in event.guests:
        if not g.id:
            raise InputValidationError("Guest id must be non-empty.")
        if g.id in guests_by_id:
            raise InputValidationError(f"Duplicate guest id: {g.id}")
        if not g.family_id:
            raise InputValidationError(f"Guest {g.id} must have a non-empty family_id.")
        if g.state not in VALID_GUEST_STATES:
            raise InputValidationError(f"Guest {g.id} has invalid state: {g.state}")
        if g.preferred_zone not in VALID_PREFERRED_ZONES:
            raise InputValidationError(
                f"Guest {g.id} has invalid preferred_zone: {g.preferred_zone}"
            )
        if g.state == "CANCELLED" and (g.table_id is not None or g.seat_number is not None):
            raise InputValidationError(
                f"Cancelled guest {g.id} cannot hold table_id or seat_number."
            )
        if g.table_id is not None:
            if g.table_id not in tables_by_id:
                raise InputValidationError(
                    f"Guest {g.id} references unknown table_id: {g.table_id}"
                )
            cap = tables_by_id[g.table_id].capacity
            if g.seat_number is not None and not (1 <= g.seat_number <= cap):
                raise InputValidationError(
                    f"Guest {g.id} seat_number ({g.seat_number}) out of range 1..{cap} for {g.table_id}."
                )
        elif g.seat_number is not None:
            raise InputValidationError(
                f"Guest {g.id} has seat_number={g.seat_number} without table_id."
            )
        guests_by_id[g.id] = g

    for g in event.guests:
        if g.id in g.incompatible_with:
            raise InputValidationError(f"Guest {g.id} cannot be incompatible with self.")
        if g.id in g.preferred_with:
            raise InputValidationError(f"Guest {g.id} cannot prefer self.")
        for other_id in g.incompatible_with:
            if other_id not in guests_by_id:
                raise InputValidationError(
                    f"Guest {g.id} incompatible_with unknown guest: {other_id}"
                )
        for pref_id in g.preferred_with:
            if pref_id not in guests_by_id:
                raise InputValidationError(
                    f"Guest {g.id} preferred_with unknown guest: {pref_id}"
                )

    for zone_key in ("A", "B"):
        if zone_key not in event.heater_zones_working:
            raise InputValidationError(
                f"heater_zones_working must specify zone '{zone_key}'."
            )
