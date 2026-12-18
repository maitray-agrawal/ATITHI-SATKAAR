from __future__ import annotations

import copy
import math
import os
import time
from collections import defaultdict
from dataclasses import dataclass

from ortools.sat.python import cp_model

from .models import (
    CostOfYesResult,
    EventInput,
    FlaggedWarmthGuest,
    Guest,
    InputValidationError,
    SolveMetrics,
    SolveMode,
    SolveResult,
    StageReport,
    StageStatus,
    StrategyComparisonEntry,
    StrategyComparisonResult,
    Table,
    validate_event_input,
)
from .reasons import build_placement_reasons
from .validator import validate_seat_plan

STATUS_MAP: dict[int, StageStatus] = {
    cp_model.OPTIMAL: "OPTIMAL",
    cp_model.FEASIBLE: "FEASIBLE",
    cp_model.INFEASIBLE: "INFEASIBLE",
    cp_model.UNKNOWN: "UNKNOWN",
    cp_model.MODEL_INVALID: "INFEASIBLE",
}


@dataclass
class _Block:
    id: str
    family_id: str
    guest_indices: list[int]
    size: int
    warmth_demand: int
    accessible_demand: int
    fixed_table_id: str | None
    prev_table_counts: dict[str, int]
    preferred_zone_counts: dict[str, int]


def _are_incompatible(g1: Guest, g2: Guest) -> bool:
    return g2.id in g1.incompatible_with or g1.id in g2.incompatible_with


def _split_guests_with_incompat(
    guests_with_idx: list[tuple[int, Guest]],
    max_size: int = 10,
) -> list[list[tuple[int, Guest]]]:
    chunks: list[list[tuple[int, Guest]]] = []
    for item in guests_with_idx:
        _, guest = item
        placed = False
        for chunk in chunks:
            if len(chunk) < max_size and all(
                not _are_incompatible(guest, other) for _, other in chunk
            ):
                chunk.append(item)
                placed = True
                break
        if not placed:
            chunks.append([item])
    return chunks


def _build_blocks(
    guests: list[Guest],
    tables_by_id: dict[str, Table],
    mode: SolveMode,
) -> tuple[list[_Block], list[str]]:
    errors: list[str] = []
    by_family: dict[str, list[tuple[int, Guest]]] = defaultdict(list)

    for idx, g in enumerate(guests):
        if not g.is_active:
            continue
        if g.is_locked and (not g.table_id or g.table_id not in tables_by_id):
            errors.append(
                f"Locked conflict: guest {g.id} ({g.state}) does not have a valid table_id ({g.table_id})."
            )
        by_family[g.family_id].append((idx, g))

    if errors:
        return [], errors

    blocks: list[_Block] = []
    for family_id in sorted(by_family.keys()):
        members = sorted(by_family[family_id], key=lambda item: item[1].id)

        if len(members) <= 10:
            for i in range(len(members)):
                for j in range(i + 1, len(members)):
                    if _are_incompatible(members[i][1], members[j][1]):
                        errors.append(
                            f"Locked/block conflict: family {family_id} (size {len(members)} <= 10) "
                            f"contains incompatible guests {members[i][1].id} and {members[j][1].id}."
                        )
            locked_tables = {g.table_id for _, g in members if g.is_locked and g.table_id}
            if len(locked_tables) > 1:
                errors.append(
                    f"Locked conflict: family {family_id} (size {len(members)} <= 10) has locked "
                    f"guests on conflicting tables {sorted(locked_tables)}."
                )
            fixed_table = next(iter(locked_tables)) if locked_tables else None
            sub_groups = [(f"{family_id}#1", members, fixed_table)]
        else:
            sub_groups = _split_large_family(family_id, members, mode)

        for block_id, chunk, fixed_table in sub_groups:
            prev_counts: dict[str, int] = defaultdict(int)
            pref_zone_counts: dict[str, int] = defaultdict(int)
            warmth_demand = 0
            accessible_demand = 0
            indices: list[int] = []

            for idx, g in chunk:
                indices.append(idx)
                if g.needs_warmth:
                    warmth_demand += 1
                if g.needs_accessible_seat:
                    accessible_demand += 1
                if g.table_id and g.table_id in tables_by_id and g.seat_number is not None:
                    prev_counts[g.table_id] += 1
                if g.preferred_zone in ("A", "B"):
                    pref_zone_counts[g.preferred_zone] += 1

            blocks.append(
                _Block(
                    id=block_id,
                    family_id=family_id,
                    guest_indices=indices,
                    size=len(chunk),
                    warmth_demand=warmth_demand,
                    accessible_demand=accessible_demand,
                    fixed_table_id=fixed_table,
                    prev_table_counts=dict(prev_counts),
                    preferred_zone_counts=dict(pref_zone_counts),
                )
            )

    return blocks, errors


def _split_large_family(
    family_id: str,
    members: list[tuple[int, Guest]],
    mode: SolveMode,
) -> list[tuple[str, list[tuple[int, Guest]], str | None]]:
    if mode == "repair" and all(g.block_id for _, g in members):
        by_block: dict[str, list[tuple[int, Guest]]] = defaultdict(list)
        for item in members:
            by_block[item[1].block_id or ""].append(item)

        valid_existing = True
        for _, chunk in by_block.items():
            if len(chunk) > 10:
                valid_existing = False
                break
            has_locked = any(g.is_locked for _, g in chunk)
            has_unlocked = any(not g.is_locked for _, g in chunk)
            # Keep ASSIGNED guests unlocked even if a companion in their old sub-block checked in
            if has_locked and has_unlocked:
                valid_existing = False
                break
            locked_tables = {g.table_id for _, g in chunk if g.is_locked and g.table_id}
            if len(locked_tables) > 1:
                valid_existing = False
                break
            for i in range(len(chunk)):
                for j in range(i + 1, len(chunk)):
                    if _are_incompatible(chunk[i][1], chunk[j][1]):
                        valid_existing = False
                        break
                if not valid_existing:
                    break
            if not valid_existing:
                break

        if valid_existing:
            result: list[tuple[str, list[tuple[int, Guest]], str | None]] = []
            for bid in sorted(by_block.keys()):
                chunk = by_block[bid]
                locked_tables = {g.table_id for _, g in chunk if g.is_locked and g.table_id}
                fixed = next(iter(locked_tables)) if locked_tables else None
                result.append((bid, chunk, fixed))
            return result

    locked_by_table: dict[str, list[tuple[int, Guest]]] = defaultdict(list)
    unlocked: list[tuple[int, Guest]] = []
    for item in members:
        _, g = item
        if g.is_locked and g.table_id:
            locked_by_table[g.table_id].append(item)
        else:
            unlocked.append(item)

    sub_groups: list[tuple[str, list[tuple[int, Guest]], str | None]] = []
    seq = 1

    # Never fold ASSIGNED (unlocked) guests into a locked chunk; keep them free to move
    for tid in sorted(locked_by_table.keys()):
        for chunk in _split_guests_with_incompat(locked_by_table[tid], max_size=10):
            sub_groups.append((f"{family_id}#{seq}", chunk, tid))
            seq += 1

    if unlocked:
        if mode == "repair":
            by_prev_table: dict[str, list[tuple[int, Guest]]] = defaultdict(list)
            no_prev: list[tuple[int, Guest]] = []
            for item in unlocked:
                if item[1].table_id:
                    by_prev_table[item[1].table_id].append(item)
                else:
                    no_prev.append(item)
            for tid in sorted(by_prev_table.keys()):
                for chunk in _split_guests_with_incompat(by_prev_table[tid], max_size=10):
                    sub_groups.append((f"{family_id}#{seq}", chunk, None))
                    seq += 1
            unlocked = no_prev

        if unlocked:
            num_chunks = math.ceil(len(unlocked) / 10)
            target_size = max(1, min(10, math.ceil(len(unlocked) / num_chunks)))
            for chunk in _split_guests_with_incompat(unlocked, max_size=target_size):
                sub_groups.append((f"{family_id}#{seq}", chunk, None))
                seq += 1

    return sub_groups


