from __future__ import annotations

import copy
import statistics
import sys
import time
import tracemalloc
from pathlib import Path

# Allow running directly as `python benchmarks/benchmark_solver.py` from backend/
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from atithi_solver import (  # noqa: E402
    EventInput,
    generate_seeded_dataset,
    load_solved_demo_fixture,
    solve_seating,
)


def run_benchmark(num_guests: int, runs: int = 5) -> None:
    init_times_ms: list[float] = []
    init_peaks_mib: list[float] = []
    init_statuses: list[str] = []

    repair_times_ms: list[float] = []
    repair_peaks_mib: list[float] = []
    repair_statuses: list[str] = []
    repair_moved: list[int] = []

    for run_idx in range(1, runs + 1):
        event = generate_seeded_dataset(num_guests=num_guests, seed=2026 + run_idx)

        # Initial solve memory & wall time
        tracemalloc.start()
        t0 = time.perf_counter()
        init_res = solve_seating(event, mode="initial", budget_seconds=20.0)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        init_times_ms.append(elapsed_ms)
        init_peaks_mib.append(peak_bytes / (1024.0 * 1024.0))
        init_statuses.append(init_res.overall_status)

        # Repair solve after locking 2 tables and failing Heater Zone A
        repair_guests = copy.deepcopy(init_res.guests)
        for g in repair_guests:
            if g.table_id in ("T01", "T08"):
                g.state = "SEATED" if g.table_id == "T08" else "CHECKED_IN"
        repair_event = EventInput(
            tables=event.tables,
            guests=repair_guests,
            heater_zones_working={"A": False, "B": True},
        )

        tracemalloc.start()
        t1 = time.perf_counter()
        rep_res = solve_seating(repair_event, mode="repair", budget_seconds=20.0)
        rep_elapsed_ms = (time.perf_counter() - t1) * 1000.0
        _, rep_peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        repair_times_ms.append(rep_elapsed_ms)
        repair_peaks_mib.append(rep_peak_bytes / (1024.0 * 1024.0))
        repair_statuses.append(rep_res.overall_status)
        repair_moved.append(rep_res.metrics.moved_guests if rep_res.metrics else -1)

        print(
            f"  [N={num_guests} run {run_idx}] "
            f"INITIAL status={init_res.overall_status} time={elapsed_ms:.1f}ms peak_mem={init_peaks_mib[-1]:.2f}MiB | "
            f"REPAIR status={rep_res.overall_status} time={rep_elapsed_ms:.1f}ms peak_mem={repair_peaks_mib[-1]:.2f}MiB moved={repair_moved[-1]}"
        )

    print(
        f"SUMMARY N={num_guests} (5 runs): "
        f"INITIAL mean={statistics.mean(init_times_ms):.1f}ms max={max(init_times_ms):.1f}ms "
        f"peak_mem_max={max(init_peaks_mib):.2f}MiB statuses={init_statuses} | "
        f"REPAIR mean={statistics.mean(repair_times_ms):.1f}ms max={max(repair_times_ms):.1f}ms "
        f"peak_mem_max={max(repair_peaks_mib):.2f}MiB statuses={repair_statuses}"
    )
    print()


def main() -> None:
    print("ATITHI-SATKAAR Pure Python OR-Tools Solver Benchmark (42 tables x 10 seats = 420 seats)")
    print("=" * 92)
    fixture_event, fixture_res = load_solved_demo_fixture()
    print(
        f"Saved Demo Fixture (N=400): status={fixture_res.overall_status} "
        f"initial_time={fixture_res.total_duration_ms:.1f}ms cold_warmth={fixture_res.metrics.cold_warmth_guests if fixture_res.metrics else 0}"
    )
    for n in (100, 200, 400):
        run_benchmark(num_guests=n, runs=5)


if __name__ == "__main__":
    main()
