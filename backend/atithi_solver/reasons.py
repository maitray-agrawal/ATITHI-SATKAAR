from __future__ import annotations

from collections import defaultdict

from .models import Guest, PlacementReason, Table


def build_placement_reasons(
    previous_guests: list[Guest],
    final_guests: list[Guest],
    tables: list[Table],
    heater_zones_working: dict[str, bool],
) -> dict[str, PlacementReason]:
    """Generate rule-based placement explanations for every active guest."""
    tables_by_id = {t.id: t for t in tables}
    final_by_id = {g.id: g for g in final_guests}
    family_sizes: dict[str, int] = defaultdict(int)
    block_sizes: dict[str, int] = defaultdict(int)
    block_locked: dict[str, list[str]] = defaultdict(list)

    for prev, curr in zip(previous_guests, final_guests):
        if not curr.is_active:
            continue
        family_sizes[curr.family_id] += 1
        bid = curr.block_id or f"{curr.family_id}#1"
        block_sizes[bid] += 1
        if prev.is_locked:
            block_locked[bid].append(curr.id)

    reasons_map: dict[str, PlacementReason] = {}

    for prev, curr in zip(previous_guests, final_guests):
        if not curr.is_active or curr.table_id is None or curr.seat_number is None:
            continue

        table = tables_by_id[curr.table_id]
        bid = curr.block_id or f"{curr.family_id}#1"
        fam_size = family_sizes[curr.family_id]
        blk_size = block_sizes[bid]
        is_warm = table.is_warm(heater_zones_working)

        reasons: list[str] = []

        # 1. Family / Block rule
        if fam_size <= 10:
            reasons.append(
                f"Family {curr.family_id} ({fam_size} <= 10) kept together in block {bid} on {table.id}."
            )
        else:
            reasons.append(
                f"Large family {curr.family_id} ({fam_size} > 10) split into block {bid} ({blk_size} <= 10) on {table.id}."
            )

        # 2. Lock rule
        if prev.is_locked:
            reasons.append(
                f"Locked guest ({prev.state}) pinned block {bid} to {table.id}."
            )
        elif block_locked[bid]:
            reasons.append(
                f"Pinned to {table.id} because locked block member(s) {block_locked[bid]} are checked-in/seated."
            )

        # 3. Warmth objective rule
        if curr.needs_warmth:
            if is_warm:
                reasons.append(
                    f"Warmth need satisfied on warm table {table.id} (Heater Zone {table.heater_zone} working)."
                )
            else:
                reasons.append(
                    f"Warmth need could not be met on {table.id} (Zone {table.heater_zone}) due to warm capacity or locks."
                )

        # 4. Accessibility & Stage 2 seat-matching rule
        if curr.needs_accessible_seat:
            reasons.append(
                f"Accessible need matched to accessible seat {curr.seat_number} (<= {table.accessible_seat_count} on {table.id})."
            )
        elif curr.seat_number > table.accessible_seat_count:
            reasons.append(
                f"Placed in standard seat {curr.seat_number} (preserving accessible seats 1..{table.accessible_seat_count})."
            )
        else:
            reasons.append(
                f"Placed in spare accessible seat {curr.seat_number} after all accessible needs on {table.id} were satisfied."
            )

        # 5. Incompatibility separation rule
        if curr.incompatible_with:
            other_locs = [
                f"{oid}@{final_by_id[oid].table_id}"
                for oid in curr.incompatible_with
                if oid in final_by_id and final_by_id[oid].is_active
            ]
            if other_locs:
                reasons.append(
                    f"Hard constraint separated from incompatible guest(s): {', '.join(other_locs)}."
                )

        # 6. Movement / Stage 2 preservation rule
        if prev.table_id is not None and prev.seat_number is not None:
            if prev.table_id == curr.table_id and prev.seat_number == curr.seat_number:
                reasons.append(
                    f"Unmoved from prior plan: kept {curr.table_id} Seat {curr.seat_number}."
                )
            elif prev.table_id == curr.table_id:
                reasons.append(
                    f"Seat adjusted on {curr.table_id}: Seat {prev.seat_number} -> Seat {curr.seat_number} to satisfy accessibility."
                )
            else:
                reasons.append(
                    f"Moved during repair: {prev.table_id} Seat {prev.seat_number} -> {curr.table_id} Seat {curr.seat_number}."
                )

        # 7. Preference rules
        for pid in curr.preferred_with:
            other = final_by_id.get(pid)
            if other and other.is_active:
                if other.table_id == curr.table_id:
                    reasons.append(
                        f"Preference satisfied: seated together with {pid} on {curr.table_id}."
                    )
                else:
                    reasons.append(
                        f"Preference unfulfilled: {pid} seated on {other.table_id}."
                    )

        reasons_map[curr.id] = PlacementReason(
            guest_id=curr.id,
            table_id=curr.table_id,
            seat_number=curr.seat_number,
            block_id=bid,
            reasons=reasons,
        )

    return reasons_map
