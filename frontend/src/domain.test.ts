import { describe, expect, it } from "vitest";
import { parseJwtClaims, sessionFromToken } from "./auth/cognito";
import { ANIMATION_DURATION_MS, buildFloorAnimationState } from "./utils/animation";
import { buildUsherRunSheet } from "./utils/usherRunSheet";
import type { Table } from "./types/domain";

describe("ATITHI-SATKAAR auth helpers", () => {
  it("parses valid JWT claims and sets ownerId from sub", () => {
    const exp = Math.floor(Date.now() / 1000) + 3600;
    const payload = btoa(
      JSON.stringify({
        sub: "judge-demo-synthetic",
        judge_demo: true,
        exp,
      })
    );
    const fakeJwt = `eyJhbGciOiJIUzI1NiJ9.${payload}.sig`;
    const claims = parseJwtClaims(fakeJwt);
    expect(claims?.sub).toBe("judge-demo-synthetic");
    const sess = sessionFromToken(fakeJwt);
    expect(sess.isAuthenticated).toBe(true);
    expect(sess.isJudgeDemo).toBe(true);
    expect(sess.ownerId).toBe("judge-demo-synthetic");
  });

  it("rejects expired or malformed tokens", () => {
    const expiredPayload = btoa(
      JSON.stringify({ sub: "user-1", exp: Math.floor(Date.now() / 1000) - 60 })
    );
    const expiredJwt = `eyJhbGciOiJIUzI1NiJ9.${expiredPayload}.sig`;
    expect(sessionFromToken(expiredJwt).isAuthenticated).toBe(false);
    expect(parseJwtClaims("not-a-jwt")).toBeNull();
  });
});

describe("ATITHI-SATKAAR Usher Run Sheet USP", () => {
  const tables: Table[] = [
    { id: "T01", name: "T01", heater_zone: "A", accessible_seat_count: 2, capacity: 10 },
    { id: "T11", name: "T11", heater_zone: "B", accessible_seat_count: 2, capacity: 10 },
  ];

  it("builds grouped family EN + HI messages from real solver output", () => {
    const rows = buildUsherRunSheet(
      [
        {
          guest_id: "G001",
          guest_name: "Dadi Ji",
          family_id: "FAM-01",
          from_table: "T01",
          from_seat: 1,
          to_table: "T11",
          to_seat: 1,
        },
        {
          guest_id: "G002",
          guest_name: "Dada Ji",
          family_id: "FAM-01",
          from_table: "T01",
          from_seat: 2,
          to_table: "T11",
          to_seat: 2,
        },
      ],
      tables,
      { A: false, B: true },
      {
        G001: ["Warmth need satisfied on warm table T11 (Heater Zone B working)."],
        G002: ["Moved during repair: T01 Seat 2 -> T11 Seat 2."],
      }
    );

    expect(rows).toHaveLength(1);
    expect(rows[0].familyId).toBe("FAM-01");
    expect(rows[0].fromTable).toBe("T01");
    expect(rows[0].toTable).toBe("T11");
    expect(rows[0].reason).toContain("Warmth need satisfied on warm table T11");
    expect(rows[0].englishMessage).toContain("T01 (Zone A COLD)");
    expect(rows[0].englishMessage).toContain("T11 (Zone B WARM)");
    expect(rows[0].hindiMessage).toContain("FAM-01");
    expect(rows[0].hindiMessage).toContain("T11");
  });

  it("returns empty run sheet when nobody moved", () => {
    expect(buildUsherRunSheet([], tables, { A: true, B: true }, {})).toEqual([]);
  });
});

describe("ATITHI-SATKAAR Floor Animations (Phase 5)", () => {
  it("groups moved family glides under 3s and handles zone failure without moves", () => {
    expect(ANIMATION_DURATION_MS).toBeLessThan(3000);
    const anim = buildFloorAnimationState("A", [
      {
        guest_id: "G001",
        guest_name: "Asha",
        family_id: "FAM-01",
        from_table: "T01",
        from_seat: 1,
        to_table: "T11",
        to_seat: 1,
      },
      {
        guest_id: "G002",
        guest_name: "Rohan",
        family_id: "FAM-01",
        from_table: "T01",
        from_seat: 2,
        to_table: "T11",
        to_seat: 2,
      },
      {
        guest_id: "G003",
        guest_name: "SeatAdjust",
        family_id: "FAM-02",
        from_table: "T11",
        from_seat: 4,
        to_table: "T11",
        to_seat: 5,
      },
    ]);
    expect(anim).not.toBeNull();
    expect(anim?.durationMs).toBeLessThan(3000);
    expect(anim?.failedZone).toBe("A");
    expect(anim?.moves).toHaveLength(1);
    expect(anim?.moves[0].familyId).toBe("FAM-01");
    expect(anim?.moves[0].guestCount).toBe(2);

    expect(buildFloorAnimationState(null, [])).toBeNull();
  });
});