def _diagnose_shortages_and_conflicts(
    guests: list[Guest],
    tables: list[Table],
    blocks: list[_Block],
    incompatible_pairs: set[tuple[int, int]],
) -> list[str]:
    """Produce explicit shortage & locked-conflict infeasibility diagnostics."""
    diagnostics: list[str] = []
    tables_by_id = {t.id: t for t in tables}

    active_guests = [g for g in guests if g.is_active]
    total_seats = sum(t.capacity for t in tables)
    if len(active_guests) > total_seats:
        diagnostics.append(
            f"Seat shortage: {len(active_guests)} active guests require seats, "
            f"but total capacity across {len(tables)} tables is {total_seats} seats "
            f"(short by {len(active_guests) - total_seats} seats)."
        )

    total_acc_demand = sum(1 for g in active_guests if g.needs_accessible_seat)
    total_acc_seats = sum(t.accessible_seat_count for t in tables)
    if total_acc_demand > total_acc_seats:
        diagnostics.append(
            f"Accessible seat shortage: {total_acc_demand} active guests need accessible seats, "
            f"but only {total_acc_seats} accessible seats exist across all tables "
            f"(short by {total_acc_demand - total_acc_seats} accessible seats)."
        )

    max_table_cap = max(t.capacity for t in tables)
    max_table_acc = max(t.accessible_seat_count for t in tables)
    for b in blocks:
        if b.size > max_table_cap:
            diagnostics.append(
                f"Seat shortage: block {b.id} requires {b.size} seats, "
                f"exceeding largest table capacity {max_table_cap} (short by {b.size - max_table_cap} seats)."
            )
        if b.accessible_demand > max_table_acc:
            diagnostics.append(
                f"Accessible seat shortage: block {b.id} requires {b.accessible_demand} accessible seats, "
                f"exceeding maximum table accessible_seat_count {max_table_acc} "
                f"(short by {b.accessible_demand - max_table_acc} accessible seats)."
            )

    locked_blocks_by_table: dict[str, list[int]] = defaultdict(list)
    for b_idx, b in enumerate(blocks):
        if b.fixed_table_id is not None:
            locked_blocks_by_table[b.fixed_table_id].append(b_idx)

    for tid, b_indices in sorted(locked_blocks_by_table.items()):
        tbl = tables_by_id[tid]
        locked_seats = sum(blocks[i].size for i in b_indices)
        if locked_seats > tbl.capacity:
            diagnostics.append(
                f"Seat shortage / locked conflict on {tid}: locked blocks require {locked_seats} seats, "
                f"exceeding capacity {tbl.capacity} (short by {locked_seats - tbl.capacity} seats)."
            )
        locked_acc = sum(blocks[i].accessible_demand for i in b_indices)
        if locked_acc > tbl.accessible_seat_count:
            diagnostics.append(
                f"Accessible seat shortage on locked table {tid}: locked blocks require {locked_acc} accessible seats, "
                f"but {tid} has {tbl.accessible_seat_count} accessible seats "
                f"(short by {locked_acc - tbl.accessible_seat_count} accessible seats)."
            )
        for i in range(len(b_indices)):
            for j in range(i + 1, len(b_indices)):
                b1, b2 = b_indices[i], b_indices[j]
                pair = (min(b1, b2), max(b1, b2))
                if pair in incompatible_pairs:
                    diagnostics.append(
                        f"Locked conflict on {tid}: incompatible blocks {blocks[b1].id} and {blocks[b2].id} "
                        f"are both locked to {tid}."
                    )

    return diagnostics


def _stage2_seat_matching(
    guests: list[Guest],
    blocks: list[_Block],
    block_to_table_idx: dict[int, int],
    tables: list[Table],
) -> tuple[list[Guest], int, int]:
    """Deterministic seat matching where unmoved guests keep their exact seat."""
    updated = [copy.deepcopy(g) for g in guests]
    guests_per_table: dict[int, list[int]] = defaultdict(list)

    for b_idx, block in enumerate(blocks):
        t_idx = block_to_table_idx[b_idx]
        for g_idx in block.guest_indices:
            updated[g_idx].block_id = block.id
            guests_per_table[t_idx].append(g_idx)

    for g in updated:
        if not g.is_active:
            g.table_id = None
            g.seat_number = None
            g.block_id = None

    moved_table = 0
    moved_seat_only = 0

    for t_idx, table in enumerate(tables):
        g_indices = sorted(
            guests_per_table.get(t_idx, []),
            key=lambda idx: (updated[idx].family_id, updated[idx].id),
        )
        if not g_indices:
            continue

        acc_limit = table.accessible_seat_count
        acc_seats = set(range(1, acc_limit + 1))
        std_seats = set(range(acc_limit + 1, table.capacity + 1))

        taken_seats: set[int] = set()
        kept_seat_for_guest: dict[int, int] = {}

        staying_candidates = sorted(
            [
                idx
                for idx in g_indices
                if guests[idx].table_id == table.id
                and guests[idx].seat_number is not None
                and 1 <= guests[idx].seat_number <= table.capacity
            ],
            key=lambda idx: (0 if guests[idx].is_locked else 1, idx),
        )

        staying_non_acc_in_acc: list[int] = []
        for idx in staying_candidates:
            prev_seat = guests[idx].seat_number
            assert prev_seat is not None
            if prev_seat in taken_seats:
                continue
            if updated[idx].is_locked:
                # Locked guests keep their exact seat unconditionally
                taken_seats.add(prev_seat)
                kept_seat_for_guest[idx] = prev_seat
            elif updated[idx].needs_accessible_seat:
                if prev_seat in acc_seats:
                    taken_seats.add(prev_seat)
                    kept_seat_for_guest[idx] = prev_seat
            else:
                if prev_seat in std_seats:
                    taken_seats.add(prev_seat)
                    kept_seat_for_guest[idx] = prev_seat
                else:
                    staying_non_acc_in_acc.append(idx)

        total_acc_needed = sum(1 for idx in g_indices if updated[idx].needs_accessible_seat)
        kept_acc_by_acc_guests = sum(
            1 for idx in kept_seat_for_guest if updated[idx].needs_accessible_seat
        )
        remaining_acc_needed = total_acc_needed - kept_acc_by_acc_guests
        free_acc_count = len(acc_seats - taken_seats)
        spare_acc_for_non_acc = max(0, free_acc_count - remaining_acc_needed)

        staying_non_acc_in_acc.sort(
            key=lambda idx: (guests[idx].seat_number or 0, updated[idx].id)
        )
        for idx in staying_non_acc_in_acc[:spare_acc_for_non_acc]:
            prev_seat = guests[idx].seat_number
            assert prev_seat is not None
            if prev_seat not in taken_seats:
                taken_seats.add(prev_seat)
                kept_seat_for_guest[idx] = prev_seat

        free_acc_seats = sorted(acc_seats - taken_seats)
        unseated_acc = [
            idx
            for idx in g_indices
            if idx not in kept_seat_for_guest and updated[idx].needs_accessible_seat
        ]
        unseated_acc.sort(key=lambda idx: updated[idx].id)

        if len(unseated_acc) > len(free_acc_seats):
            raise RuntimeError(
                f"Accessible seat shortage on {table.id}: needed {len(unseated_acc)}, "
                f"available {len(free_acc_seats)}."
            )
        for idx, seat in zip(unseated_acc, free_acc_seats):
            taken_seats.add(seat)
            kept_seat_for_guest[idx] = seat

        free_std_seats = sorted(std_seats - taken_seats)
        remaining_acc_seats = sorted(acc_seats - taken_seats)
        ordered_remaining_seats = free_std_seats + remaining_acc_seats

        unseated_non_acc = [
            idx
            for idx in g_indices
            if idx not in kept_seat_for_guest and not updated[idx].needs_accessible_seat
        ]
        unseated_non_acc.sort(key=lambda idx: updated[idx].id)

        if len(unseated_non_acc) > len(ordered_remaining_seats):
            raise RuntimeError(
                f"Seat shortage on {table.id}: needed {len(unseated_non_acc)}, "
                f"available {len(ordered_remaining_seats)}."
            )
        for idx, seat in zip(unseated_non_acc, ordered_remaining_seats):
            taken_seats.add(seat)
            kept_seat_for_guest[idx] = seat

        for idx in g_indices:
            old_t = guests[idx].table_id
            old_s = guests[idx].seat_number
            new_t = table.id
            new_s = kept_seat_for_guest[idx]
            updated[idx].table_id = new_t
            updated[idx].seat_number = new_s

            if old_t is not None and old_s is not None:
                if old_t != new_t:
                    moved_table += 1
                elif old_s != new_s:
                    moved_seat_only += 1

    return updated, moved_table, moved_seat_only


