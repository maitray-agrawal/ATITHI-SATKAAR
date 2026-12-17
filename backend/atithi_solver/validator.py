from __future__ import annotations

from collections import defaultdict

from .models import Guest, Table, ValidationReport

CHECKED_CONSTRAINTS = [
    "cancelled_guests_hold_no_seat",
    "all_active_guests_assigned_valid_table_and_seat",
    "unique_seat_occupancy_per_table",
    "table_capacity_not_exceeded",
    "accessible_seats_matched_and_within_limit",
    "incompatible_guests_separated",
    "family_blocks_cohesive_and_size_le_10",
    "locked_guests_remain_on_fixed_table",
]


def validate_seat_plan(
    previous_guests: list[Guest],
    final_guests: list[Guest],
    tables: list[Table],
) -> ValidationReport:
    """Independently verify every hard constraint on the final seat-level plan."""
    violations: list[str] = []
    tables_by_id = {t.id: t for t in tables}

    if len(previous_guests) != len(final_guests):
        violations.append(
            f"Guest count mismatch: previous={len(previous_guests)}, final={len(final_guests)}."
        )

    seat_occupancy: dict[tuple[str, int], str] = {}
    table_counts: dict[str, int] = defaultdict(int)
    table_acc_counts: dict[str, int] = defaultdict(int)
    table_guests: dict[str, list[Guest]] = defaultdict(list)
    family_active_guests: dict[str, list[Guest]] = defaultdict(list)
    block_tables: dict[tuple[str, str], set[str | None]] = defaultdict(set)
    block_sizes: dict[tuple[str, str], int] = defaultdict(int)

    for prev, curr in zip(previous_guests, final_guests):
        if curr.state == "CANCELLED":
            if curr.table_id is not None or curr.seat_number is not None:
                violations.append(
                    f"Cancelled guest {curr.id} still occupies ({curr.table_id}, {curr.seat_number})."
                )
            continue

        if curr.table_id is None or curr.table_id not in tables_by_id:
            violations.append(
                f"Active guest {curr.id} has invalid table_id={curr.table_id}."
            )
            continue

        table = tables_by_id[curr.table_id]
        if curr.seat_number is None or not (1 <= curr.seat_number <= table.capacity):
            violations.append(
                f"Active guest {curr.id} has invalid seat_number={curr.seat_number} on {table.id}."
            )
            continue

        seat_key = (table.id, curr.seat_number)
        if seat_key in seat_occupancy:
            violations.append(
                f"Seat collision on {table.id} seat {curr.seat_number}: "
                f"{seat_occupancy[seat_key]} and {curr.id}."
            )
        seat_occupancy[seat_key] = curr.id

        if curr.needs_accessible_seat:
            table_acc_counts[table.id] += 1
            if curr.seat_number > table.accessible_seat_count:
                violations.append(
                    f"Accessible guest {curr.id} seated in non-accessible seat {curr.seat_number} "
                    f"on {table.id} (accessible_seat_count={table.accessible_seat_count})."
                )

        if prev.is_locked and prev.table_id != curr.table_id:
            violations.append(
                f"Locked guest {curr.id} ({prev.state}) moved from {prev.table_id} to {curr.table_id}."
            )

        table_counts[table.id] += 1
        table_guests[table.id].append(curr)
        family_active_guests[curr.family_id].append(curr)
        bid = curr.block_id or f"{curr.family_id}#1"
        block_tables[(curr.family_id, bid)].add(curr.table_id)
        block_sizes[(curr.family_id, bid)] += 1

    # Capacity & accessible count checks
    for tid, count in table_counts.items():
        table = tables_by_id[tid]
        if count > table.capacity:
            violations.append(
                f"Table {tid} exceeds capacity: {count} > {table.capacity}."
            )
        acc_count = table_acc_counts.get(tid, 0)
        if acc_count > table.accessible_seat_count:
            violations.append(
                f"Table {tid} accessible demand {acc_count} > {table.accessible_seat_count}."
            )

    # Family & block cohesion checks
    for fam_id, members in family_active_guests.items():
        if len(members) <= 10:
            fam_tables = {g.table_id for g in members}
            if len(fam_tables) != 1:
                violations.append(
                    f"Family {fam_id} (size {len(members)} <= 10) split across tables {sorted(str(t) for t in fam_tables)}."
                )

    for (fam_id, bid), t_set in block_tables.items():
        if block_sizes[(fam_id, bid)] > 10:
            violations.append(
                f"Block {bid} of family {fam_id} exceeds max block size 10 ({block_sizes[(fam_id, bid)]})."
            )
        if len(t_set) != 1:
            violations.append(
                f"Block {bid} of family {fam_id} split across tables {sorted(str(t) for t in t_set)}."
            )

    # Incompatibility checks (directed or symmetric)
    for tid, t_guests in table_guests.items():
        ids_on_table = {g.id for g in t_guests}
        for g in t_guests:
            for other_id in g.incompatible_with:
                if other_id in ids_on_table:
                    violations.append(
                        f"Incompatible guests {g.id} and {other_id} seated together on {tid}."
                    )

    return ValidationReport(
        is_valid=len(violations) == 0,
        violations=violations,
        checked_constraints=list(CHECKED_CONSTRAINTS),
    )
