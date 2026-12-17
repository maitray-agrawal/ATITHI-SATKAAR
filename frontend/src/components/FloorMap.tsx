import React from "react";
import type { Guest, Table } from "../types/domain";

interface Props {
  tables: Table[];
  guests: Guest[];
  heaterZonesWorking: { A: boolean; B: boolean };
  selectedTableId: string;
  onSelectTable: (tableId: string) => void;
}

export const FloorMap: React.FC<Props> = ({
  tables,
  guests,
  heaterZonesWorking,
  selectedTableId,
  onSelectTable,
}) => {
  const guestsByTable = new Map<string, Guest[]>();
  for (const g of guests) {
    if (g.state === "CANCELLED" || !g.table_id) continue;
    const list = guestsByTable.get(g.table_id) || [];
    list.push(g);
    guestsByTable.set(g.table_id, list);
  }

  const zones: Array<{ key: "A" | "B" | "none"; title: string; subtitle: string }> = [
    {
      key: "A",
      title: "Heater Zone A",
      subtitle: heaterZonesWorking.A ? "🔥 WARM (Working)" : "❄️ COLD (Heater Failed)",
    },
    {
      key: "B",
      title: "Heater Zone B",
      subtitle: heaterZonesWorking.B ? "🔥 WARM (Working)" : "❄️ COLD (Heater Failed)",
    },
    {
      key: "none",
      title: "Courtyard (No Heater)",
      subtitle: "❄️ COLD (Ambient)",
    },
  ];

  return (
    <section className="card">
      <div className="card-header">
        <div>
          <h2>42-Table Floor Plan (420 Seats)</h2>
          <span className="muted">
            Select a table to inspect seats, guests, locks, and placement reasons
          </span>
        </div>
        <div className="legend">
          <span className="legend-item">🔥 WARM</span>
          <span className="legend-item">❄️ COLD</span>
          <span className="legend-item">♿ Accessible</span>
          <span className="legend-item">🔒 Locked</span>
        </div>
      </div>

      {zones.map((zone) => {
        const zoneTables = tables.filter((t) => t.heater_zone === zone.key);
        if (zoneTables.length === 0) return null;
        const zoneWarm = zone.key !== "none" && heaterZonesWorking[zone.key];

        return (
          <div key={zone.key} className="zone-section">
            <div className="zone-header">
              <h3>
                {zone.title} ({zoneTables.length} tables)
              </h3>
              <span className={zoneWarm ? "badge badge-gold" : "badge badge-charcoal"}>
                {zone.subtitle}
              </span>
            </div>

            <div className="tables-grid">
              {zoneTables.map((table) => {
                const seated = guestsByTable.get(table.id) || [];
                const lockedCount = seated.filter(
                  (g) => g.state === "CHECKED_IN" || g.state === "SEATED"
                ).length;
                const warmthCount = seated.filter((g) => g.needs_warmth).length;
                const accCount = seated.filter((g) => g.needs_accessible_seat).length;
                const coldWarmthRisk = !zoneWarm && warmthCount > 0;
                const isSelected = table.id === selectedTableId;

                return (
                  <button
                    key={table.id}
                    type="button"
                    onClick={() => onSelectTable(table.id)}
                    aria-pressed={isSelected}
                    className={[
                      "table-tile",
                      zoneWarm ? "tile-warm" : "tile-cold",
                      coldWarmthRisk ? "tile-risk" : "",
                      isSelected ? "tile-selected" : "",
                    ]
                      .filter(Boolean)
                      .join(" ")}
                  >
                    <div className="tile-top">
                      <strong>{table.id}</strong>
                      <span>
                        {seated.length}/{table.capacity}
                      </span>
                    </div>
                    <div className="tile-temp">
                      {zoneWarm ? "🔥 WARM" : "❄️ COLD"}
                    </div>
                    <div className="tile-tags">
                      <span className="mini-tag" title="Accessible seats used / available">
                        ♿ {accCount}/{table.accessible_seat_count}
                      </span>
                      <span className="mini-tag" title="Locked guests on table">
                        🔒 {lockedCount}
                      </span>
                      {coldWarmthRisk && (
                        <span className="mini-tag tag-risk" title="Warmth guests on cold table">
                          ⚠ {warmthCount} cold
                        </span>
                      )}
                    </div>
                  </button>
                );
              })}
            </div>
          </div>
        );
      })}
    </section>
  );
};
