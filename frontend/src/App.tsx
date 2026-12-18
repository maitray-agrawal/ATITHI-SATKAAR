import React, { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "./api/client";
import {
  type AuthSession,
  buildCognitoLoginUrl,
  clearAuthToken,
  getStoredToken,
  isCognitoConfigured,
  sessionFromToken,
  storeAuthToken,
} from "./auth/cognito";
import { BeforeAfterPanel } from "./components/BeforeAfterPanel";
import { FloorMap } from "./components/FloorMap";
import { GuestDirectory } from "./components/GuestDirectory";
import { TableInspector } from "./components/TableInspector";
import type {
  CostOfYesResponse,
  EventState,
  GuestState,
  HealthResponse,
  LateFamilyInput,
  MovedGuestDelta,
} from "./types/domain";
import {
  ANIMATION_DURATION_MS,
  buildFloorAnimationState,
  type FloorAnimationState,
} from "./utils/animation";

export function App() {
  const [session, setSession] = useState<AuthSession>(() =>
    sessionFromToken(getStoredToken())
  );
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [eventState, setEventState] = useState<EventState | null>(null);
  const [selectedTableId, setSelectedTableId] = useState<string>("T01");
  const [failZone, setFailZone] = useState<"A" | "B">("A");
  const [showLateForm, setShowLateForm] = useState(false);

  const [pendingProposal, setPendingProposal] = useState<{
    input: LateFamilyInput;
    preview: CostOfYesResponse;
  } | null>(null);

  const [lateFamilyId, setLateFamilyId] = useState("FAM-LATE-VIP");
  const [lateNames, setLateNames] = useState("Dadi Ji, Dada Ji, Bua Ji");
  const [lateWarmth, setLateWarmth] = useState(true);
  const [lateAccessible, setLateAccessible] = useState(true);

  const [busy, setBusy] = useState(false);
  const [loadingLabel, setLoadingLabel] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [infoMsg, setInfoMsg] = useState<string | null>(null);
  const [floorAnimation, setFloorAnimation] = useState<FloorAnimationState | null>(null);

  const triggerFloorAnimation = useCallback(
    (failedZone: "A" | "B" | null, movedDetails: MovedGuestDelta[]) => {
      if (
        typeof window !== "undefined" &&
        window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches
      ) {
        return;
      }
      const next = buildFloorAnimationState(failedZone, movedDetails);
      setFloorAnimation(next);
    },
    []
  );

  useEffect(() => {
    if (!floorAnimation) return;
    const timer = window.setTimeout(() => {
      setFloorAnimation(null);
    }, Math.min(2800, ANIMATION_DURATION_MS));
    return () => window.clearTimeout(timer);
  }, [floorAnimation]);

  const runAction = useCallback(async (label: string, fn: () => Promise<void>) => {
    setBusy(true);
    setLoadingLabel(label);
    setErrorMsg(null);
    setInfoMsg(null);
    try {
      await fn();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Operation failed");
    } finally {
      setBusy(false);
      setLoadingLabel(null);
    }
  }, []);

  useEffect(() => {
    void runAction("Checking solver health...", async () => {
      const h = await api.getHealth(session);
      setHealth(h);
      if (session.isAuthenticated) {
        const s = await api.getState(session);
        setEventState(s);
      } else {
        setEventState(null);
      }
    });
  }, [session, runAction]);

  const handleJudgeDemoLogin = () =>
    runAction("Signing into Judge Demo (synthetic data only)...", async () => {
      const res = await api.loginJudgeDemo();
      storeAuthToken(res.token);
      setSession(sessionFromToken(res.token));
    });

  const handleSignOut = () => {
    clearAuthToken();
    setEventState(null);
    setPendingProposal(null);
    setSession(sessionFromToken(null));
    setInfoMsg("Signed out.");
  };

  const handleSeedDemo = () =>
    runAction("Seeding 400-guest demo wedding (~40% checked in)...", async () => {
      const resp = await api.seedDemoWedding(session, 2026);
      setEventState(resp.state);
      setPendingProposal(null);
      setInfoMsg(
        `Seeded 400 guests across 42 tables (${resp.result.metrics?.locked_guests ?? 0} checked in).`
      );
    });

  const handleGeneratePlan = () =>
    runAction("Generating initial seating plan (CP-SAT Stage 1 + Stage 2)...", async () => {
      const resp = await api.solveInitial(session, eventState?.plan_version);
      setEventState(resp.state);
      setPendingProposal(null);
      if (resp.result.accepted) {
        setInfoMsg(
          `Plan generated (${resp.result.overall_status}) in ${resp.result.total_duration_ms.toFixed(
            0
          )} ms.`
        );
      } else {
        setErrorMsg(
          `Initial solve ${resp.result.overall_status}: existing valid plan preserved.`
        );
      }
    });

  const handleFailHeaterZone = () =>
    runAction(`Marking Heater Zone ${failZone} failed and running repair...`, async () => {
      const resp = await api.failHeaterZone(
        session,
        failZone,
        eventState?.plan_version
      );
      setEventState(resp.state);
      setPendingProposal(null);
      if (resp.result.accepted) {
        triggerFloorAnimation(failZone, resp.result.moved_details || []);
        setInfoMsg(
          `Heater Zone ${failZone} failed → Repair ${resp.result.overall_status}: ${
            resp.result.metrics?.moved_guests ?? 0
          } moved, ${resp.result.flagged_locked_warmth_guests.length} locked cold warmth flagged.`
        );
      } else {
        setErrorMsg(
          `Repair ${resp.result.overall_status}: existing valid plan preserved.`
        );
      }
    });

  const handleLateFamilyDryRun = (e: React.FormEvent) => {
    e.preventDefault();
    const names = lateNames
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    if (!names.length) return;
    const input: LateFamilyInput = {
      family_id: lateFamilyId.trim() || "FAM-LATE",
      guest_names: names,
      needs_warmth: lateWarmth,
      needs_accessible_seat: lateAccessible,
      preferred_zone: lateWarmth ? "B" : "any",
    };
    void runAction("Running Cost-of-a-Yes dry run (no DB write)...", async () => {
      const preview = await api.costOfYesDryRun(session, input);
      setPendingProposal({ input, preview });
      setInfoMsg(
        preview.fits
          ? `Dry run: ${input.family_id} fits (${preview.existing_guests_moved} existing guests moved). Review and Approve or Reject.`
          : `Dry run INFEASIBLE: ${input.family_id} does not fit (${preview.blocking_constraints.join("; ")}).`
      );
    });
  };

  const handleApproveProposal = async () => {
    if (!pendingProposal) return;
    await runAction("Approving proposal and committing new plan version...", async () => {
      const resp = await api.approveProposal(
        session,
        pendingProposal.input,
        eventState?.plan_version
      );
      setEventState(resp.state);
      setPendingProposal(null);
      setShowLateForm(false);
      triggerFloorAnimation(null, resp.result.moved_details || []);
      setInfoMsg(
        `Approved ${pendingProposal.input.family_id} → committed Plan v${resp.state.plan_version}.`
      );
    });
  };

  const handleRejectProposal = async () => {
    if (!pendingProposal) return;
    await runAction("Discarding proposed family...", async () => {
      await api.rejectProposal(session, pendingProposal.input.family_id);
      setPendingProposal(null);
      setInfoMsg("Proposal rejected and discarded. Active plan unchanged.");
    });
  };

  const handleUndo = async () => {
    await runAction("Restoring previous plan version (respecting new locks)...", async () => {
      const resp = await api.undoPlan(session, eventState?.plan_version);
      setEventState(resp.state);
      setPendingProposal(null);
      triggerFloorAnimation(null, resp.result.moved_details || []);
      setInfoMsg(
        `Restored v${resp.restored_from_version} → committed v${resp.state.plan_version} (respected ${resp.respected_locked_guest_ids.length} locks).`
      );
    });
  };

  const handleUpdateGuestState = (guestId: string, state: GuestState) =>
    runAction(`Updating ${guestId} to ${state}...`, async () => {
      const next = await api.updateGuestState(
        session,
        guestId,
        state,
        eventState?.plan_version
      );
      setEventState(next);
      setInfoMsg(`Guest ${guestId} marked ${state}.`);
    });

  const handleCancelGuest = (guestId: string) =>
    runAction(`Cancelling ${guestId} (freeing seat, moving nobody)...`, async () => {
      const next = await api.cancelGuest(
        session,
        guestId,
        eventState?.plan_version,
        false
      );
      setEventState(next);
      setInfoMsg(`Guest ${guestId} cancelled; seat freed and nobody moved.`);
    });

  const handleUnlockSingleGuest = (guestId: string, reason: string) =>
    runAction(`Unlocking single guest ${guestId}...`, async () => {
      const next = await api.unlockSingleGuest(
        session,
        guestId,
        reason,
        eventState?.plan_version
      );
      setEventState(next);
      setInfoMsg(`Unlocked ${guestId} → ASSIGNED.`);
    });

  const summary = useMemo(() => {
    if (!eventState) return null;
    const tableMap = new Map(eventState.tables.map((t) => [t.id, t]));
    let active = 0;
    let checkedIn = 0;
    let seated = 0;
    let coldWarmth = 0;
    for (const g of eventState.guests) {
      if (g.state === "CANCELLED") continue;
      active += 1;
      if (g.state === "CHECKED_IN") checkedIn += 1;
      if (g.state === "SEATED") seated += 1;
      if (g.needs_warmth && g.table_id) {
        const tbl = tableMap.get(g.table_id);
        const warm =
          tbl && tbl.heater_zone !== "none" && eventState.heater_zones_working[tbl.heater_zone];
        if (!warm) coldWarmth += 1;
      }
    }
    const locked = checkedIn + seated;
    const pctLocked = active > 0 ? Math.round((locked / active) * 100) : 0;
    return { active, locked, pctLocked, coldWarmth };
  }, [eventState]);

  const selectedTable = eventState?.tables.find((t) => t.id === selectedTableId);
  const infeasibleSolve =
    eventState?.last_solve && !eventState.last_solve.accepted ? eventState.last_solve : null;

  return (
    <div className="app-shell">
      <header className="top-banner">
        <div>
          <div className="track-pill">Shaadi Seating Solver • Synthetic Data Only</div>
          <h1>ATITHI-SATKAAR (अतिथि-सत्कार)</h1>
          <p className="subtitle">
            When the plan breaks, fix the problem, not the entire plan.
          </p>
        </div>

        <div className="header-right">
          {health && (
            <span className="health-pill" title="Backend GET /health OR-Tools check">
              ✓ API {health.status} • OR-Tools {health.ortools.status} ({health.ortools.solve_ms} ms)
            </span>
          )}

          {session.isAuthenticated ? (
            <button type="button" className="btn-gold-outline" onClick={handleSignOut}>
              {session.isJudgeDemo ? "Judge Demo (Synthetic)" : `Owner: ${session.ownerId.slice(0, 12)}`} • Sign Out
            </button>
          ) : (
            <div className="button-row-tight">
              {isCognitoConfigured() && (
                <a className="btn-gold" href={buildCognitoLoginUrl()}>
                  Sign in with Cognito
                </a>
              )}
              <button
                type="button"
                className="btn-gold-outline"
                disabled={busy}
                onClick={handleJudgeDemoLogin}
              >
                Judge Demo Login (Synthetic)
              </button>
            </div>
          )}
        </div>
      </header>

      {!session.isAuthenticated && (
        <section className="card">
          <h2>Sign In Required</h2>
          <p className="muted">
            API endpoints require an authenticated Cognito JWT or Judge Demo token. Each event
            is strictly scoped to the verified token&apos;s <code>owner_id</code>.
          </p>
          <div className="button-row-tight">
            {isCognitoConfigured() && (
              <a className="btn-gold" href={buildCognitoLoginUrl()}>
                Sign in with Cognito
              </a>
            )}
            <button
              type="button"
              className="btn-burgundy"
              disabled={busy}
              onClick={handleJudgeDemoLogin}
            >
              Continue with Judge Demo Login (Synthetic Data Only)
            </button>
          </div>
        </section>
      )}

      {session.isAuthenticated && (
        <>
          <section className="card action-toolbar" aria-label="Primary Controls">
            <div className="button-row-tight">
              <button
                type="button"
                className="btn-gold"
                disabled={busy}
                onClick={handleSeedDemo}
              >
                Seed Demo (~40% Checked In)
              </button>
              <button
                type="button"
                className="btn-burgundy"
                disabled={busy}
                onClick={handleGeneratePlan}
              >
                Generate plan
              </button>

              <div className="inline-group">
                <select
                  aria-label="Select heater zone to fail"
                  value={failZone}
                  disabled={busy}
                  onChange={(e) => setFailZone(e.target.value as "A" | "B")}
                >
                  <option value="A">Heater Zone A</option>
                  <option value="B">Heater Zone B</option>
                </select>
                <button
                  type="button"
                  className="btn-burgundy-outline"
                  disabled={busy || !eventState?.has_valid_plan}
                  onClick={handleFailHeaterZone}
                >
                  ❄ Fail heater zone
                </button>
              </div>

              <button
                type="button"
                className="btn-secondary"
                disabled={busy || !eventState?.has_valid_plan}
                onClick={() => setShowLateForm((v) => !v)}
              >
                + Late family
              </button>
            </div>

            {loadingLabel && (
              <div className="loading-pill" role="status" aria-live="polite">
                ⏳ {loadingLabel}
              </div>
            )}
          </section>

          {showLateForm && (
            <form className="card late-form" onSubmit={handleLateFamilyDryRun}>
              <strong>Late Family Dry Run (Cost of a Yes):</strong>
              <input
                type="text"
                value={lateFamilyId}
                onChange={(e) => setLateFamilyId(e.target.value)}
                placeholder="Family ID"
                aria-label="Late family ID"
              />
              <input
                type="text"
                value={lateNames}
                onChange={(e) => setLateNames(e.target.value)}
                placeholder="Comma-separated names"
                aria-label="Late guest names"
              />
              <label className="checkbox-inline">
                <input
                  type="checkbox"
                  checked={lateWarmth}
                  onChange={(e) => setLateWarmth(e.target.checked)}
                />
                Needs warmth
              </label>
              <label className="checkbox-inline">
                <input
                  type="checkbox"
                  checked={lateAccessible}
                  onChange={(e) => setLateAccessible(e.target.checked)}
                />
                Accessible seat
              </label>
              <button type="submit" className="btn-burgundy" disabled={busy}>
                Preview Impact (Dry Run)
              </button>
            </form>
          )}
        </>
      )}

      {errorMsg && (
        <div className="banner-error" role="alert">
          <strong>⚠ Error:</strong> {errorMsg}
        </div>
      )}

      {infoMsg && (
        <div className="banner-info" role="status">
          <strong>✓</strong> {infoMsg}
        </div>
      )}

      {infeasibleSolve && (
        <div className="alert-infeasible" role="alert">
          <strong>
            ⚠ Solver {infeasibleSolve.overall_status} — Active plan v{eventState?.plan_version} was
            preserved:
          </strong>{" "}
          {infeasibleSolve.diagnostics.join(" | ")}
        </div>
      )}

      {session.isAuthenticated && eventState && summary && (
        <main className="main-content">
          <section className="kpi-grid">
            <div className="kpi-card">
              <span className="kpi-label">Occupancy</span>
              <strong className="kpi-value">
                {summary.active} / {eventState.tables.length * 10}
              </strong>
              <span className="muted">42 tables × 10 seats</span>
            </div>
            <div className="kpi-card">
              <span className="kpi-label">Locked (Checked-In / Seated)</span>
              <strong className="kpi-value">
                🔒 {summary.locked} ({summary.pctLocked}%)
              </strong>
              <span className="muted">Single-guest unlock only</span>
            </div>
            <div className="kpi-card">
              <span className="kpi-label">Warmth Guests in Cold</span>
              <strong className={`kpi-value ${summary.coldWarmth > 0 ? "text-burgundy" : ""}`}>
                {summary.coldWarmth > 0 ? `⚠ ${summary.coldWarmth}` : "🔥 0"}
              </strong>
              <span className="muted">
                Zone A: {eventState.heater_zones_working.A ? "WARM" : "COLD"} • Zone B:{" "}
                {eventState.heater_zones_working.B ? "WARM" : "COLD"}
              </span>
            </div>
            <div className="kpi-card">
              <span className="kpi-label">Plan Version &amp; Solver</span>
              <strong className="kpi-value">
                v{eventState.plan_version}{" "}
                {eventState.last_solve ? `(${eventState.last_solve.overall_status})` : ""}
              </strong>
              <span className="muted">
                {eventState.last_solve
                  ? `${eventState.last_solve.total_duration_ms.toFixed(0)} ms / 20000 ms`
                  : "Not solved yet"}
              </span>
            </div>
          </section>

          <BeforeAfterPanel
            pendingProposal={pendingProposal}
            lastSolve={eventState.last_solve}
            tables={eventState.tables}
            heaterZonesWorking={eventState.heater_zones_working}
            placementReasons={eventState.placement_reasons || {}}
            planVersion={eventState.plan_version}
            activeGuestCount={summary.active}
            busy={busy}
            onApprove={handleApproveProposal}
            onReject={handleRejectProposal}
            onUndo={handleUndo}
          />

          <section className="workspace-split">
            <FloorMap
              tables={eventState.tables}
              guests={eventState.guests}
              heaterZonesWorking={eventState.heater_zones_working}
              selectedTableId={selectedTableId}
              floorAnimation={floorAnimation}
              onSkipAnimation={() => setFloorAnimation(null)}
              onSelectTable={setSelectedTableId}
            />
            <TableInspector
              table={selectedTable}
              guests={eventState.guests}
              placementReasons={eventState.placement_reasons || {}}
              heaterZonesWorking={eventState.heater_zones_working}
              busy={busy}
              onUpdateGuestState={handleUpdateGuestState}
              onCancelGuest={handleCancelGuest}
              onUnlockSingleGuest={handleUnlockSingleGuest}
            />
          </section>

          <GuestDirectory
            guests={eventState.guests}
            tables={eventState.tables}
            heaterZonesWorking={eventState.heater_zones_working}
            busy={busy}
            onSelectTable={setSelectedTableId}
            onUpdateGuestState={handleUpdateGuestState}
            onCancelGuest={handleCancelGuest}
            onUnlockSingleGuest={handleUnlockSingleGuest}
          />
        </main>
      )}
    </div>
  );
}

export default App;
