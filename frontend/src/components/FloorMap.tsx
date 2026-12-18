import React, { useLayoutEffect, useRef, useState } from "react";
import type { Guest, Table } from "../types/domain";
import type { FloorAnimationState } from "../utils/animation";

interface Props {
  tables: Table[];
  guests: Guest[];
  heaterZonesWorking: { A: boolean; B: boolean };
  selectedTableId: string;
  floorAnimation: FloorAnimationState | null;
  onSkipAnimation: () => void;
  onSelectTable: (tableId: string) => void;
}

interface MeasuredGlide {
  key: string;
  familyId: string;
  guestCount: number;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

const SnowflakeSvg: React.FC<{ animated: boolean }> = ({ animated }) => (
  <svg
    className={`svg-snowflake ${animated ? "svg-snowflake-anim" : ""}`}
    viewBox="0 0 24 24"
    width="18"
    height="18"
    fill="none"
    stroke="currentColor"
    strokeWidth="1.9"
    strokeLinecap="round"
    aria-hidden="true"
  >
    <line x1="12" y1="2" x2="12" y2="22" />
    <line x1="3.34" y1="7" x2="20.66" y2="17" />
    <line x1="20.66" y1="7" x2="3.34" y2="17" />
    <polyline points="9.5,4.5 12,7 14.5,4.5" />
    <polyline points="9.5,19.5 12,17 14.5,19.5" />
  </svg>
);

export const FloorMap: React.FC<Props> = ({
  tables,
  guests,
  heaterZonesWorking,
  selectedTableId,
  floorAnimation,
  onSkipAnimation,
  onSelectTable,
}) => {
  const containerRef = useRef<HTMLElement | null>(null);
  const tileRefs = useRef<Record<string, HTMLButtonElement | null>>({});
  const [measuredGlides, setMeasuredGlides] = useState<MeasuredGlide[]>([]);

  useLayoutEffect(() => {
    if (!floorAnimation || floorAnimation.moves.length === 0 || !containerRef.current) {
      setMeasuredGlides([]);
      return;
    }
    const hostRect = containerRef.current.getBoundingClientRect();
    const next: MeasuredGlide[] = [];
    for (const mv of floorAnimation.moves) {
      const fromEl = tileRefs.current[mv.fromTable];
      const toEl = tileRefs.current[mv.toTable];
      if (!fromEl || !toEl) continue;
      const r1 = fromEl.getBoundingClientRect();
      const r2 = toEl.getBoundingClientRect();
      next.push({
        key: mv.key,
        familyId: mv.familyId,
        guestCount: mv.guestCount,
        x1: r1.left - hostRect.left + r1.width / 2,
        y1: r1.top - hostRect.top + r1.height / 2,
        x2: r2.left - hostRect.left + r2.width / 2,
        y2: r2.top - hostRect.top + r2.height / 2,
      });
    }
    setMeasuredGlides(next);
  }, [floorAnimation]);

  const guestsByTable = new Map<string, Guest[]>();
  for (const g of guests) {
    if (g.state === "CANCELLED" || !g.table_id) continue;
    const list = guestsByTable.get(g.table_id) || [];
    list.push(g);
    guestsByTable.set(g.table_id, list);
  }

  const fromTables = new Set((floorAnimation?.moves || []).map((m) => m.fromTable));
  const toTables = new Set((floorAnimation?.moves || []).map((m) => m.toTable));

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
    <section ref={containerRef} className="card floor-map-card">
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
          {floorAnimation && (
            <button
              type="button"
              className="btn-xs btn-xs-burgundy-outline"
              onClick={onSkipAnimation}
            >
              Skip animation
            </button>
          )}
        </div>
      </div>

      {measuredGlides.length > 0 && floorAnimation && (
        <svg className="glide-overlay" aria-hidden="true">
          <defs>
            <marker
              id="glide-arrow"
              viewBox="0 0 10 10"
              refX="7"
              refY="5"
              markerWidth="6"
              markerHeight="6"
              orient="auto-start-reverse"
            >
              <path d="M 0 1 L 8 5 L 0 9 z" fill="#6b1d2f" />
            </marker>
          </defs>
          {measuredGlides.map((g, idx) => {
            const cx = (g.x1 + g.x2) / 2;
            const cy = Math.min(g.y1, g.y2) - 24 - (idx % 3) * 10;
            const dx = g.x1 - g.x2;
            const dy = g.y1 - g.y2;
            return (
              <g key={g.key}>
                <path
                  d={`M ${g.x1} ${g.y1} Q ${cx} ${cy} ${g.x2} ${g.y2}`}
                  className="glide-arc"
                  markerEnd="url(#glide-arrow)"
                />
                <g
                  className="glide-token"
                  style={
                    {
                      "--glide-dx": `${dx}px`,
                      "--glide-dy": `${dy}px`,
                      transformOrigin: `${g.x2}px ${g.y2}px`,
                    } as React.CSSProperties
                  }
                >
                  <rect
                    x={g.x2 - 42}
                    y={g.y2 - 12}
                    width="84"
                    height="24"
                    rx="12"
                    fill="#6b1d2f"
                    stroke="#e5c678"
                    strokeWidth="1.5"
                  />
                  <text
                    x={g.x2}
                    y={g.y2 + 4}
                    textAnchor="middle"
                    fontSize="10"
                    fontWeight="700"
                    fill="#fffdf8"
                  >
                    {g.familyId} ({g.guestCount})
                  </text>
                </g>
              </g>
            );
          })}
        </svg>
      )}

      {zones.map((zone) => {
        const zoneTables = tables.filter((t) => t.heater_zone === zone.key);
        if (zoneTables.length === 0) return null;
        const zoneWarm = zone.key !== "none" && heaterZonesWorking[zone.key];
        const isZoneJustFailed =
          floorAnimation?.failedZone === zone.key && !zoneWarm;

        return (
          <div
            key={zone.key}
            className={[
              "zone-section",
              isZoneJustFailed ? "zone-cold-transition" : "",
            ]
              .filter(Boolean)
              .join(" ")}
          >
            <div className="zone-header">
              <h3>
                {zone.title} ({zoneTables.length} tables)
              </h3>
              <span
                className={`badge ${zoneWarm ? "badge-gold" : "badge-charcoal"} zone-status-badge`}
              >
                {!zoneWarm && zone.key !== "none" && (
                  <SnowflakeSvg animated={Boolean(isZoneJustFailed)} />
                )}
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
                const animatePulse = Boolean(floorAnimation) && lockedCount > 0;

                return (
                  <button
                    key={table.id}
                    ref={(el) => {
                      tileRefs.current[table.id] = el;
                    }}
                    type="button"
                    onClick={() => onSelectTable(table.id)}
                    aria-pressed={isSelected}
                    className={[
                      "table-tile",
                      zoneWarm ? "tile-warm" : "tile-cold",
                      zoneWarm && floorAnimation ? "tile-warm-glow" : "",
                      isZoneJustFailed ? "tile-turning-cold" : "",
                      fromTables.has(table.id) ? "tile-glide-from" : "",
                      toTables.has(table.id) ? "tile-glide-to" : "",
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
                      <span
                        className={`mini-tag ${animatePulse ? "lock-pulse" : ""}`}
                        title="Locked guests on table"
                      >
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
