import type { MovedGuestDelta, Table } from "../types/domain";

export interface UsherRunSheetRow {
  key: string;
  familyId: string;
  guestCount: number;
  guestNames: string[];
  fromTable: string;
  fromTableLabel: string;
  toTable: string;
  toTableLabel: string;
  seatSummary: string;
  reason: string;
  englishMessage: string;
  hindiMessage: string;
}

function formatTableLabel(tableId: string | null, tablesById: Map<string, Table>, zones: { A: boolean; B: boolean }): string {
  if (!tableId) return "Unassigned";
  const t = tablesById.get(tableId);
  if (!t) return tableId;
  if (t.heater_zone === "none") return `${t.id} (Courtyard COLD)`;
  const warm = zones[t.heater_zone];
  return `${t.id} (Zone ${t.heater_zone} ${warm ? "WARM" : "COLD"})`;
}

function pickPrimaryReasonAndHindi(
  deltas: MovedGuestDelta[],
  fromTable: string,
  toTable: string,
  tablesById: Map<string, Table>,
  zones: { A: boolean; B: boolean },
  placementReasons: Record<string, string[]>
): { reason: string; reasonHi: string } {
  const allReasons: string[] = [];
  for (const d of deltas) {
    const rList = placementReasons[d.guest_id] || [];
    for (const r of rList) {
      if (!allReasons.includes(r)) allReasons.push(r);
    }
  }

  if (fromTable === toTable) {
    const seatAdj = allReasons.find((r) => r.startsWith("Seat adjusted"));
    return {
      reason: seatAdj || `Seat adjusted on ${toTable} for accessibility rules.`,
      reasonHi: `टेबल ${toTable} पर सुगम सीट नियमों के अनुसार सीट बदली गई`,
    };
  }

  const fromTbl = tablesById.get(fromTable);
  const fromFailedWarmZone =
    fromTbl && fromTbl.heater_zone !== "none" && !zones[fromTbl.heater_zone];

  const warmthReason = allReasons.find((r) => r.startsWith("Warmth need satisfied"));
  if (warmthReason) {
    return {
      reason: warmthReason,
      reasonHi: fromFailedWarmZone
        ? `टेबल ${fromTable} का हीटर बंद होने पर गर्म टेबल ${toTable} पर सुरक्षित स्थानांतरण`
        : `वरिष्ठ/ठंड संवेदनशील अतिथियों को गर्म टेबल ${toTable} पर बैठाने के लिए`,
    };
  }

  const accReason = allReasons.find((r) => r.startsWith("Accessible need matched"));
  if (accReason) {
    return {
      reason: accReason,
      reasonHi: `सुगम (सुलभ) सीट और परिवार को साथ बैठाने के लिए`,
    };
  }

  const incompatReason = allReasons.find((r) => r.startsWith("Hard constraint separated"));
  if (incompatReason) {
    return {
      reason: incompatReason,
      reasonHi: `असंगत अतिथियों को अलग रखते हुए परिवार को साथ बैठाने के लिए`,
    };
  }

  const repairReason = allReasons.find((r) => r.startsWith("Moved during repair"));
  if (repairReason) {
    return {
      reason: repairReason,
      reasonHi: fromFailedWarmZone
        ? `हीटर ज़ोन बंद होने के बाद न्यूनतम बदलाव के साथ पुनः व्यवस्था`
        : `न्यूनतम बदलाव के साथ परिवार को साथ समायोजित करने के लिए`,
    };
  }

  return {
    reason: `Relocated family block from ${fromTable} to ${toTable} during plan repair.`,
    reasonHi: `मरम्मत योजना के अंतर्गत परिवार को टेबल ${fromTable} से ${toTable} पर स्थानांतरित किया गया`,
  };
}

export function buildUsherRunSheet(
  movedDetails: MovedGuestDelta[],
  tables: Table[],
  heaterZonesWorking: { A: boolean; B: boolean },
  placementReasons: Record<string, string[]>
): UsherRunSheetRow[] {
  if (!movedDetails.length) return [];

  const tablesById = new Map(tables.map((t) => [t.id, t]));
  const grouped = new Map<string, MovedGuestDelta[]>();

  for (const delta of movedDetails) {
    const fromT = delta.from_table || "Unassigned";
    const toT = delta.to_table || "Unassigned";
    const key = `${delta.family_id}::${fromT}::${toT}`;
    const bucket = grouped.get(key) || [];
    bucket.push(delta);
    grouped.set(key, bucket);
  }

  const rows: UsherRunSheetRow[] = [];
  for (const [key, deltas] of grouped.entries()) {
    const sorted = [...deltas].sort((a, b) => (a.to_seat ?? 99) - (b.to_seat ?? 99));
    const familyId = sorted[0].family_id;
    const fromTable = sorted[0].from_table || "Unassigned";
    const toTable = sorted[0].to_table || "Unassigned";
    const fromTableLabel = formatTableLabel(sorted[0].from_table, tablesById, heaterZonesWorking);
    const toTableLabel = formatTableLabel(sorted[0].to_table, tablesById, heaterZonesWorking);

    const guestNames = sorted.map((d) => d.guest_name);
    const seats = sorted
      .map((d) => d.to_seat)
      .filter((s): s is number => typeof s === "number");
    const seatSummary = seats.length
      ? seats.length === 1
        ? `Seat ${seats[0]}`
        : `Seats ${seats.join(", ")}`
      : "Assigned seats";

    const namesPreview =
      guestNames.length <= 3
        ? guestNames.join(", ")
        : `${guestNames.slice(0, 3).join(", ")} +${guestNames.length - 3} more`;

    const { reason, reasonHi } = pickPrimaryReasonAndHindi(
      sorted,
      fromTable,
      toTable,
      tablesById,
      heaterZonesWorking,
      placementReasons
    );

    const guestNoun = sorted.length === 1 ? "guest" : "guests";
    const englishMessage =
      `[ATITHI-SATKAAR Usher] Family ${familyId} (${sorted.length} ${guestNoun}: ${namesPreview}): ` +
      `Please guide from ${fromTableLabel} to ${toTableLabel} (${seatSummary}). Reason: ${reason}`;

    const hindiMessage =
      `[अतिथि-सत्कार सूचना] परिवार ${familyId} (${sorted.length} अतिथि: ${namesPreview}): ` +
      `कृपया टेबल ${fromTable} से टेबल ${toTable} (${seatSummary}) पर ले जाएं। कारण: ${reasonHi}।`;

    rows.push({
      key,
      familyId,
      guestCount: sorted.length,
      guestNames,
      fromTable,
      fromTableLabel,
      toTable,
      toTableLabel,
      seatSummary,
      reason,
      englishMessage,
      hindiMessage,
    });
  }

  return rows.sort((a, b) => a.familyId.localeCompare(b.familyId) || a.fromTable.localeCompare(b.fromTable));
}