def _count_cold_warmth_and_prefs(
    guests: list[Guest],
    tables: list[Table],
    heater_zones_working: dict[str, bool],
) -> tuple[int, int]:
    """Compute exact cold warmth-needing guests and preference penalties on a plan."""
    tables_by_id = {t.id: t for t in tables}
    guest_by_id = {g.id: g for g in guests}
    cold_warmth = 0
    pref_penalties = 0
    seen_pref_pairs: set[tuple[str, str]] = set()

    for g in guests:
        if not g.is_active or not g.table_id or g.table_id not in tables_by_id:
            continue
        tbl = tables_by_id[g.table_id]
        if g.needs_warmth and not tbl.is_warm(heater_zones_working):
            cold_warmth += 1
        if g.preferred_zone in ("A", "B") and tbl.heater_zone != g.preferred_zone:
            pref_penalties += 1
        for pid in g.preferred_with:
            other = guest_by_id.get(pid)
            if not other or not other.is_active:
                continue
            pair = (min(g.id, pid), max(g.id, pid))
            if pair in seen_pref_pairs:
                continue
            seen_pref_pairs.add(pair)
            if other.table_id != g.table_id:
                pref_penalties += 1

    return cold_warmth, pref_penalties


def _flag_locked_warmth_guests(
    guests: list[Guest],
    tables: list[Table],
    heater_zones_working: dict[str, bool],
) -> list[FlaggedWarmthGuest]:
    """Identify warmth-needing guests stuck on cold tables due to lock constraints."""
    tables_by_id = {t.id: t for t in tables}
    locked_by_block: dict[str, list[str]] = defaultdict(list)
    for g in guests:
        if g.is_active and g.is_locked:
            bid = g.block_id or f"{g.family_id}#1"
            locked_by_block[bid].append(g.id)

    flagged: list[FlaggedWarmthGuest] = []
    for g in guests:
        if not g.is_active or not g.needs_warmth or not g.table_id:
            continue
        tbl = tables_by_id.get(g.table_id)
        if not tbl or tbl.is_warm(heater_zones_working):
            continue
        bid = g.block_id or f"{g.family_id}#1"
        lock_holders = locked_by_block.get(bid, [])
        if g.is_locked or lock_holders:
            flagged.append(
                FlaggedWarmthGuest(
                    guest_id=g.id,
                    guest_name=g.name,
                    family_id=g.family_id,
                    block_id=bid,
                    state=g.state,
                    table_id=g.table_id,
                    seat_number=g.seat_number,
                    locked_by_guest_ids=list(lock_holders),
                    message=(
                        f"Guest {g.id} ({g.name}) needs warmth on cold table {g.table_id} "
                        f"and is pinned by locked guest(s) {lock_holders}. "
                        "Planner action required: unlock one guest at a time if relocation is needed."
                    ),
                )
            )
    return flagged


def _rejected_result(
    mode: SolveMode,
    overall_status: StageStatus,
    start_ts: float,
    budget_seconds: float,
    stages: list[StageReport],
    guests: list[Guest],
    diagnostics: list[str],
) -> SolveResult:
    return SolveResult(
        mode=mode,
        accepted=False,
        plan_updated=False,
        overall_status=overall_status,
        total_duration_ms=round((time.perf_counter() - start_ts) * 1000.0, 2),
        budget_seconds=budget_seconds,
        stages=stages,
        guests=[copy.deepcopy(g) for g in guests],
        metrics=None,
        placement_reasons={},
        validation=None,
        diagnostics=diagnostics,
    )


