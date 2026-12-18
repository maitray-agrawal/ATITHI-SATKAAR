import type { MovedGuestDelta } from "../types/domain";

export interface GlideMoveItem {
  key: string;
  familyId: string;
  guestCount: number;
  fromTable: string;
  toTable: string;
}

export interface FloorAnimationState {
  id: number;
  failedZone: "A" | "B" | null;
  moves: GlideMoveItem[];
  durationMs: number;
}

export const ANIMATION_DURATION_MS = 2600;

export function buildFloorAnimationState(
  failedZone: "A" | "B" | null,
  movedDetails: MovedGuestDelta[],
  id = Date.now()
): FloorAnimationState | null {
  const byFamilyRoute = new Map<string, GlideMoveItem>();
  for (const delta of movedDetails) {
    if (!delta.from_table || !delta.to_table || delta.from_table === delta.to_table) {
      continue;
    }
    const key = `${delta.family_id}::${delta.from_table}::${delta.to_table}`;
    const existing = byFamilyRoute.get(key);
    if (existing) {
      existing.guestCount += 1;
    } else {
      byFamilyRoute.set(key, {
        key,
        familyId: delta.family_id,
        guestCount: 1,
        fromTable: delta.from_table,
        toTable: delta.to_table,
      });
    }
  }

  const moves = Array.from(byFamilyRoute.values()).slice(0, 14);
  if (!failedZone && moves.length === 0) {
    return null;
  }
  return {
    id,
    failedZone,
    moves,
    durationMs: ANIMATION_DURATION_MS,
  };
}
