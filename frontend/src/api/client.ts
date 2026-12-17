import type {
  CostOfYesResponse,
  EventState,
  GuestState,
  HealthResponse,
  LateFamilyInput,
  SolveResponse,
  UndoPlanResponse,
} from "../types/domain";
import type { AuthSession } from "../auth/cognito";

const API_BASE = (import.meta.env.VITE_API_BASE_URL || "").replace(/\/$/, "");

function newIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return crypto.randomUUID();
  }
  return `req-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

function buildHeaders(session: AuthSession, idempotencyKey?: string): HeadersInit {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };
  if (session.token) {
    headers["Authorization"] = `Bearer ${session.token}`;
  }
  if (idempotencyKey) {
    headers["Idempotency-Key"] = idempotencyKey;
  }
  return headers;
}

async function requestJson<T>(
  path: string,
  session: AuthSession,
  options: RequestInit = {},
  idempotencyKey?: string
): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers: {
      ...buildHeaders(session, idempotencyKey),
      ...(options.headers || {}),
    },
  });
  if (!resp.ok) {
    let detail = `Request failed (${resp.status})`;
    try {
      const errBody = (await resp.json()) as { detail?: string };
      if (errBody?.detail) detail = errBody.detail;
    } catch {
      // ignore non-json error body
    }
    throw new Error(detail);
  }
  return (await resp.json()) as T;
}

export const api = {
  getHealth(session: AuthSession): Promise<HealthResponse> {
    return requestJson<HealthResponse>("/health", session);
  },
  async loginJudgeDemo(): Promise<{ token: string; synthetic_only: boolean }> {
    const resp = await fetch(`${API_BASE}/api/auth/judge-demo`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
    });
    if (!resp.ok) {
      throw new Error(`Judge demo sign-in failed (${resp.status})`);
    }
    return (await resp.json()) as { token: string; synthetic_only: boolean };
  },
  getState(session: AuthSession): Promise<EventState> {
    return requestJson<EventState>("/api/state", session);
  },
  seedDemoWedding(session: AuthSession, seed = 2026): Promise<SolveResponse> {
    return requestJson<SolveResponse>(
      `/api/demo/seed?seed=${seed}`,
      session,
      { method: "POST" },
      newIdempotencyKey()
    );
  },
  solveInitial(
    session: AuthSession,
    expectedVersion?: number
  ): Promise<SolveResponse> {
    return requestJson<SolveResponse>(
      "/api/solve/initial",
      session,
      {
        method: "POST",
        body: JSON.stringify({ expected_version: expectedVersion ?? null }),
      },
      newIdempotencyKey()
    );
  },
  failHeaterZone(
    session: AuthSession,
    zone: "A" | "B",
    expectedVersion?: number
  ): Promise<SolveResponse> {
    return requestJson<SolveResponse>(
      "/api/events/heater-failure",
      session,
      {
        method: "POST",
        body: JSON.stringify({ zone, expected_version: expectedVersion ?? null }),
      },
      newIdempotencyKey()
    );
  },
  costOfYesDryRun(
    session: AuthSession,
    proposal: LateFamilyInput
  ): Promise<CostOfYesResponse> {
    return requestJson<CostOfYesResponse>("/api/proposals/cost-of-yes", session, {
      method: "POST",
      body: JSON.stringify(proposal),
    });
  },
  approveProposal(
    session: AuthSession,
    proposal: LateFamilyInput,
    expectedVersion?: number
  ): Promise<SolveResponse> {
    return requestJson<SolveResponse>(
      "/api/proposals/approve",
      session,
      {
        method: "POST",
        body: JSON.stringify({
          proposal,
          expected_version: expectedVersion ?? null,
        }),
      },
      newIdempotencyKey()
    );
  },
  rejectProposal(
    session: AuthSession,
    familyId: string,
    reason = "Rejected proposal"
  ): Promise<{ rejected: boolean; plan_updated: boolean }> {
    return requestJson<{ rejected: boolean; plan_updated: boolean }>(
      "/api/proposals/reject",
      session,
      {
        method: "POST",
        body: JSON.stringify({ family_id: familyId, reason }),
      }
    );
  },
  undoPlan(
    session: AuthSession,
    expectedVersion?: number
  ): Promise<UndoPlanResponse> {
    return requestJson<UndoPlanResponse>(
      "/api/plans/undo",
      session,
      {
        method: "POST",
        body: JSON.stringify({ expected_version: expectedVersion ?? null }),
      },
      newIdempotencyKey()
    );
  },
  updateGuestState(
    session: AuthSession,
    guestId: string,
    state: GuestState,
    expectedVersion?: number
  ): Promise<EventState> {
    return requestJson<EventState>(`/api/guests/${guestId}/state`, session, {
      method: "PATCH",
      body: JSON.stringify({
        state,
        expected_version: expectedVersion ?? null,
      }),
    });
  },
  cancelGuest(
    session: AuthSession,
    guestId: string,
    expectedVersion?: number,
    runRepair = false
  ): Promise<EventState> {
    return requestJson<EventState>(
      `/api/guests/${guestId}/cancel`,
      session,
      {
        method: "POST",
        body: JSON.stringify({
          run_repair: runRepair,
          expected_version: expectedVersion ?? null,
        }),
      },
      newIdempotencyKey()
    );
  },
  unlockSingleGuest(
    session: AuthSession,
    guestId: string,
    reason: string,
    expectedVersion?: number
  ): Promise<EventState> {
    return requestJson<EventState>(`/api/guests/${guestId}/unlock`, session, {
      method: "POST",
      body: JSON.stringify({
        reason,
        expected_version: expectedVersion ?? null,
      }),
    });
  },
};
