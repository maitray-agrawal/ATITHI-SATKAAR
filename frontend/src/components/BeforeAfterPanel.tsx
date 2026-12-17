import React from "react";
import type {
  CostOfYesResponse,
  LateFamilyInput,
  SolveResult,
} from "../types/domain";

interface Props {
  pendingProposal: {
    input: LateFamilyInput;
    preview: CostOfYesResponse;
  } | null;
  lastSolve: SolveResult | null;
  planVersion: number;
  activeGuestCount: number;
  busy: boolean;
  onApprove: () => Promise<void>;
  onReject: () => Promise<void>;
  onUndo: () => Promise<void>;
}

export const BeforeAfterPanel: React.FC<Props> = ({
  pendingProposal,
  lastSolve,
  planVersion,
  activeGuestCount,
  busy,
  onApprove,
  onReject,
  onUndo,
}) => {
  const isProposal = pendingProposal !== null;
  const preview = pendingProposal?.preview;

  const movedCount = isProposal
    ? preview!.existing_guests_moved
    : lastSolve?.metrics?.moved_guests ?? 0;

  const stayedCount = isProposal
    ? preview!.existing_guests_stayed
    : Math.max(0, activeGuestCount - movedCount);

  const unresolvedItems: string[] = isProposal
    ? [
        ...preview!.blocking_constraints,
        ...preview!.flagged_locked_warmth_guests.map((fw) => fw.message),
      ]
    : [
        ...(lastSolve?.diagnostics || []),
        ...(lastSolve?.flagged_locked_warmth_guests.map((fw) => fw.message) || []),
      ];

  const movedDetails = isProposal
    ? preview!.moved_details
    : lastSolve?.moved_details || [];

  return (
    <section className="card before-after-card" aria-label="Before and After Plan Comparison">
      <div className="card-header">
        <div>
          <h2>Before &amp; After Impact</h2>
          {isProposal ? (
            <span className="muted">
              Dry Run (not saved): <strong>{pendingProposal!.input.family_id}</strong> (
              {preview!.proposed_guest_count} guests) —{" "}
              <strong>{preview!.fits ? "FITS" : "DOES NOT FIT"}</strong> • Warmth delta:{" "}
              <strong>
                {preview!.warmth_impact_delta >= 0
                  ? `+${preview!.warmth_impact_delta}`
                  : preview!.warmth_impact_delta}
              </strong>
            </span>
          ) : (
            <span className="muted">
              Committed Plan v{planVersion}
              {lastSolve
                ? ` • ${lastSolve.mode.toUpperCase()} (${lastSolve.overall_status}, ${lastSolve.total_duration_ms.toFixed(
                    0
                  )} ms)`
                : " • No solve run yet"}
            </span>
          )}
        </div>

        <div className="button-row-tight">
          <button
            type="button"
            className="btn-gold"
            disabled={busy || !isProposal || !preview?.fits}
            title={
              !isProposal
                ? "Run a Late Family dry run first"
                : !preview?.fits
                ? "Cannot approve an infeasible proposal"
                : "Commit proposed family as a new plan version"
            }
            onClick={onApprove}
          >
            ✓ Approve
          </button>
          <button
            type="button"
            className="btn-secondary"
            disabled={busy || !isProposal}
            onClick={onReject}
          >
            ✕ Reject
          </button>
          <button
            type="button"
            className="btn-burgundy-outline"
            disabled={busy || planVersion <= 1}
            title={
              planVersion <= 1
                ? "Need at least 2 versions to undo"
                : "Restore previous version while respecting new locks"
            }
            onClick={onUndo}
          >
            ↩ Undo
          </button>
        </div>
      </div>

      <div className="ba-metrics-grid">
        <div className="ba-stat">
          <span className="ba-label">Moved</span>
          <strong className="ba-value">{movedCount}</strong>
          <span className="muted">existing guests changed table/seat</span>
        </div>
        <div className="ba-stat">
          <span className="ba-label">Stayed</span>
          <strong className="ba-value">{stayedCount}</strong>
          <span className="muted">existing guests kept exact seat</span>
        </div>
        <div className="ba-stat">
          <span className="ba-label">Unresolved</span>
          <strong className={`ba-value ${unresolvedItems.length > 0 ? "text-burgundy" : ""}`}>
            {unresolvedItems.length}
          </strong>
          <span className="muted">blocking constraints / locked cold elders</span>
        </div>
      </div>

      {isProposal && preview!.fits && preview!.proposed_guests_preview.length > 0 && (
        <div className="ba-detail-box">
          <strong>Proposed placement preview:</strong>{" "}
          {preview!.proposed_guests_preview
            .map((g) => `${g.name} → ${g.table_id} Seat ${g.seat_number}`)
            .join(" | ")}
        </div>
      )}

      {movedDetails.length > 0 && (
        <div className="ba-detail-box">
          <strong>Moved guests ({movedDetails.length}):</strong>{" "}
          {movedDetails
            .slice(0, 10)
            .map(
              (m) =>
                `${m.guest_name} (${m.from_table} S${m.from_seat} → ${m.to_table} S${m.to_seat})`
            )
            .join(" • ")}
          {movedDetails.length > 10 && ` (+${movedDetails.length - 10} more)`}
        </div>
      )}

      {unresolvedItems.length > 0 && (
        <div className="alert-infeasible" role="status">
          <strong>⚠ Unresolved / Requires Action:</strong>
          <ul>
            {unresolvedItems.map((msg, idx) => (
              <li key={idx}>{msg}</li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
};
