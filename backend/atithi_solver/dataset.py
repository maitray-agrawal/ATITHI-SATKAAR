from __future__ import annotations

import json
import random
from dataclasses import asdict
from pathlib import Path

from .models import EventInput, Guest, SolveMetrics, SolveResult, StageReport, Table

DEMO_FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "demo_plan_400.json"

FIRST_NAMES = [
    "Aarav", "Vivaan", "Aditya", "Vihaan", "Arjun", "Reyansh", "Ayaan", "Krishna",
    "Ishaan", "Shaurya", "Pranav", "Kabir", "Rohan", "Ananya", "Diya", "Saanvi",
    "Aadhya", "Kiara", "Myra", "Anika", "Navya", "Riya", "Meera", "Kavya",
    "Ramesh", "Suresh", "Mahesh", "Rajesh", "Dinesh", "Harish", "Sunita", "Anita",
    "Kavita", "Savita", "Meena", "Rekha", "Geeta", "Usha", "Lata", "Sudha",
    "Nikhil", "Varun", "Karan", "Manish", "Gaurav", "Rahul", "Pooja", "Neha",
]

SURNAMES = [
    "Sharma", "Verma", "Agarwal", "Gupta", "Mehta", "Kapoor", "Malhotra", "Joshi",
    "Bansal", "Mittal", "Singhal", "Chopra", "Khanna", "Bhatia", "Sethi", "Arora",
    "Tiwari", "Pandey", "Mishra", "Dubey", "Shukla", "Tripathi", "Saxena", "Rastogi",
    "Srivastava", "Mathur", "Bhardwaj", "Kulkarni", "Deshmukh", "Patel", "Shah", "Desai",
    "Chauhan", "Rathore", "Nair", "Menon", "Iyer", "Reddy", "Rao", "Patil",
    "Chatterjee", "Banerjee", "Mukherjee", "Bose", "Gill", "Sandhu", "Kohli", "Tandon",
]


def build_venue_tables() -> list[Table]:
    """Build 42 tables (10 seats each = 420 seats): 7 in Zone A, 7 in Zone B, 28 cold."""
    tables: list[Table] = []
    for idx in range(1, 43):
        if idx <= 7:
            zone = "A"
            label = f"Table {idx:02d} (Heater Zone A)"
        elif idx <= 14:
            zone = "B"
            label = f"Table {idx:02d} (Heater Zone B)"
        else:
            zone = "none"
            label = f"Table {idx:02d} (Courtyard)"
        tables.append(
            Table(
                id=f"T{idx:02d}",
                name=label,
                heater_zone=zone,
                accessible_seat_count=2,
                capacity=10,
            )
        )
    return tables


