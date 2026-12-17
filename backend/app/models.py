from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field

GuestState = Literal["ASSIGNED", "CHECKED_IN", "SEATED", "CANCELLED"]
HeaterZone = Literal["A", "B", "none"]
PreferredZone = Literal["A", "B", "any"]
StageStatus = Literal["OPTIMAL", "FEASIBLE", "INFEASIBLE", "UNKNOWN"]
SolveMode = Literal["initial", "repair"]

IdString = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]
ShortNameString = Annotated[str, Field(min_length=1, max_length=80)]


class Guest(BaseModel):
    """Domain model for an event guest with strict input size bounds."""

    id: Annotated[str, Field(min_length=1, max_length=32)]
    name: Annotated[str, Field(min_length=1, max_length=100)]
    family_id: Annotated[str, Field(min_length=1, max_length=64)]
    needs_warmth: bool = False
    needs_accessible_seat: bool = False
    incompatible_with: list[Annotated[str, Field(min_length=1, max_length=32)]] = Field(
        default_factory=list, max_length=20
    )
    preferred_with: list[Annotated[str, Field(min_length=1, max_length=32)]] = Field(
        default_factory=list, max_length=20
    )
    preferred_zone: PreferredZone = "any"
    state: GuestState = "ASSIGNED"
    table_id: Annotated[str, Field(min_length=1, max_length=32)] | None = None
    seat_number: int | None = Field(default=None, ge=1, le=20)
    block_id: Annotated[str, Field(min_length=1, max_length=64)] | None = None

    @property
    def is_locked(self) -> bool:
        return self.state in ("CHECKED_IN", "SEATED")

    @property
    def is_active(self) -> bool:
        return self.state != "CANCELLED"


class Table(BaseModel):
    """Domain model for a reception table."""

    id: Annotated[str, Field(min_length=1, max_length=32)]
    name: Annotated[str, Field(min_length=1, max_length=80)]
    heater_zone: HeaterZone = "none"
    accessible_seat_count: int = Field(default=2, ge=0, le=20)
    capacity: int = Field(default=10, ge=1, le=20)

    def is_warm(self, heater_zones_working: dict[str, bool]) -> bool:
        if self.heater_zone == "none":
            return False
        return bool(heater_zones_working.get(self.heater_zone, False))


class StageReport(BaseModel):
    """Execution telemetry and solver status for a single optimization stage."""

    stage: str
    status: StageStatus
    objective_value: int | None = None
    duration_ms: float
    budget_allocated_ms: float


class SolveMetrics(BaseModel):
    """Aggregated plan quality and movement metrics."""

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


class FlaggedWarmthGuest(BaseModel):
    """Locked warmth-needing guest left on a cold table requiring human action."""

    guest_id: str
    guest_name: str
    family_id: str
    block_id: str
    state: GuestState
    table_id: str
    seat_number: int | None = None
    locked_by_guest_ids: list[str] = Field(default_factory=list, max_length=20)
    message: str


class MovedGuestDelta(BaseModel):
    """Exact table/seat change for an existing guest."""

    guest_id: str
    guest_name: str
    family_id: str
    from_table: str | None = None
    from_seat: int | None = None
    to_table: str | None = None
    to_seat: int | None = None


class SolveResult(BaseModel):
    """Result returned by a solver invocation."""

    mode: SolveMode
    accepted: bool
    plan_updated: bool
    overall_status: StageStatus
    total_duration_ms: float
    budget_seconds: float
    stages: list[StageReport]
    metrics: SolveMetrics | None = None
    flagged_locked_warmth_guests: list[FlaggedWarmthGuest] = Field(default_factory=list)
    moved_details: list[MovedGuestDelta] = Field(default_factory=list)
    diagnostics: list[str] = Field(default_factory=list)


class EventState(BaseModel):
    """Persisted state of an owner-scoped ATITHI-SATKAAR seating event."""

    event_id: IdString = "atithi-satkaar-shaadi"
    owner_id: Annotated[str, Field(min_length=1, max_length=128)]
    is_synthetic: bool = True
    product_name: str = "ATITHI-SATKAAR (अतिथि-सत्कार)"
    tagline: str = "When the plan breaks, fix the problem, not the entire plan."
    track: str = "Shaadi Seating Solver"
    heater_zones_working: dict[Literal["A", "B"], bool] = Field(
        default_factory=lambda: {"A": True, "B": True}
    )
    tables: list[Table] = Field(default_factory=list, max_length=100)
    guests: list[Guest] = Field(default_factory=list, max_length=500)
    plan_version: int = Field(default=0, ge=0)
    previous_version: int | None = Field(default=None, ge=1)
    has_valid_plan: bool = False
    last_solve: SolveResult | None = None
    placement_reasons: dict[str, list[str]] = Field(default_factory=dict)