def solve_seating(
    event: EventInput,
    mode: SolveMode = "initial",
    budget_seconds: float = 20.0,
) -> SolveResult:
    """Solve Stage 1 (CP-SAT lexicographic) and Stage 2 (deterministic seat matching)."""
    validate_event_input(event)
    start_ts = time.perf_counter()

    tables = event.tables
    guests = event.guests
    tables_by_id = {t.id: t for t in tables}
    table_idx_by_id = {t.id: i for i, t in enumerate(tables)}

    blocks, block_errors = _build_blocks(guests, tables_by_id, mode)
    total_active = sum(1 for g in guests if g.is_active)
    total_cancelled = len(guests) - total_active

    if block_errors:
        return _rejected_result(
            mode=mode,
            overall_status="INFEASIBLE",
            start_ts=start_ts,
            budget_seconds=budget_seconds,
            stages=[
                StageReport(
                    stage="stage1_precheck",
                    status="INFEASIBLE",
                    objective_value=None,
                    duration_ms=round((time.perf_counter() - start_ts) * 1000.0, 2),
                    budget_allocated_ms=round(budget_seconds * 1000.0, 2),
                )
            ],
            guests=guests,
            diagnostics=block_errors,
        )

    num_blocks = len(blocks)
    num_tables = len(tables)

    if num_blocks == 0:
        updated_guests = [copy.deepcopy(g) for g in guests]
        for g in updated_guests:
            g.table_id = None
            g.seat_number = None
            g.block_id = None
        validation = validate_seat_plan(guests, updated_guests, tables)
        elapsed_ms = round((time.perf_counter() - start_ts) * 1000.0, 2)
        return SolveResult(
            mode=mode,
            accepted=validation.is_valid,
            plan_updated=validation.is_valid,
            overall_status="OPTIMAL",
            total_duration_ms=elapsed_ms,
            budget_seconds=budget_seconds,
            stages=[
                StageReport(
                    stage="stage2_seating",
                    status="OPTIMAL",
                    objective_value=0,
                    duration_ms=elapsed_ms,
                    budget_allocated_ms=round(budget_seconds * 1000.0, 2),
                )
            ],
            guests=updated_guests,
            metrics=SolveMetrics(
                total_active_guests=0,
                total_cancelled_guests=total_cancelled,
                total_blocks=0,
                total_tables=num_tables,
                total_seats=sum(t.capacity for t in tables),
                cold_warmth_guests=0,
                moved_guests=0,
                moved_table_guests=0,
                moved_seat_only_guests=0,
                preference_penalties=0,
                locked_guests=0,
                locked_blocks=0,
            ),
            placement_reasons={},
            validation=validation,
        )

    guest_id_to_block: dict[str, int] = {}
    for b_idx, block in enumerate(blocks):
        for g_idx in block.guest_indices:
            guest_id_to_block[guests[g_idx].id] = b_idx

    incompatible_pairs: set[tuple[int, int]] = set()
    for b1_idx, block in enumerate(blocks):
        for g_idx in block.guest_indices:
            for other_id in guests[g_idx].incompatible_with:
                b2_idx = guest_id_to_block.get(other_id)
                if b2_idx is None:
                    continue
                if b2_idx == b1_idx:
                    return _rejected_result(
                        mode=mode,
                        overall_status="INFEASIBLE",
                        start_ts=start_ts,
                        budget_seconds=budget_seconds,
                        stages=[
                            StageReport(
                                stage="stage1_precheck",
                                status="INFEASIBLE",
                                objective_value=None,
                                duration_ms=round((time.perf_counter() - start_ts) * 1000.0, 2),
                                budget_allocated_ms=round(budget_seconds * 1000.0, 2),
                            )
                        ],
                        guests=guests,
                        diagnostics=[
                            f"Incompatible conflict: block {block.id} contains mutually "
                            f"incompatible guests {guests[g_idx].id} and {other_id}."
                        ],
                    )
                incompatible_pairs.add((min(b1_idx, b2_idx), max(b1_idx, b2_idx)))

    pre_diagnostics = _diagnose_shortages_and_conflicts(
        guests, tables, blocks, incompatible_pairs
    )
    if pre_diagnostics:
        return _rejected_result(
            mode=mode,
            overall_status="INFEASIBLE",
            start_ts=start_ts,
            budget_seconds=budget_seconds,
            stages=[
                StageReport(
                    stage="stage1_precheck",
                    status="INFEASIBLE",
                    objective_value=None,
                    duration_ms=round((time.perf_counter() - start_ts) * 1000.0, 2),
                    budget_allocated_ms=round(budget_seconds * 1000.0, 2),
                )
            ],
            guests=guests,
            diagnostics=pre_diagnostics,
        )

    # Build Stage 1 CP-SAT model
    model = cp_model.CpModel()
    x: dict[tuple[int, int], cp_model.IntVar] = {
        (b, t): model.NewBoolVar(f"x_{b}_{t}")
        for b in range(num_blocks)
        for t in range(num_tables)
    }

    for b in range(num_blocks):
        model.AddExactlyOne(x[b, t] for t in range(num_tables))

    for t in range(num_tables):
        model.Add(
            sum(blocks[b].size * x[b, t] for b in range(num_blocks)) <= tables[t].capacity
        )

    for b1, b2 in sorted(incompatible_pairs):
        for t in range(num_tables):
            model.Add(x[b1, t] + x[b2, t] <= 1)

    # Per table, limit incoming accessible demand to accessible seats still free after locks
    for t_idx, table in enumerate(tables):
        locked_acc_seats_taken = {
            g.seat_number
            for g in guests
            if g.is_active
            and g.is_locked
            and g.table_id == table.id
            and g.seat_number is not None
            and 1 <= g.seat_number <= table.accessible_seat_count
        }
        free_acc_after_locks = max(0, table.accessible_seat_count - len(locked_acc_seats_taken))

        incoming_terms = []
        for b_idx, block in enumerate(blocks):
            if block.accessible_demand <= 0:
                continue
            if block.fixed_table_id == table.id:
                kept_locked_acc = sum(
                    1
                    for gi in block.guest_indices
                    if guests[gi].is_locked
                    and guests[gi].needs_accessible_seat
                    and guests[gi].table_id == table.id
                    and guests[gi].seat_number is not None
                    and 1 <= guests[gi].seat_number <= table.accessible_seat_count
                )
                incoming = max(0, block.accessible_demand - kept_locked_acc)
            else:
                incoming = block.accessible_demand
            if incoming > 0:
                incoming_terms.append(incoming * x[b_idx, t_idx])

        model.Add((sum(incoming_terms) if incoming_terms else 0) <= free_acc_after_locks)

    for b_idx, block in enumerate(blocks):
        if block.fixed_table_id is not None:
            t_idx = table_idx_by_id[block.fixed_table_id]
            model.Add(x[b_idx, t_idx] == 1)

    is_warm_table = [t.is_warm(event.heater_zones_working) for t in tables]
    cold_warmth_terms = [
        blocks[b].warmth_demand * x[b, t]
        for b in range(num_blocks)
        for t in range(num_tables)
        if not is_warm_table[t] and blocks[b].warmth_demand > 0
    ]
    cold_warmth_expr = sum(cold_warmth_terms) if cold_warmth_terms else 0

    moved_terms = []
    if mode == "repair":
        for b_idx, block in enumerate(blocks):
            for prev_tid, count in block.prev_table_counts.items():
                t_idx = table_idx_by_id.get(prev_tid)
                if t_idx is not None and count > 0:
                    moved_terms.append(count * (1 - x[b_idx, t_idx]))
    moved_expr = sum(moved_terms) if moved_terms else 0

    seen_pref_pairs: set[tuple[str, str]] = set()
    pref_block_weights: dict[tuple[int, int], int] = defaultdict(int)
    for b1_idx, block in enumerate(blocks):
        for g_idx in block.guest_indices:
            g1_id = guests[g_idx].id
            for pref_id in guests[g_idx].preferred_with:
                b2_idx = guest_id_to_block.get(pref_id)
                if b2_idx is None or b2_idx == b1_idx:
                    continue
                g_pair = (min(g1_id, pref_id), max(g1_id, pref_id))
                if g_pair in seen_pref_pairs:
                    continue
                seen_pref_pairs.add(g_pair)
                pref_block_weights[(min(b1_idx, b2_idx), max(b1_idx, b2_idx))] += 1

    together_vars: dict[tuple[int, int], cp_model.IntVar] = {}
    table_of_vars: dict[int, cp_model.IntVar] = {}
    pref_constraints_added = False
    pref_expr_cached: cp_model.LinearExpr | int = 0

    def ensure_pref_expr() -> cp_model.LinearExpr | int:
        nonlocal pref_constraints_added
        if pref_constraints_added:
            return pref_expr_cached
        pref_terms = []
        if pref_block_weights:
            for b in range(num_blocks):
                tv = model.NewIntVar(0, num_tables - 1, f"tbl_{b}")
                model.Add(tv == sum(t * x[b, t] for t in range(num_tables)))
                table_of_vars[b] = tv
            for (b1, b2), weight in sorted(pref_block_weights.items()):
                together = model.NewBoolVar(f"pref_{b1}_{b2}")
                together_vars[(b1, b2)] = together
                model.Add(table_of_vars[b1] == table_of_vars[b2]).OnlyEnforceIf(together)
                pref_terms.append(weight * (1 - together))

        for b_idx, block in enumerate(blocks):
            for zone, count in block.preferred_zone_counts.items():
                for t_idx, table in enumerate(tables):
                    if table.heater_zone != zone:
                        pref_terms.append(count * x[b_idx, t_idx])

        pref_constraints_added = True
        return sum(pref_terms) if pref_terms else 0

    # Reserve 1.2 s (on 20 s budget) for Stage 2 seating matching, validation, and reasons
    effective_budget = min(20.0, float(budget_seconds))
    budget_seconds = effective_budget
    stage2_reserve = min(1.2, budget_seconds * 0.15)
    stage_sequence = (
        [
            ("stage1_warmth", lambda: cold_warmth_expr),
            ("stage1_preferences", ensure_pref_expr),
        ]
        if mode == "initial"
        else [
            ("stage1_warmth", lambda: cold_warmth_expr),
            ("stage1_moves", lambda: moved_expr),
            ("stage1_preferences", ensure_pref_expr),
        ]
    )

    stages_report: list[StageReport] = []
    last_solution_x: dict[tuple[int, int], int] | None = None
    best_objectives: dict[str, int] = {}

    for stage_idx, (stage_name, build_obj_expr) in enumerate(stage_sequence):
        obj_expr = build_obj_expr()
        if stage_name == "stage1_preferences":
            pref_expr_cached = obj_expr

        elapsed = time.perf_counter() - start_ts
        remaining = max(0.0001, budget_seconds - stage2_reserve - elapsed)
        stages_left = len(stage_sequence) - stage_idx
        if stage_idx < len(stage_sequence) - 1:
            stage_budget = max(0.0001, min(remaining / stages_left, budget_seconds * 0.35))
        else:
            stage_budget = max(0.0001, remaining - min(0.4, budget_seconds * 0.05))

        model.Minimize(obj_expr)
        if last_solution_x is not None:
            model.ClearHints()
            for key, val in last_solution_x.items():
                model.AddHint(x[key], val)
            if table_of_vars:
                for b, tv in table_of_vars.items():
                    t_val = next(t for t in range(num_tables) if last_solution_x[(b, t)] == 1)
                    model.AddHint(tv, t_val)
            if together_vars:
                for (b1, b2), var in together_vars.items():
                    same_tbl = int(
                        any(
                            last_solution_x[(b1, t)] == 1 and last_solution_x[(b2, t)] == 1
                            for t in range(num_tables)
                        )
                    )
                    model.AddHint(var, same_tbl)

        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = stage_budget
        solver.parameters.num_search_workers = min(8, os.cpu_count() or 4)
        solver.parameters.random_seed = 42

        s_start = time.perf_counter()
        raw_status = solver.Solve(model)
        s_duration_ms = round((time.perf_counter() - s_start) * 1000.0, 2)
        status = STATUS_MAP.get(raw_status, "UNKNOWN")

        if status not in ("OPTIMAL", "FEASIBLE"):
            stages_report.append(
                StageReport(
                    stage=stage_name,
                    status=status,
                    objective_value=None,
                    duration_ms=s_duration_ms,
                    budget_allocated_ms=round(stage_budget * 1000.0, 2),
                )
            )
            diag = (
                [
                    f"{stage_name} infeasible under capacity, accessible-seat, incompatibility, "
                    "or locked-block constraints; existing plan preserved."
                ]
                if status == "INFEASIBLE"
                else [
                    f"{stage_name} returned {status} within {stage_budget:.4f}s budget; "
                    "existing plan preserved."
                ]
            )
            return _rejected_result(
                mode=mode,
                overall_status=status,
                start_ts=start_ts,
                budget_seconds=budget_seconds,
                stages=stages_report,
                guests=guests,
                diagnostics=diag,
            )

        obj_val = int(round(solver.ObjectiveValue()))
        best_objectives[stage_name] = obj_val
        stages_report.append(
            StageReport(
                stage=stage_name,
                status=status,
                objective_value=obj_val,
                duration_ms=s_duration_ms,
                budget_allocated_ms=round(stage_budget * 1000.0, 2),
            )
        )

        last_solution_x = {
            (b, t): int(solver.Value(x[b, t]))
            for b in range(num_blocks)
            for t in range(num_tables)
        }
        if not isinstance(obj_expr, int):
            if status == "OPTIMAL":
                model.Add(obj_expr == obj_val)
            else:
                model.Add(obj_expr <= obj_val)

    assert last_solution_x is not None
    block_to_table_idx: dict[int, int] = {}
    for b in range(num_blocks):
        assigned = [t for t in range(num_tables) if last_solution_x[(b, t)] == 1]
        if len(assigned) != 1:
            return _rejected_result(
                mode=mode,
                overall_status="INFEASIBLE",
                start_ts=start_ts,
                budget_seconds=budget_seconds,
                stages=stages_report,
                guests=guests,
                diagnostics=[f"Block {blocks[b].id} assignment count invalid ({len(assigned)})."],
            )
        block_to_table_idx[b] = assigned[0]

    # Stage 2: Deterministic seat matching
    s2_start = time.perf_counter()
    s2_budget_ms = round(max(0.0, (budget_seconds - (s2_start - start_ts)) * 1000.0), 2)
    try:
        candidate_guests, moved_table, moved_seat_only = _stage2_seat_matching(
            guests, blocks, block_to_table_idx, tables
        )
    except RuntimeError as exc:
        s2_duration_ms = round((time.perf_counter() - s2_start) * 1000.0, 2)
        stages_report.append(
            StageReport(
                stage="stage2_seating",
                status="INFEASIBLE",
                objective_value=None,
                duration_ms=s2_duration_ms,
                budget_allocated_ms=s2_budget_ms,
            )
        )
        return _rejected_result(
            mode=mode,
            overall_status="INFEASIBLE",
            start_ts=start_ts,
            budget_seconds=budget_seconds,
            stages=stages_report,
            guests=guests,
            diagnostics=[str(exc)],
        )

    s2_duration_ms = round((time.perf_counter() - s2_start) * 1000.0, 2)
    moved_total = moved_table + moved_seat_only

    # Independent seat-level hard-constraint validation
    validation = validate_seat_plan(guests, candidate_guests, tables)
    if not validation.is_valid:
        stages_report.append(
            StageReport(
                stage="stage2_seating",
                status="INFEASIBLE",
                objective_value=None,
                duration_ms=s2_duration_ms,
                budget_allocated_ms=s2_budget_ms,
            )
        )
        return _rejected_result(
            mode=mode,
            overall_status="INFEASIBLE",
            start_ts=start_ts,
            budget_seconds=budget_seconds,
            stages=stages_report,
            guests=guests,
            diagnostics=validation.violations,
        )

    stages_report.append(
        StageReport(
            stage="stage2_seating",
            status="OPTIMAL",
            objective_value=moved_total,
            duration_ms=s2_duration_ms,
            budget_allocated_ms=s2_budget_ms,
        )
    )

    reasons = build_placement_reasons(
        guests, candidate_guests, tables, event.heater_zones_working
    )

    overall_status: StageStatus = (
        "OPTIMAL"
        if all(st.status == "OPTIMAL" for st in stages_report)
        else "FEASIBLE"
    )
    total_ms = round((time.perf_counter() - start_ts) * 1000.0, 2)

    metrics = SolveMetrics(
        total_active_guests=total_active,
        total_cancelled_guests=total_cancelled,
        total_blocks=num_blocks,
        total_tables=num_tables,
        total_seats=sum(t.capacity for t in tables),
        cold_warmth_guests=best_objectives.get("stage1_warmth", 0),
        moved_guests=moved_total,
        moved_table_guests=moved_table,
        moved_seat_only_guests=moved_seat_only,
        preference_penalties=best_objectives.get("stage1_preferences", 0),
        locked_guests=sum(1 for g in candidate_guests if g.is_active and g.is_locked),
        locked_blocks=sum(1 for b in blocks if b.fixed_table_id is not None),
    )

    return SolveResult(
        mode=mode,
        accepted=True,
        plan_updated=True,
        overall_status=overall_status,
        total_duration_ms=total_ms,
        budget_seconds=budget_seconds,
        stages=stages_report,
        guests=candidate_guests,
        metrics=metrics,
        placement_reasons=reasons,
        validation=validation,
        flagged_locked_warmth_guests=_flag_locked_warmth_guests(
            candidate_guests, tables, event.heater_zones_working
        ),
        diagnostics=[],
    )