def generate_seeded_dataset(
    num_guests: int = 400,
    warmth_count: int = 40,
    seed: int = 2026,
) -> EventInput:
    """Generate a deterministic seeded Shaadi dataset.

    Default (400 guests, 42 tables, Zone A = 7 tables, Zone B = 7 tables, 40 warmth guests):
    - Families > 10 are included so block splitting <= 10 is exercised.
    - Exactly `warmth_count` guests need warmth (40 for 400 guests, scaled proportionally otherwise).
    - Includes accessibility needs (<= 2 per family block) and cross-family incompatible & preferred pairs.
    """
    if num_guests <= 0 or num_guests > 420:
        raise ValueError("num_guests must be between 1 and 420 for 42 tables x 10 seats.")

    rng = random.Random(seed)
    tables = build_venue_tables()

    # Family sizes summing to `num_guests`, including large families > 10 when num_guests >= 100
    family_sizes: list[int] = []
    if num_guests >= 200:
        family_sizes.extend([13, 12, 11])
    elif num_guests >= 100:
        family_sizes.append(12)

    remaining = num_guests - sum(family_sizes)
    while remaining > 0:
        if remaining <= 6:
            family_sizes.append(remaining)
            remaining = 0
        else:
            size = rng.choice([2, 2, 3, 3, 4, 4, 4, 5, 5, 6])
            if remaining - size == 1:
                size = remaining
            family_sizes.append(size)
            remaining -= size

    assert sum(family_sizes) == num_guests

    # Pick exact warmth indices (40 out of 400, clustered within families so their
    # blocks fit cleanly within the 140 warm seats of Zones A+B and even 70 seats of Zone B).
    target_warmth = min(
        num_guests,
        warmth_count if num_guests == 400 else max(1, round(num_guests * 0.10)),
    )
    family_offsets: list[tuple[int, int]] = []
    offset = 0
    for f_size in family_sizes:
        family_offsets.append((offset, f_size))
        offset += f_size

    shuffled_fams = list(family_offsets)
    rng.shuffle(shuffled_fams)
    warmth_indices: set[int] = set()
    for fam_start, f_size in shuffled_fams:
        if len(warmth_indices) >= target_warmth:
            break
        take = min(f_size, target_warmth - len(warmth_indices))
        # Prefer taking all or most members of selected elder-heavy families
        for m in range(take):
            warmth_indices.add(fam_start + m)

    guests: list[Guest] = []
    family_guest_ids: list[list[str]] = []
    g_num = 0

    for f_idx, f_size in enumerate(family_sizes, start=1):
        surname = SURNAMES[(f_idx - 1) % len(SURNAMES)]
        family_id = f"FAM{f_idx:03d}-{surname}"
        fam_ids: list[str] = []
        acc_in_fam = 0

        for m_idx in range(f_size):
            gid = f"G{g_num + 1:03d}"
            first = FIRST_NAMES[(g_num * 7 + m_idx * 3) % len(FIRST_NAMES)]
            needs_warmth = g_num in warmth_indices
            needs_accessible = acc_in_fam < 2 and (
                (m_idx == 0 and f_idx % 5 == 1) or (rng.random() < 0.03)
            )
            if needs_accessible:
                acc_in_fam += 1

            pref_roll = rng.random()
            pref_zone = "A" if pref_roll < 0.10 else ("B" if pref_roll < 0.20 else "any")

            guests.append(
                Guest(
                    id=gid,
                    name=f"{first} {surname}",
                    family_id=family_id,
                    needs_warmth=needs_warmth,
                    needs_accessible_seat=needs_accessible,
                    preferred_zone=pref_zone,
                    state="ASSIGNED",
                )
            )
            fam_ids.append(gid)
            g_num += 1

        family_guest_ids.append(fam_ids)

    guest_by_id = {g.id: g for g in guests}
    num_families = len(family_guest_ids)

    # Cross-family incompatible pairs
    target_incompat = min(10, max(2, num_families // 6))
    incompat_pairs: set[tuple[int, int]] = set()
    attempts = 0
    while len(incompat_pairs) < target_incompat and attempts < 300:
        attempts += 1
        f1, f2 = rng.randrange(num_families), rng.randrange(num_families)
        if f1 == f2:
            continue
        pair = (min(f1, f2), max(f1, f2))
        if pair in incompat_pairs:
            continue
        incompat_pairs.add(pair)
        g1 = guest_by_id[family_guest_ids[f1][0]]
        g2 = guest_by_id[family_guest_ids[f2][0]]
        g1.incompatible_with.append(g2.id)
        g2.incompatible_with.append(g1.id)

    # Cross-family preferred_with pairs (disjoint from incompatible pairs)
    target_pref = min(16, max(2, num_families // 4))
    pref_pairs: set[tuple[int, int]] = set()
    attempts = 0
    while len(pref_pairs) < target_pref and attempts < 400:
        attempts += 1
        f1, f2 = rng.randrange(num_families), rng.randrange(num_families)
        if f1 == f2:
            continue
        pair = (min(f1, f2), max(f1, f2))
        if pair in incompat_pairs or pair in pref_pairs:
            continue
        pref_pairs.add(pair)
        g1 = guest_by_id[family_guest_ids[f1][-1]]
        g2 = guest_by_id[family_guest_ids[f2][-1]]
        g1.preferred_with.append(g2.id)
        g2.preferred_with.append(g1.id)

    return EventInput(
        tables=tables,
        guests=guests,
        heater_zones_working={"A": True, "B": True},
    )


def load_solved_demo_fixture(path: Path | None = None) -> tuple[EventInput, SolveResult]:
    """Load the saved 400-guest, 42-table solved demo plan fixture."""
    fixture_path = path or DEMO_FIXTURE_PATH
    raw = json.loads(fixture_path.read_text(encoding="utf-8"))
    event = EventInput(
        tables=[Table(**t) for t in raw["tables"]],
        guests=[Guest(**g) for g in raw["guests"]],
        heater_zones_working=dict(raw["heater_zones_working"]),
    )
    m = raw["metrics"]
    result = SolveResult(
        mode="initial",
        accepted=True,
        plan_updated=True,
        overall_status=raw["overall_status"],
        total_duration_ms=float(raw["total_duration_ms"]),
        budget_seconds=float(raw["budget_seconds"]),
        stages=[StageReport(**st) for st in raw["stages"]],
        guests=event.guests,
        metrics=SolveMetrics(**m),
        diagnostics=[],
    )
    return event, result


def save_solved_demo_fixture(
    event: EventInput,
    result: SolveResult,
    path: Path | None = None,
) -> Path:
    """Persist a solved 400-guest EventInput + SolveResult as a deterministic fixture."""
    fixture_path = path or DEMO_FIXTURE_PATH
    fixture_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "heater_zones_working": dict(event.heater_zones_working),
        "tables": [asdict(t) for t in event.tables],
        "guests": [asdict(g) for g in result.guests],
        "overall_status": result.overall_status,
        "total_duration_ms": result.total_duration_ms,
        "budget_seconds": result.budget_seconds,
        "stages": [asdict(st) for st in result.stages],
        "metrics": asdict(result.metrics) if result.metrics else {},
    }
    fixture_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return fixture_path
