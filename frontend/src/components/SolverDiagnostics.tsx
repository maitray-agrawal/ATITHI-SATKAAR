import React from "react";
import type { SolveResult, StageStatus } from "../types/domain";

interface Props {
  lastSolve: SolveResult | null;
  hasValidPlan: boolean;
  planVersion: number;
}

const STATUS_BADGE: Record<StageStatus, string> = {
  OPTIMAL: "badge badge-optimal",
  FEASIBLE: "badge badge-feasible",
  INFEASIBLE: "badge badge-infeasible",
  UNKNOWN: "badge badge-unknown",
};

const STAGE_LABELS: Record<string, string> = {
  stage1_precheck: "Stage 1 Pre-Check",
  stage1_warmth: "Stage 1 (1) Warmth Objective",
  stage1_moves: "Stage 1 (2) Minimal Moves",
  stage1_preferences: "Stage 1 (3) Preferences",
  stage2_seating: "Stage 2 Deterministic Seating",
};

export const SolverDiagnostics: React.FC<Props> = ({
  lastSolve,
  hasValidPlan,
  planVersion,
}) => {
  if (!lastSolve) {
    return (
      <section className="card">
        <div className="card-header">
          <h2>Solver Stage Telemetry</h2>
          <span className="muted">20 s total budget • Stage 1 CP-SAT + Stage 2 Matching</span>
        </div>
        <p className="muted">
          No solve executed yet. Click <strong>Run Initial Solve</strong> to place all 400 synthetic
          guests across 42 tables (420 seats).
        </p>
      </section>
    );
  }

  const budgetMs = lastSolve.budget_seconds * 1000;
  const pct = Math.min(100, (lastSolve.total_duration_ms / budgetMs) * 100);

  return (
    <section className="card">
      <div className="card-header">
        <div>
          <h2>Solver Stage Telemetry</h2>
          <span className="muted">
            Mode: <strong>{lastSolve.mode.toUpperCase()}</strong> • Plan v{planVersion}{" "}
            ({hasValidPlan ? "Active Valid Plan" : "No Plan Committed"})
          </span>
        </div>
        <div className="header-badges">
          <span className={STATUS_BADGE[lastSolve.overall_status]}>
            {lastSolve.overall_status}
          </span>
          <span className="badge badge-neutral">
            {lastSolve.total_duration_ms.toFixed(1)} ms / {budgetMs.toFixed(0)} ms
          </span>
        </div>
      </div>

      {!lastSolve.accepted && (
        <div className="alert-danger" role="alert">
          <strong>Solve rejected ({lastSolve.overall_status}):</strong> Existing valid plan was{" "}
          <strong>NOT</strong> overwritten.{" "}
          {lastSolve.diagnostics.length > 0 && (
            <span>Details: {lastSolve.diagnostics.join(" | ")}</span>
          )}
        </div>
      )}

      <div className="budget-bar-wrap" aria-label="Solver 20 second budget usage">
        <div className="budget-bar-fill" style={{ width: `${Math.max(2, pct)}%` }} />
      </div>

      <div className="stages-grid">
        {lastSolve.stages.map((st) => (
          <div key={st.stage} className="stage-card">
            <div className="stage-top">
              <span className="stage-name">{STAGE_LABELS[st.stage] || st.stage}</span>
              <span className={STATUS_BADGE[st.status]}>{st.status}</span>
            </div>
            <div className="stage-meta">
              <span>
                Objective:{" "}
                <strong>{st.objective_value !== null ? st.objective_value : "—"}</strong>
              </span>
              <span>
                Time: <strong>{st.duration_ms.toFixed(1)} ms</strong>
              </span>
            </div>
          </div>
        ))}
      </div>
    </section>
  );
};