def evaluate_cost_of_yes(
    event: EventInput,
    proposed_guests: list[Guest],
    budget_seconds: float = 20.0,
) -> CostOfYesResult:
    """Dry-run adding a proposed family without mutating or persisting anything."""
    validate_event_input(event)
    cold_before, _ = _count_cold_warmth_and_prefs(
        event.guests, event.tables, event.heater_zones_working
    )
    existing_positions = {
        g.id: (g.table_id, g.seat_number)
        for g in event.guests
        if g.is_active and g.table_id is not None and g.seat_number is not None
    }

    dry_guests = [copy.deepcopy(g) for g in event.guests] + [
        copy.deepcopy(pg) for pg in proposed_guests
    ]
    dry_event = EventInput(
        tables=copy.deepcopy(event.tables),
        guests=dry_guests,
        heater_zones_working=dict(event.heater_zones_working),
    )

    try:
        validate_event_input(dry_event)
    except InputValidationError as exc:
        dummy = _rejected_result(
            mode="repair",
            overall_status="INFEASIBLE",
            start_ts=time.perf_counter(),
            budget_seconds=budget_seconds,
            stages=[],
            guests=event.guests,
            diagnostics=[str(exc)],
        )
        return CostOfYesResult(
            fits=False,
            overall_status="INFEASIBLE",
            proposed_family_id=proposed_guests[0].family_id if proposed_guests else "",
            proposed_guest_count=len(proposed_guests),
            existing_guests_moved=0,
            cold_warmth_before=cold_before,
            cold_warmth_after=cold_before,
            warmth_impact_delta=0,
            blocking_constraints=[str(exc)],
            flagged_locked_warmth_guests=[],
            solve_result=dummy,
        )
    except Exception:
        safe_msg = "Proposed update could not be validated."
        dummy = _rejected_result(
            mode="repair",
            overall_status="INFEASIBLE",
            start_ts=time.perf_counter(),
            budget_seconds=budget_seconds,
            stages=[],
            guests=event.guests,
            diagnostics=[safe_msg],
        )
        return CostOfYesResult(
            fits=False,
            overall_status="INFEASIBLE",
            proposed_family_id=proposed_guests[0].family_id if proposed_guests else "",
            proposed_guest_count=len(proposed_guests),
            existing_guests_moved=0,
            cold_warmth_before=cold_before,
            cold_warmth_after=cold_before,
            warmth_impact_delta=0,
            blocking_constraints=[safe_msg],
            flagged_locked_warmth_guests=[],
            solve_result=dummy,
        )

    res = solve_seating(dry_event, mode="repair", budget_seconds=budget_seconds)
    if not res.accepted:
        return CostOfYesResult(
            fits=False,
            overall_status=res.overall_status,
            proposed_family_id=proposed_guests[0].family_id if proposed_guests else "",
            proposed_guest_count=len(proposed_guests),
            existing_guests_moved=0,
            cold_warmth_before=cold_before,
            cold_warmth_after=cold_before,
            warmth_impact_delta=0,
            blocking_constraints=list(res.diagnostics),
            flagged_locked_warmth_guests=[],
            solve_result=res,
        )

    existing_moved = 0
    for g in res.guests:
        if g.id in existing_positions and g.is_active:
            if (g.table_id, g.seat_number) != existing_positions[g.id]:
                existing_moved += 1

    cold_after = res.metrics.cold_warmth_guests if res.metrics else cold_before
    return CostOfYesResult(
        fits=True,
        overall_status=res.overall_status,
        proposed_family_id=proposed_guests[0].family_id if proposed_guests else "",
        proposed_guest_count=len(proposed_guests),
        existing_guests_moved=existing_moved,
        cold_warmth_before=cold_before,
        cold_warmth_after=cold_after,
        warmth_impact_delta=cold_after - cold_before,
        blocking_constraints=[],
        flagged_locked_warmth_guests=list(res.flagged_locked_warmth_guests),
        solve_result=res,
    )