class GuestStateUpdateRequest(BaseModel):
    """Request to update a guest's attendance/check-in state."""

    state: GuestState
    table_id: Annotated[str, Field(min_length=1, max_length=32)] | None = None
    seat_number: int | None = Field(default=None, ge=1, le=20)
    expected_version: int | None = Field(default=None, ge=0)


class UnlockGuestRequest(BaseModel):
    """Explicit single-guest unlock request."""

    reason: Annotated[str, Field(min_length=2, max_length=200)] = "Relocation override"
    expected_version: int | None = Field(default=None, ge=0)


class HeaterZoneUpdateRequest(BaseModel):
    """Update working status of heater zones A and B."""

    heater_zones_working: dict[Literal["A", "B"], bool]


class TableAccessibilityUpdateRequest(BaseModel):
    """Update accessible seat count for a specific table."""

    accessible_seat_count: int = Field(ge=0, le=20)


class AddLateFamilyRequest(BaseModel):
    """Add a synthetic late-arriving family or guests."""

    family_id: IdString
    guest_names: list[ShortNameString] = Field(min_length=1, max_length=10)
    needs_warmth: bool = True
    needs_accessible_seat: bool = False
    incompatible_with: list[Annotated[str, Field(min_length=1, max_length=32)]] = Field(
        default_factory=list, max_length=20
    )
    preferred_with: list[Annotated[str, Field(min_length=1, max_length=32)]] = Field(
        default_factory=list, max_length=20
    )
    preferred_zone: PreferredZone = "any"


class SolveActionRequest(BaseModel):
    """Optional version guard for solve triggers."""

    expected_version: int | None = Field(default=None, ge=0)


class HeaterFailureRequest(BaseModel):
    """Mark heater zone A or B failed and run repair."""

    zone: Literal["A", "B"]
    expected_version: int | None = Field(default=None, ge=0)


class CostOfYesResponse(BaseModel):
    """Dry-run impact analysis for adding a proposed family (writes nothing)."""

    dry_run: bool = True
    persisted: bool = False
    fits: bool
    overall_status: StageStatus
    proposed_family_id: str
    proposed_guest_count: int
    existing_guests_moved: int
    existing_guests_stayed: int = 0
    cold_warmth_before: int
    cold_warmth_after: int
    warmth_impact_delta: int
    blocking_constraints: list[str] = Field(default_factory=list)
    flagged_locked_warmth_guests: list[FlaggedWarmthGuest] = Field(default_factory=list)
    moved_details: list[MovedGuestDelta] = Field(default_factory=list)
    proposed_guests_preview: list[Guest] = Field(default_factory=list)
    stages: list[StageReport] = Field(default_factory=list)


class ApproveProposalRequest(BaseModel):
    """Approval to commit a proposed family as a new plan version."""

    proposal: AddLateFamilyRequest
    expected_version: int | None = Field(default=None, ge=0)


class RejectProposalRequest(BaseModel):
    """Rejection of a dry-run proposal (discards without changing plan)."""

    family_id: IdString
    reason: Annotated[str, Field(min_length=1, max_length=200)] = "Rejected proposal"


class RejectProposalResponse(BaseModel):
    rejected: bool = True
    plan_updated: bool = False
    family_id: str
    reason: str


class CancelGuestRequest(BaseModel):
    """Cancel a guest, freeing their seat and moving nobody unless asked."""

    run_repair: bool = False
    expected_version: int | None = Field(default=None, ge=0)


class UndoPlanRequest(BaseModel):
    """Undo to a previous plan version while respecting new locks."""

    target_version: int | None = Field(default=None, ge=1)
    expected_version: int | None = Field(default=None, ge=0)


class StrategyComparisonEntryModel(BaseModel):
    strategy: Literal["repair", "full_resolve", "greedy_swap"]
    label: str = ""
    status: StageStatus
    accepted: bool
    guests_moved: int
    guests_left_cold: int
    preference_penalties: int
    duration_ms: float
    diagnostics: list[str] = Field(default_factory=list)


class ComparisonResponse(BaseModel):
    total_active_guests: int
    locked_guests: int
    budget_seconds: float = 20.0
    total_duration_ms: float = 0.0
    entries: list[StrategyComparisonEntryModel]


class PlanVersionSummary(BaseModel):
    version: int
    parent_version: int | None = None
    action: str
    created_at: str
    has_valid_plan: bool


class DisruptionRequest(BaseModel):
    """Pre-defined disruption simulation payload."""

    scenario: Literal[
        "heater_zone_a_failure",
        "heater_zone_b_failure",
        "both_heaters_restore",
        "late_vip_arrivals",
        "table_accessibility_drop",
        "family_cancellations",
    ]
    auto_repair: bool = False
    expected_version: int | None = Field(default=None, ge=0)
