import React, { useState } from "react";
import type { Guest, GuestState, Table } from "../types/domain";

interface Props {
  table: Table | undefined;
  guests: Guest[];
  placementReasons: Record<string, string[]>;
  heaterZonesWorking: { A: boolean; B: boolean };
  busy: boolean;
  onUpdateGuestState: (guestId: string, state: GuestState) => Promise<void>;
  onCancelGuest: (guestId: string) => Promise<void>;
  onUnlockSingleGuest: (guestId: string, reason: string) => Promise<void>;
}

export const TableInspector: React.FC<Props> = ({
  table,
  guests,
  placementReasons,
  heaterZonesWorking,
  busy,
  onUpdateGuestState,
  onCancelGuest,
  onUnlockSingleGuest,
}) => {
  const [unlockReason, setUnlockReason] = useState("Planner relocation after heater check");

  if (!table) {
    return (
      <section className="card">
        <h2>Table Seats &amp; Placement Reasons</h2>
        <p className="muted">Click any table on the floor plan to inspect seats and reasons.</p>
      </section>
    );
  }

  const tableGuests = guests.filter(
    (g) => g.state !== "CANCELLED" && g.table_id === table.id
  );
  const bySeat = new Map<number, Guest>();
  for (const g of tableGuests) {
    if (g.seat_number !== null) {
      bySeat.set(g.seat_number, g);
    }
  }

  const isWarm =
    table.heater_zone !== "none" && heaterZonesWorking[table.heater_zone];
  const seats = Array.from({ length: table.capacity }, (_, i) => i + 1);

  return (
    <section className="card">
      <div className="card-header">
        <div>
          <h2>
            {table.id} — {isWarm ? "🔥 WARM" : "❄️ COLD"}
          </h2>
          <span className="muted">
            Zone {table.heater_zone === "none" ? "Courtyard" : table.heater_zone} •{" "}
            {tableGuests.length}/{table.capacity} occupied • ♿ {table.accessible_seat_count}{" "}
            accessible seats
          </span>
        </div>
      </div>

      <div className="unlock-reason-row">
        <label htmlFor="unlock-reason">Unlock reason (1 guest):</label>
        <input
          id="unlock-reason"
          type="text"
          value={unlockReason}
          onChange={(e) => setUnlockReason(e.target.value)}
          placeholder="Reason for unlocking one guest"
        />
      </div>

      <div className="seats-list">
        {seats.map((seatNum) => {
          const guest = bySeat.get(seatNum);
          const isAccSeat = seatNum <= table.accessible_seat_count;

          if (!guest) {
            return (
              <div key={seatNum} className="seat-row seat-empty">
                <span className="seat-num">
                  Seat {seatNum} {isAccSeat ? "♿ Acc" : "Std"}
                </span>
                <span className="muted">Free seat</span>
              </div>
            );
          }

          const isLocked = guest.state === "CHECKED_IN" || guest.state === "SEATED";
          const reasons = placementReasons[guest.id] || [];

          return (
            <div key={seatNum} className={`seat-row ${isLocked ? "seat-locked" : ""}`}>
              <div className="seat-content">
                <div className="seat-top-line">
                  <span className="seat-num">
                    Seat {seatNum} {isAccSeat ? "♿ Acc" : "Std"}
                  </span>
                  <strong>{guest.name}</strong>
                  <span className="muted">
                    ({guest.id} • {guest.block_id || guest.family_id})
                  </span>
                  <span className={`state-pill state-${guest.state.toLowerCase()}`}>
                    {isLocked ? "🔒 " : ""}
                    {guest.state}
                  </span>
                </div>

                <div className="guest-flags">
                  {guest.needs_warmth && (
                    <span className={isWarm ? "flag-gold" : "flag-burgundy"}>
                      {isWarm ? "🔥 Needs warmth (Warm)" : "⚠ Needs warmth (COLD!)"}
                    </span>
                  )}
                  {guest.needs_accessible_seat && (
                    <span className="flag-charcoal">♿ Accessible need</span>
                  )}
                  {guest.incompatible_with.length > 0 && (
                    <span className="flag-burgundy">
                      ⊘ Avoid: {guest.incompatible_with.join(", ")}
                    </span>
                  )}
                </div>

                {reasons.length > 0 && (
                  <ul className="reasons-list">
                    {reasons.map((r, i) => (
                      <li key={i}>{r}</li>
                    ))}
                  </ul>
                )}
              </div>

              <div className="seat-actions">
                {guest.state === "ASSIGNED" && (
                  <>
                    <button
                      type="button"
                      className="btn-xs"
                      disabled={busy}
                      onClick={() => onUpdateGuestState(guest.id, "CHECKED_IN")}
                    >
                      Check In
                    </button>
                    <button
                      type="button"
                      className="btn-xs"
                      disabled={busy}
                      onClick={() => onUpdateGuestState(guest.id, "SEATED")}
                    >
                      Seat
                    </button>
                    <button
                      type="button"
                      className="btn-xs btn-xs-burgundy-outline"
                      disabled={busy}
                      onClick={() => onCancelGuest(guest.id)}
                    >
                      Cancel
                    </button>
                  </>
                )}
                {guest.state === "CHECKED_IN" && (
                  <button
                    type="button"
                    className="btn-xs"
                    disabled={busy}
                    onClick={() => onUpdateGuestState(guest.id, "SEATED")}
                  >
                    Seat
                  </button>
                )}
                {isLocked && (
                  <button
                    type="button"
                    className="btn-xs btn-xs-burgundy"
                    disabled={busy}
                    onClick={() =>
                      onUnlockSingleGuest(
                        guest.id,
                        unlockReason.trim() || "Relocation unlock"
                      )
                    }
                  >
                    Unlock (1)
                  </button>
                )}
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
};