def greedy_swap_repair(event: EventInput, budget_seconds: float = 20.0) -> SolveResult:
    """Deterministic single-swap greedy baseline: first valid free seats or same-size single swap."""
    validate_event_input(event)
    start_ts = time.perf_counter()
    tables = event.tables
    guests = event.guests
    tables_by_id = {t.id: t for t in tables}
    table_idx_by_id = {t.id: i for i, t in enumerate(tables)}
    num_tables = len(tables)

    blocks, block_errors = _build_blocks(guests, tables_by_id, "repair")
    if block_errors:
        return _rejected_result(
            mode="repair",
            overall_status="INFEASIBLE",
            start_ts=start_ts,
            budget_seconds=20.0,
            stages=[
                StageReport("greedy_swap", "INFEASIBLE", None, 0.0, 20000.0)
            ],
            guests=guests,
            diagnostics=block_errors,
        )

    guest_id_to_block: dict[str, int] = {}
    for b_idx, block in enumerate(blocks):
        for g_idx in block.guest_indices:
            guest_id_to_block[guests[g_idx].id] = b_idx

    incompat_adj: dict[int, set[int]] = defaultdict(set)
    for b1_idx, block in enumerate(blocks):
        for g_idx in block.guest_indices:
            for other_id in guests[g_idx].incompatible_with:
                b2_idx = guest_id_to_block.get(other_id)
                if b2_idx is None:
                    continue
                if b2_idx == b1_idx:
                    return _rejected_result(
                        mode="repair",
                        overall_status="INFEASIBLE",
                        start_ts=start_ts,
                        budget_seconds=20.0,
                        stages=[
                            StageReport("greedy_swap", "INFEASIBLE", None, 0.0, 20000.0)
                        ],
                        guests=guests,
                        diagnostics=[f"Incompatible guests inside block {block.id}."],
                    )
                incompat_adj[b1_idx].add(b2_idx)
                incompat_adj[b2_idx].add(b1_idx)

    # Initial placement from current table_ids
    block_table: dict[int, int | None] = {}
    table_blocks: dict[int, list[int]] = defaultdict(list)
    for b_idx, b in enumerate(blocks):
        if b.fixed_table_id is not None:
            t_idx = table_idx_by_id[b.fixed_table_id]
        else:
            tids = {
                guests[gi].table_id
                for gi in b.guest_indices
                if guests[gi].table_id in table_idx_by_id
            }
            t_idx = table_idx_by_id[next(iter(tids))] if len(tids) == 1 else None
        block_table[b_idx] = t_idx
        if t_idx is not None:
            table_blocks[t_idx].append(b_idx)

    def table_used(t_idx: int, exclude: set[int] | None = None) -> tuple[int, int]:
        ex = exclude or set()
        cap = sum(blocks[bi].size for bi in table_blocks[t_idx] if bi not in ex)
        acc = sum(blocks[bi].accessible_demand for bi in table_blocks[t_idx] if bi not in ex)
        return cap, acc

    def can_fit(b_idx: int, t_idx: int, exclude: set[int] | None = None) -> bool:
        ex = exclude or set()
        cap_used, acc_used = table_used(t_idx, ex)
        tbl = tables[t_idx]
        if cap_used + blocks[b_idx].size > tbl.capacity:
            return False
        if acc_used + blocks[b_idx].accessible_demand > tbl.accessible_seat_count:
            return False
        for other_bi in table_blocks[t_idx]:
            if other_bi not in ex and other_bi in incompat_adj[b_idx]:
                return False
        return True

    is_warm = [t.is_warm(event.heater_zones_working) for t in tables]

    def is_block_affected(b_idx: int) -> bool:
        b = blocks[b_idx]
        if b.fixed_table_id is not None:
            return False
        t_idx = block_table[b_idx]
        if t_idx is None:
            return True
        if b.warmth_demand > 0 and not is_warm[t_idx]:
            return True
        cap_used, acc_used = table_used(t_idx)
        if cap_used > tables[t_idx].capacity or acc_used > tables[t_idx].accessible_seat_count:
            return True
        if any(other in incompat_adj[b_idx] for other in table_blocks[t_idx]):
            return True
        return False

    affected = [
        b_idx for b_idx in range(len(blocks)) if is_block_affected(b_idx)
    ]
    affected.sort(
        key=lambda bi: (
            0 if block_table[bi] is None else 1,
            -blocks[bi].warmth_demand,
            -blocks[bi].accessible_demand,
            blocks[bi].id,
        )
    )

    for b_idx in affected:
        if not is_block_affected(b_idx):
            continue
        cur_t = block_table[b_idx]
        b = blocks[b_idx]
        # Candidate table order: warm tables first if warmth_demand > 0
        candidate_tables = sorted(
            [t for t in range(num_tables) if t != cur_t],
            key=lambda t: (
                0 if (b.warmth_demand > 0 and is_warm[t]) else 1,
                t,
            ),
        )

        # 1. Try first valid free seats
        placed = False
        for target_t in candidate_tables:
            if b.warmth_demand > 0 and cur_t is not None and not is_warm[cur_t] and not is_warm[target_t]:
                # Don't move a cold warmth block to another cold table unless cur_t was invalid
                cap_u, acc_u = table_used(cur_t)
                if cap_u <= tables[cur_t].capacity and acc_u <= tables[cur_t].accessible_seat_count and not any(
                    o in incompat_adj[b_idx] for o in table_blocks[cur_t]
                ):
                    continue
            if can_fit(b_idx, target_t):
                if cur_t is not None:
                    table_blocks[cur_t].remove(b_idx)
                table_blocks[target_t].append(b_idx)
                block_table[b_idx] = target_t
                placed = True
                break

        if placed or cur_t is None:
            continue

        # 2. Try first valid same-size swap with an unlocked block
        for target_t in candidate_tables:
            if b.warmth_demand > 0 and not is_warm[cur_t] and not is_warm[target_t]:
                continue
            for other_bi in list(table_blocks[target_t]):
                other_b = blocks[other_bi]
                if other_b.fixed_table_id is not None or other_b.size != b.size:
                    continue
                if b.warmth_demand > 0 and not is_warm[cur_t] and other_b.warmth_demand >= b.warmth_demand:
                    continue
                if can_fit(b_idx, target_t, exclude={other_bi}) and can_fit(
                    other_bi, cur_t, exclude={b_idx}
                ):
                    table_blocks[cur_t].remove(b_idx)
                    table_blocks[target_t].remove(other_bi)
                    table_blocks[target_t].append(b_idx)
                    table_blocks[cur_t].append(other_bi)
                    block_table[b_idx] = target_t
                    block_table[other_bi] = cur_t
                    placed = True
                    break
            if placed:
                break

    if any(block_table[bi] is None for bi in range(len(blocks))):
        elapsed_ms = round((time.perf_counter() - start_ts) * 1000.0, 2)
        return _rejected_result(
            mode="repair",
            overall_status="INFEASIBLE",
            start_ts=start_ts,
            budget_seconds=20.0,
            stages=[StageReport("greedy_swap", "INFEASIBLE", None, elapsed_ms, 20000.0)],
            guests=guests,
            diagnostics=["Single-swap greedy could not place all unassigned/affected blocks."],
        )

    final_map = {bi: int(block_table[bi]) for bi in range(len(blocks)) if block_table[bi] is not None}
    try:
        candidate_guests, moved_table, moved_seat_only = _stage2_seat_matching(
            guests, blocks, final_map, tables
        )
    except RuntimeError as exc:
        elapsed_ms = round((time.perf_counter() - start_ts) * 1000.0, 2)
        return _rejected_result(
            mode="repair",
            overall_status="INFEASIBLE",
            start_ts=start_ts,
            budget_seconds=20.0,
            stages=[StageReport("greedy_swap", "INFEASIBLE", None, elapsed_ms, 20000.0)],
            guests=guests,
            diagnostics=[str(exc)],
        )

    validation = validate_seat_plan(guests, candidate_guests, tables)
    elapsed_ms = round((time.perf_counter() - start_ts) * 1000.0, 2)
    if not validation.is_valid:
        return _rejected_result(
            mode="repair",
            overall_status="INFEASIBLE",
            start_ts=start_ts,
            budget_seconds=20.0,
            stages=[StageReport("greedy_swap", "INFEASIBLE", None, elapsed_ms, 20000.0)],
            guests=guests,
            diagnostics=validation.violations,
        )

    cold_warmth, pref_penalties = _count_cold_warmth_and_prefs(
        candidate_guests, tables, event.heater_zones_working
    )
    moved_total = moved_table + moved_seat_only
    total_active = sum(1 for g in candidate_guests if g.is_active)

    return SolveResult(
        mode="repair",
        accepted=True,
        plan_updated=True,
        overall_status="FEASIBLE",
        total_duration_ms=elapsed_ms,
        budget_seconds=20.0,
        stages=[
            StageReport("greedy_swap", "FEASIBLE", moved_total, elapsed_ms, 20000.0)
        ],
        guests=candidate_guests,
        metrics=SolveMetrics(
            total_active_guests=total_active,
            total_cancelled_guests=len(candidate_guests) - total_active,
            total_blocks=len(blocks),
            total_tables=num_tables,
            total_seats=sum(t.capacity for t in tables),
            cold_warmth_guests=cold_warmth,
            moved_guests=moved_total,
            moved_table_guests=moved_table,
            moved_seat_only_guests=moved_seat_only,
            preference_penalties=pref_penalties,
            locked_guests=sum(1 for g in candidate_guests if g.is_active and g.is_locked),
            locked_blocks=sum(1 for b in blocks if b.fixed_table_id is not None),
        ),
        placement_reasons=build_placement_reasons(
            guests, candidate_guests, tables, event.heater_zones_working
        ),
        validation=validation,
        flagged_locked_warmth_guests=_flag_locked_warmth_guests(
            candidate_guests, tables, event.heater_zones_working
        ),
    )


