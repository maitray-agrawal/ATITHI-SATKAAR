from __future__ import annotations

import atithi_solver

from .models import EventState, Guest, Table


def build_synthetic_tables() -> list[Table]:
    """Create the canonical 42 tables (7 Zone A, 7 Zone B, 28 Courtyard) from atithi_solver."""
    return [
        Table(
            id=t.id,
            name=t.name,
            heater_zone=t.heater_zone,
            accessible_seat_count=t.accessible_seat_count,
            capacity=t.capacity,
        )
        for t in atithi_solver.dataset.build_venue_tables()
    ]


def build_synthetic_guests(seed: int = 2026) -> list[Guest]:
    """Generate 400 synthetic Shaadi guests from atithi_solver's single generator."""
    pure_event = atithi_solver.generate_seeded_dataset(
        num_guests=400, warmth_count=40, seed=seed
    )
    return [
        Guest(
            id=pg.id,
            name=pg.name,
            family_id=pg.family_id,
            needs_warmth=pg.needs_warmth,
            needs_accessible_seat=pg.needs_accessible_seat,
            incompatible_with=list(pg.incompatible_with),
            preferred_with=list(pg.preferred_with),
            preferred_zone=pg.preferred_zone,
            state=pg.state,
            table_id=pg.table_id,
            seat_number=pg.seat_number,
            block_id=pg.block_id,
        )
        for pg in pure_event.guests
    ]


def create_initial_event_state(
    seed: int = 2026,
    event_id: str = "atithi-satkaar-shaadi",
    owner_id: str = "judge-demo-synthetic",
) -> EventState:
    """Create a fresh synthetic 400-guest, 42-table ATITHI-SATKAAR event state."""
    return EventState(
        event_id=event_id,
        owner_id=owner_id,
        is_synthetic=True,
        product_name="ATITHI-SATKAAR (अतिथि-सत्कार)",
        tagline="When the plan breaks, fix the problem, not the entire plan.",
        track="Shaadi Seating Solver",
        heater_zones_working={"A": True, "B": True},
        tables=build_synthetic_tables(),
        guests=build_synthetic_guests(seed=seed),
        plan_version=0,
        previous_version=None,
        has_valid_plan=False,
        last_solve=None,
        placement_reasons={},
    )
