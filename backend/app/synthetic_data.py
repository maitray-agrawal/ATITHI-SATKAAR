from __future__ import annotations

import random

from .models import EventState, Guest, Table

FIRST_NAMES = [
    "Aarav", "Vivaan", "Aditya", "Vihaan", "Arjun", "Sai", "Reyansh", "Ayaan",
    "Krishna", "Ishaan", "Shaurya", "Atharv", "Advik", "Pranav", "Kabir", "Rohan",
    "Ananya", "Diya", "Saanvi", "Aadhya", "Kiara", "Myra", "Pari", "Anika",
    "Navya", "Riya", "Ira", "Meera", "Kavya", "Tara", "Naina", "Shreya",
    "Ramesh", "Suresh", "Mahesh", "Rajesh", "Dinesh", "Harish", "Kamlesh", "Naresh",
    "Sunita", "Anita", "Kavita", "Savita", "Meena", "Rekha", "Geeta", "Seema",
    "Devendra", "Mahendra", "Surendra", "Virendra", "Usha", "asha", "Lata", "Sudha",
    "Nikhil", "Siddharth", "Varun", "Karan", "Manish", "Gaurav", "ankit", "Rahul",
    "Pooja", "Neha", "Swati", "Priya", "Sneha", "Divya", "Komal", "Payal",
]

FAMILY_SURNAMES = [
    "Sharma", "Verma", "Agarwal", "Gupta", "Mehta", "Kapoor", "Malhotra", "Joshi",
    "Bansal", "Mittal", "Singhal", "Chopra", "Khanna", "Bhatia", "Sethi", "Arora",
    "Tiwari", "Pandey", "Mishra", "Dubey", "Shukla", "Tripathi", "Chaturvedi", "Saxena",
    "Rastogi", "Srivastava", "Mathur", "Bhardwaj", "Kulkarni", "Deshmukh", "Patel", "Shah",
    "Desai", "Parekh", "Modi", "Chauhan", "Rathore", "Sisodia", "Shekhawat", "Solanki",
    "Nair", "Menon", "Iyer", "Iyengar", "Subramanian", "Krishnan", "Reddy", "Rao",
    "Patil", "Jadhav", "Pawar", "Shinde", "Gokhale", "Apte", "Bhatt", "Trivedi",
    "Chatterjee", "Banerjee", "Mukherjee", "Sen", "Bose", "Ghosh", "Dasgupta", "Roy",
    "Ahluwalia", "Gill", "Sandhu", "Dhillon", "Grewal", "Bedi", "Kohli", "Tandon",
    "Wadhwa", "Chawla", "Narang", "Dhawan", "Lamba", "Suri", "Bakshi", "Trehan",
    "Kaul", "Raina", "Dhar", "Zutshi", "Bhat", "Koul",
]


def build_synthetic_tables() -> list[Table]:
    """Create 42 tables of 10 seats each (420 seats total).

    - T01..T16: Heater Zone A (16 tables = 160 warm seats)
    - T17..T30: Heater Zone B (14 tables = 140 warm seats)
    - T31..T42: No heater zone / courtyard edge (12 tables = 120 cold seats)
    """
    tables: list[Table] = []
    for i in range(1, 43):
        if i <= 16:
            zone = "A"
            zone_label = "Mandap Heater A"
        elif i <= 30:
            zone = "B"
            zone_label = "Pandal Heater B"
        else:
            zone = "none"
            zone_label = "Courtyard"
        tables.append(
            Table(
                id=f"T{i:02d}",
                name=f"Table {i:02d} ({zone_label})",
                heater_zone=zone,
                accessible_seat_count=2,
                capacity=10,
            )
        )
    return tables


