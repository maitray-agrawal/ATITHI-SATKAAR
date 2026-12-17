export type GuestState = "ASSIGNED" | "CHECKED_IN" | "SEATED" | "CANCELLED";
export type HeaterZone = "A" | "B" | "none";
export type PreferredZone = "A" | "B" | "any";
export type StageStatus = "OPTIMAL" | "FEASIBLE" | "INFEASIBLE" | "UNKNOWN";
export type SolveMode = "initial" | "repair";

export interface HealthResponse {
  status: string;
  product: string;
  resource_slug: string;
  solver_budget_seconds: number;
  storage_backend: string;
  auth_mode: string;
  ortools: {
    status: string;
    objective: number | null;
    x: number | null;
    solve_ms: number;
  };
}

export interface Guest {
  id: string;
  name: string;
  family_id: string;
  needs_warmth: boolean;
  needs_accessible_seat: boolean;
  incompatible_with: string[];
  preferred_with: string[];
  preferred_zone: PreferredZone;
  state: GuestState;
  table_id: string | null;
  seat_number: number | null;
  block_id: string | null;
}

export interface Table {
  id: string;
  name: string;
  heater_zone: HeaterZone;
  accessible_seat_count: number;
  capacity: number;
}

export interface StageReport {
  stage: string;
  status: StageStatus;
  objective_value: number | null;
  duration_ms: number;
  budget_allocated_ms: number;
}

export interface SolveMetrics {
  total_active_guests: number;
  total_cancelled_guests: number;
  total_blocks: number;
  total_tables: number;
  total_seats: number;
  cold_warmth_guests: number;
  moved_guests: number;
  moved_table_guests: number;
  moved_seat_only_guests: number;
  preference_penalties: number;
  locked_guests: number;
  locked_blocks: number;
}

export interface FlaggedWarmthGuest {
  guest_id: string;
  guest_name: string;
  family_id: string;
  block_id: string;
  state: GuestState;
  table_id: string;
  seat_number: number | null;
  locked_by_guest_ids: string[];
  message: string;
}

export interface MovedGuestDelta {
  guest_id: string;
  guest_name: string;
  family_id: string;
  from_table: string | null;
  from_seat: number | null;
  to_table: string | null;
  to_seat: number | null;
}

export interface SolveResult {
  mode: SolveMode;
  accepted: boolean;
  plan_updated: boolean;
  overall_status: StageStatus;
  total_duration_ms: number;
  budget_seconds: number;
  stages: StageReport[];
  metrics: SolveMetrics | null;
  flagged_locked_warmth_guests: FlaggedWarmthGuest[];
  moved_details: MovedGuestDelta[];
  diagnostics: string[];
}

export interface EventState {
  event_id: string;
  owner_id: string;
  is_synthetic: boolean;
  product_name: string;
  tagline: string;
  track: string;
  heater_zones_working: {
    A: boolean;
    B: boolean;
  };
  tables: Table[];
  guests: Guest[];
  plan_version: number;
  previous_version: number | null;
  has_valid_plan: boolean;
  last_solve: SolveResult | null;
  placement_reasons: Record<string, string[]>;
}

export interface SolveResponse {
  state: EventState;
  result: SolveResult;
}

export interface LateFamilyInput {
  family_id: string;
  guest_names: string[];
  needs_warmth: boolean;
  needs_accessible_seat: boolean;
  preferred_zone?: PreferredZone;
}

export interface CostOfYesResponse {
  dry_run: boolean;
  persisted: boolean;
  fits: boolean;
  overall_status: StageStatus;
  proposed_family_id: string;
  proposed_guest_count: number;
  existing_guests_moved: number;
  existing_guests_stayed: number;
  cold_warmth_before: number;
  cold_warmth_after: number;
  warmth_impact_delta: number;
  blocking_constraints: string[];
  flagged_locked_warmth_guests: FlaggedWarmthGuest[];
  moved_details: MovedGuestDelta[];
  proposed_guests_preview: Guest[];
  stages: StageReport[];
}

export interface UndoPlanResponse {
  state: EventState;
  restored_from_version: number;
  repaired_due_to_locks: boolean;
  respected_locked_guest_ids: string[];
  result: SolveResult;
}