STRATEGY_LABELS: dict[str, str] = {
    "repair": "ATITHI repair (CP-SAT)",
    "full_resolve": "full re-solve (CP-SAT)",
    "greedy_swap": "single-swap greedy",
}


def compare_strategies(
    event: EventInput,
    budget_seconds: float = 20.0,
) -> StrategyComparisonResult:
    """Compare repair, full re-solve, and single-swap greedy under one shared total budget."""
    validate_event_input(event)
    total_budget = min(20.0, float(budget_seconds))
    compare_start = time.perf_counter()
    deadline = compare_start + total_budget

    # Run fast single-swap greedy baseline first (~10 ms) so it always receives time
    greedy_res = greedy_swap_repair(copy.deepcopy(event), budget_seconds=total_budget)

    rem_before_repair = max(0.0001, deadline - time.perf_counter())
    repair_budget = max(0.0001, min(rem_before_repair * 0.5, total_budget * 0.5))
    repair_res = solve_seating(
        copy.deepcopy(event), mode="repair", budget_seconds=repair_budget
    )

    overhead_cushion = min(0.35, total_budget * 0.02)
    rem_before_full = max(0.0001, deadline - time.perf_counter() - overhead_cushion)
    full_res = solve_seating(
        copy.deepcopy(event), mode="initial", budget_seconds=rem_before_full
    )

    strategies: list[tuple[str, SolveResult]] = [
        ("repair", repair_res),
        ("full_resolve", full_res),
        ("greedy_swap", greedy_res),
    ]

    prior_pos = {
        g.id: (g.table_id, g.seat_number)
        for g in event.guests
        if g.is_active and g.table_id is not None and g.seat_number is not None
    }

    entries: list[StrategyComparisonEntry] = []
    for name, res in strategies:
        if res.accepted and res.metrics is not None:
            moved = sum(
                1
                for g in res.guests
                if g.is_active
                and g.id in prior_pos
                and (g.table_id, g.seat_number) != prior_pos[g.id]
            )
            cold = res.metrics.cold_warmth_guests
            prefs = res.metrics.preference_penalties
        else:
            moved = 0
            cold = 0
            prefs = 0
        entries.append(
            StrategyComparisonEntry(
                strategy=name,  # type: ignore[arg-type]
                label=STRATEGY_LABELS[name],
                status=res.overall_status,
                accepted=res.accepted,
                guests_moved=moved,
                guests_left_cold=cold,
                preference_penalties=prefs,
                duration_ms=res.total_duration_ms,
                diagnostics=list(res.diagnostics),
            )
        )

    total_compare_ms = round((time.perf_counter() - compare_start) * 1000.0, 2)
    return StrategyComparisonResult(
        total_active_guests=sum(1 for g in event.guests if g.is_active),
        locked_guests=sum(1 for g in event.guests if g.is_active and g.is_locked),
        budget_seconds=total_budget,
        total_duration_ms=total_compare_ms,
        entries=entries,
    )


