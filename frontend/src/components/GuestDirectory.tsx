import React, { useMemo, useState } from "react";
import type { Guest, GuestState, Table } from "../types/domain";

interface Props {
  guests: Guest[];
  tables: Table[];
  heaterZonesWorking: { A: boolean; B: boolean };
  busy: boolean;
  onSelectTable: (tableId: string) => void;
  onUpdateGuestState: (guestId: string, state: GuestState) => Promise<void>;
  onCancelGuest: (guestId: string) => Promise<void>;
  onUnlockSingleGuest: (guestId: string, reason: string) => Promise<void>;
}

export const GuestDirectory: React.FC<Props> = ({
  guests,
  tables,
  heaterZonesWorking,
  busy,
  onSelectTable,
  onUpdateGuestState,
  onCancelGuest,
  onUnlockSingleGuest,
}) => {
  const [query, setQuery] = useState("");
  const [stateFilter, setStateFilter] = useState<string>("ALL");

  const tableMap = useMemo(() => {
    const map = new Map<string, Table>();
    for (const t of tables) map.set(t.id, t);
    return map;
  }, [tables]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return guests.filter((g) => {
      if (stateFilter !== "ALL" && g.state !== stateFilter) return false;
      if (!q) return true;
      return (
        g.id.toLowerCase().includes(q) ||
        g.name.toLowerCase().includes(q) ||
        g.family_id.toLowerCase().includes(q) ||
        (g.table_id || "").toLowerCase().includes(q)
      );
    });
  }, [guests, query, stateFilter]);

  return (
    <section className="card">
      <div className="card-header">
        <div>
          <h2>Guest List &amp; Check-In ({filtered.length} of {guests.length})</h2>
          <span className="muted">Search by guest ID, name, family, or table</span>
        </div>
        <div className="filter-bar">
          <input
            type="search"
            placeholder="Search guest, family, table..."
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            aria-label="Search guests"
          />
          <select
            value={stateFilter}
            onChange={(e) => setStateFilter(e.target.value)}
            aria-label="Filter by state"
          >
            <option value="ALL">All States</option>
            <option value="ASSIGNED">ASSIGNED</option>
            <option value="CHECKED_IN">CHECKED_IN (Locked)</option>
            <option value="SEATED">SEATED (Locked)</option>
            <option value="CANCELLED">CANCELLED</option>
          </select>
        </div>
      </div>

      <div className="table-scroll">
        <table className="guest-table">
          <thead>
            <tr>
              <th>Guest</th>
              <th>Family / Block</th>
              <th>Table &amp; Seat</th>
              <th>Needs</th>
              <th>State</th>
              <th>Actions</th>
            </tr>
          </thead>
          <tbody>
            {filtered.slice(0, 60).map((g) => {
              const isLocked = g.state === "CHECKED_IN" || g.state === "SEATED";
              const tbl = g.table_id ? tableMap.get(g.table_id) : undefined;
              const isWarm =
                tbl && tbl.heater_zone !== "none" && heaterZonesWorking[tbl.heater_zone];

              return (
                <tr key={g.id}>
                  <td>
                    <strong>{g.name}</strong>
                    <div className="muted">{g.id}</div>
                  </td>
                  <td>
                    <div>{g.family_id}</div>
                    <div className="muted">{g.block_id || "—"}</div>
                  </td>
                  <td>
                    {g.table_id ? (
                      <button
                        type="button"
                        className="link-btn"
                        onClick={() => onSelectTable(g.table_id!)}
                      >
                        {g.table_id} • S{g.seat_number ?? "?"} ({isWarm ? "🔥 Warm" : "❄️ Cold"})
                      </button>
                    ) : (
                      <span className="muted">Unassigned</span>
                    )}
                  </td>
                  <td>
                    <div className="guest-flags">
                      {g.needs_warmth && (
                        <span className={isWarm ? "flag-gold" : "flag-burgundy"}>
                          {isWarm ? "🔥 Warmth" : "⚠ Cold Warmth"}
                        </span>
                      )}
                      {g.needs_accessible_seat && (
                        <span className="flag-charcoal">♿ Acc</span>
                      )}
                    </div>
                  </td>
                  <td>
                    <span className={`state-pill state-${g.state.toLowerCase()}`}>
                      {isLocked ? "🔒 " : ""}
                      {g.state}
                    </span>
                  </td>
                  <td>
                    <div className="row-actions">
                      {g.state === "ASSIGNED" && g.table_id && (
                        <>
                          <button
                            type="button"
                            className="btn-xs"
                            disabled={busy}
                            onClick={() => onUpdateGuestState(g.id, "CHECKED_IN")}
                          >
                            Check In
                          </button>
                          <button
                            type="button"
                            className="btn-xs btn-xs-burgundy-outline"
                            disabled={busy}
                            onClick={() => onCancelGuest(g.id)}
                          >
                            Cancel
                          </button>
                        </>
                      )}
                      {g.state === "CHECKED_IN" && (
                        <button
                          type="button"
                          className="btn-xs"
                          disabled={busy}
                          onClick={() => onUpdateGuestState(g.id, "SEATED")}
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
                            onUnlockSingleGuest(g.id, "Guest-list unlock")
                          }
                        >
                          Unlock (1)
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {filtered.length > 60 && (
          <p className="muted pad-sm">
            Showing first 60 matching guests. Refine your search to view others.
          </p>
        )}
      </div>
    </section>
  );
};
