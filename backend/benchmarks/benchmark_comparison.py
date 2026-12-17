from __future__ import annotations

import copy
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from atithi_solver import EventInput, compare_strategies, load_solved_demo_fixture  # noqa: E402


def print_comparison(label: str, event: EventInput) -> None:
    res = compare_strategies(event, budget_seconds=20.0)
    print(
        f"\n=== {label} (active={res.total_active_guests}, locked={res.locked_guests}, "
        f"total={res.total_duration_ms:.2f}/{res.budget_seconds * 1000:.0f} ms) ==="
    )
    print(f"{'strategy':<22} {'status':<10} {'accepted':<9} {'moved':<7} {'cold':<6} {'pref_pen':<9} {'time_ms':<9}")
    for e in res.entries:
        name = e.label or e.strategy
        print(
            f"{name:<22} {e.status:<10} {str(e.accepted):<9} "
            f"{e.guests_moved:<7} {e.guests_left_cold:<6} {e.preference_penalties:<9} {e.duration_ms:<9.2f}"
        )


def main() -> None:
    # Load the canonical saved 400-guest solved demo plan fixture
    base, init = load_solved_demo_fixture()
    zone_a_tables = [t.id for t in base.tables if t.heater_zone == "A"]
    zone_b_tables = [t.id for t in base.tables if t.heater_zone == "B"]
    courtyard_tables = [t.id for t in base.tables if t.heater_zone == "none"]

    # Scenario 1: Zone B & Courtyard table locked, fail Heater Zone A
    guests_s1 = copy.deepcopy(init.guests)
    lock_s1 = {zone_b_tables[0], courtyard_tables[0]}
    for g in guests_s1:
        if g.table_id in lock_s1:
            g.state = "SEATED" if g.table_id == zone_b_tables[0] else "CHECKED_IN"
    s1 = EventInput(tables=base.tables, guests=guests_s1, heater_zones_working={"A": False, "B": True})
    print_comparison(f"Scenario 1: 400-guest Heater Zone A failure ({sorted(lock_s1)} locked)", s1)

    # Scenario 2: Zone A table (with warmth elders) & Zone B table locked, fail Zone A
    guests_s2 = copy.deepcopy(init.guests)
    lock_s2 = {zone_a_tables[0], zone_b_tables[0]}
    for g in guests_s2:
        if g.table_id in lock_s2:
            g.state = "SEATED"
    s2 = EventInput(tables=base.tables, guests=guests_s2, heater_zones_working={"A": False, "B": True})
    print_comparison(f"Scenario 2: 400-guest Heater Zone A failure ({sorted(lock_s2)} locked w/ elders)", s2)

    # Scenario 3: All 400 guests locked
    guests_s3 = copy.deepcopy(init.guests)
    for g in guests_s3:
        g.state = "SEATED"
    s3 = EventInput(tables=base.tables, guests=guests_s3, heater_zones_working={"A": False, "B": True})
    print_comparison("Scenario 3: 400-guest Heater Zone A failure (ALL 400 guests locked)", s3)


if __name__ == "__main__":
    main()