def undo_to_target_respecting_locks(
    current_event: EventInput,
    target_event: EventInput,
    budget_seconds: float = 20.0,
) -> tuple[SolveResult, bool]:
    """Restore target_event placements while respecting all new locks in current_event.

    Returns (SolveResult, repaired_due_to_locks).
    """
    validate_event_input(current_event)
    start_ts = time.perf_counter()

    target_by_id = {g.id: g for g in target_event.guests}
    current_by_id = {g.id: g for g in current_event.guests}

    # Build direct candidate: restore target guests, preserving current locks
    direct_guests: list[Guest] = []
    for tg in target_event.guests:
        g_copy = copy.deepcopy(tg)
        cg = current_by_id.get(tg.id)
        if cg is not None and cg.is_locked:
            g_copy.state = cg.state
        direct_guests.append(g_copy)

    # Also keep any guest added AFTER target_event ONLY if they are now locked
    for cg in current_event.guests:
        if cg.id not in target_by_id and cg.is_locked:
            direct_guests.append(copy.deepcopy(cg))

    # Build corresponding previous list aligned with direct_guests
    aligned_prev = [
        copy.deepcopy(current_by_id[dg.id]) if dg.id in current_by_id else copy.deepcopy(dg)
        for dg in direct_guests
    ]

    tables_by_id = {t.id: t for t in current_event.tables}
    has_working_warm_table = any(
        t.is_warm(current_event.heater_zones_working) for t in current_event.tables
    )

    direct_val = validate_seat_plan(aligned_prev, direct_guests, current_event.tables)
    # Never move a locked guest's table OR seat, and never restore warmth guests into a failed zone
    new_locks_ok = direct_val.is_valid and all(
        (dg.table_id, dg.seat_number)
        == (current_by_id[dg.id].table_id, current_by_id[dg.id].seat_number)
        for dg in direct_guests
        if dg.id in current_by_id and current_by_id[dg.id].is_locked
    )
    warmth_safe = not (
        has_working_warm_table
        and any(
            dg.is_active
            and dg.needs_warmth
            and dg.table_id in tables_by_id
            and not tables_by_id[dg.table_id].is_warm(current_event.heater_zones_working)
            and not (dg.id in current_by_id and current_by_id[dg.id].is_locked)
            for dg in direct_guests
        )
    )

    if new_locks_ok and warmth_safe:
        cold, prefs = _count_cold_warmth_and_prefs(
            direct_guests, current_event.tables, current_event.heater_zones_working
        )
        moved = sum(
            1
            for prev_g, curr_g in zip(aligned_prev, direct_guests)
            if curr_g.is_active
            and prev_g.table_id is not None
            and (curr_g.table_id, curr_g.seat_number) != (prev_g.table_id, prev_g.seat_number)
        )
        elapsed_ms = round((time.perf_counter() - start_ts) * 1000.0, 2)
        total_active = sum(1 for g in direct_guests if g.is_active)
        return (
            SolveResult(
                mode="repair",
                accepted=True,
                plan_updated=True,
                overall_status="OPTIMAL",
                total_duration_ms=elapsed_ms,
                budget_seconds=budget_seconds,
                stages=[StageReport("undo_restore", "OPTIMAL", moved, elapsed_ms, budget_seconds * 1000.0)],
                guests=direct_guests,
                metrics=SolveMetrics(
                    total_active_guests=total_active,
                    total_cancelled_guests=len(direct_guests) - total_active,
                    total_blocks=len({g.block_id or g.family_id for g in direct_guests if g.is_active}),
                    total_tables=len(current_event.tables),
                    total_seats=sum(t.capacity for t in current_event.tables),
                    cold_warmth_guests=cold,
                    moved_guests=moved,
                    moved_table_guests=moved,
                    moved_seat_only_guests=0,
                    preference_penalties=prefs,
                    locked_guests=sum(1 for g in direct_guests if g.is_active and g.is_locked),
                    locked_blocks=0,
                ),
                placement_reasons=build_placement_reasons(
                    aligned_prev, direct_guests, current_event.tables, current_event.heater_zones_working
                ),
                validation=direct_val,
                flagged_locked_warmth_guests=_flag_locked_warmth_guests(
                    direct_guests, current_event.tables, current_event.heater_zones_working
                ),
            ),
            False,
        )

    # New locks conflicted with restoring target_event directly:
    # Seed non-locked guests with target_event positions and pin current locks to current tables,
    # then run repair so every unlocked block reverts as close to target_event as locks allow.
    repair_seed_guests: list[Guest] = []
    for dg in direct_guests:
        cg = current_by_id.get(dg.id)
        if cg is not None and cg.is_locked:
            repair_seed_guests.append(copy.deepcopy(cg))
        else:
            repair_seed_guests.append(copy.deepcopy(dg))

    repaired = solve_seating(
        EventInput(
            tables=current_event.tables,
            guests=repair_seed_guests,
            heater_zones_working=dict(current_event.heater_zones_working),
        ),
        mode="repair",
        budget_seconds=budget_seconds,
    )
    if not repaired.accepted:
        return (
            _rejected_result(
                mode="repair",
                overall_status=repaired.overall_status,
                start_ts=start_ts,
                budget_seconds=budget_seconds,
                stages=repaired.stages,
                guests=current_event.guests,
                diagnostics=repaired.diagnostics,
            ),
            True,
        )
    # Verify locked guests did not change table or seat during repair
    for g in repaired.guests:
        cg = current_by_id.get(g.id)
        if cg is not None and cg.is_locked and (g.table_id, g.seat_number) != (cg.table_id, cg.seat_number):
            return (
                _rejected_result(
                    mode="repair",
                    overall_status="INFEASIBLE",
                    start_ts=start_ts,
                    budget_seconds=budget_seconds,
                    stages=repaired.stages,
                    guests=current_event.guests,
                    diagnostics=[f"Locked guest {g.id} seat could not be preserved during undo."],
                ),
                True,
            )
    return repaired, True