def build_synthetic_guests(seed: int = 2026) -> list[Guest]:
    """Generate exactly 400 deterministic synthetic Shaadi guests across families.

    Includes:
    - Multiple large families (>10 members) to exercise block splitting <= 10.
    - ~115 guests needing warmth (elders/infants), fit in Zone B alone (140 seats)
      when Zone A fails, provided unlocked blocks swap cleanly.
    - ~38 guests needing accessible seats (2 per table = 84 total accessible seats).
    - Cross-family incompatibilities and soft seating preferences.
    """
    rng = random.Random(seed)
    tables = build_synthetic_tables()
    assert len(tables) == 42
    assert sum(t.capacity for t in tables) == 420

    # Family sizes summing to exactly 400, including 3 families > 10 (13, 12, 11 = 36)
    # Mix of sizes 2..5 with a few 6..7 so 400 guests pack cleanly into 42 x 10 tables.
    family_sizes: list[int] = [13, 12, 11]
    remaining = 400 - sum(family_sizes)
    while remaining > 0:
        if remaining <= 6:
            family_sizes.append(remaining)
            remaining = 0
        else:
            size = rng.choice([2, 2, 3, 3, 4, 4, 4, 5, 5, 6])
            if remaining - size < 2 and remaining - size != 0:
                size = remaining
            family_sizes.append(size)
            remaining -= size

    assert sum(family_sizes) == 400

    guests: list[Guest] = []
    family_guest_ids: list[list[str]] = []
    g_counter = 1

    # Select ~28% of families to have warmth-needing elders/infants (~115 seats total)
    # so Zone B alone (140 seats) can shelter them during a Zone A heater failure.
    warm_family_indices = set(
        idx for idx in range(1, len(family_sizes) + 1) if idx % 4 == 1 or idx % 9 == 0
    )

    for f_idx, f_size in enumerate(family_sizes, start=1):
        surname = FAMILY_SURNAMES[(f_idx - 1) % len(FAMILY_SURNAMES)]
        family_id = f"FAM{f_idx:03d}-{surname}"
        ids_in_family: list[str] = []

        is_warm_family = f_idx in warm_family_indices
        acc_count_in_fam = 0
        for member_idx in range(f_size):
            gid = f"G{g_counter:03d}"
            g_counter += 1
            first = FIRST_NAMES[(g_counter * 7 + member_idx * 3) % len(FIRST_NAMES)].capitalize()

            # Concentrate warmth needs in warm families (~25-30% of total guests)
            needs_warmth = is_warm_family and (member_idx < max(1, (f_size + 1) // 2))
            # Cap accessible guests at <= 2 per family so every block fits table limits
            needs_accessible = (
                acc_count_in_fam < 2
                and ((member_idx == 0 and f_idx % 3 == 1) or (rng.random() < 0.04))
            )
            if needs_accessible:
                acc_count_in_fam += 1
            # Soft zone preference for some guests
            pref_roll = rng.random()
            if pref_roll < 0.14:
                pref_zone = "A"
            elif pref_roll < 0.26:
                pref_zone = "B"
            else:
                pref_zone = "any"

            guests.append(
                Guest(
                    id=gid,
                    name=f"{first} {surname}",
                    family_id=family_id,
                    needs_warmth=needs_warmth,
                    needs_accessible_seat=needs_accessible,
                    incompatible_with=[],
                    preferred_with=[],
                    preferred_zone=pref_zone,
                    state="ASSIGNED",
                )
            )
            ids_in_family.append(gid)

        family_guest_ids.append(ids_in_family)

    assert len(guests) == 400
    guest_by_id = {g.id: g for g in guests}

    # Add 10 deterministic cross-family incompatibility pairs
    num_families = len(family_guest_ids)
    incompat_pairs: set[tuple[int, int]] = set()
    attempts = 0
    while len(incompat_pairs) < 10 and attempts < 200:
        attempts += 1
        f1 = rng.randrange(num_families)
        f2 = rng.randrange(num_families)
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

    # Add 18 deterministic cross-family preferred_with pairs (avoiding incompatible families)
    pref_pairs: set[tuple[int, int]] = set()
    attempts = 0
    while len(pref_pairs) < 18 and attempts < 300:
        attempts += 1
        f1 = rng.randrange(num_families)
        f2 = rng.randrange(num_families)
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

    return guests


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
