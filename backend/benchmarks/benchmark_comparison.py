from __future__ import annotations

import copy
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from atithi_solver import EventInput, compare_strategies, generate_seeded_dataset, solve_seating  # noqa: E402


def print_comparison(label: str, event: EventInput) -> None:
    res = compare_strategies(event, budget_seconds=20.0)
    print(f"\n=== {label} (active={res.total_active_guests}, locked={res.locked_guests}) ===")
    print(f"{'strategy':<14} {'status':<10} {'accepted':<9} {'moved':<7} {'cold':<6} {'pref_pen':<9} {'time_ms':<9}")
    for e in res.entries:
        print(
            f"{e.strategy:<14} {e.status:<10} {str(e.accepted):<9} "
            f"{e.guests_moved:<7} {e.guests_left_cold:<6} {e.preference_penalties:<9} {e.duration_ms:<9.2f}"
        )


def main() -> None:
    # Scenario 1: 400 guests, 42 tables (Zone A=7, Zone B=7), initial solve, lock T08+T15, fail Zone A
    base = generate_seeded_dataset(num_guests=400, warmth_count=40, seed=2026)
    init = solve_seating(base, mode="initial", budget_seconds=20.0)
    guests_s1 = copy.deepcopy(init.guests)
    for g in guests_s1:
        if g.table_id in ("T08", "T15"):
            g.state = "SEATED" if g.table_id == "T08" else "CHECKED_IN"
    s1 = EventInput(tables=base.tables, guests=guests_s1, heater_zones_working={"A": False, "B": True})
    print_comparison("Scenario 1: 400-guest Heater Zone A failure (T08 & T15 locked)", s1)

    # Scenario 2: 400-guest Heater Zone A failure with warmth-needing guests locked on T01
    guests_s2 = copy.deepcopy(init.guests)
    for g in guests_s2:
        if g.table_id in ("T01", "T08"):
            g.state = "SEATED"
    s2 = EventInput(tables=base.tables, guests=guests_s2, heater_zones_working={"A": False, "B": True})
    print_comparison("Scenario 2: 400-guest Heater Zone A failure (T01 locked with warmth elders + T08 locked)", s2)

    # Scenario 3: All 400 guests locked
    guests_s3 = copy.deepcopy(init.guests)
    for g in guests_s3:
        g.state = "SEATED"
    s3 = EventInput(tables=base.tables, guests=guests_s3, heater_zones_working={"A": False, "B": True})
    print_comparison("Scenario 3: 400-guest Heater Zone A failure (ALL 400 guests locked)", s3)


if __name__ == "__main__":
    main()
