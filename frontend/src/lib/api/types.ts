// Types from docs/contract/openapi.yaml. Money is always a decimal STRING ("12.5000"), never
// a JS number (D7): format it with lib/money.ts, never parseFloat it for arithmetic you keep.

export type Money = string;
export type Role = "department_admin" | "professor" | "user" | "platform_admin";
export type Provider = "openrouter" | "runpod";
export type MemberStatus = "active" | "suspended";
export type RequestStatus = "pending" | "approved" | "rejected";
export type Cloud = "secure" | "community";
export type PodState = "starting" | "running" | "stopped" | "terminated";

export interface Membership {
  group_id: string;
  group_name: string;
  professor_id: string;
  professor_name: string; // the team's professor, shown next to the team
  status: MemberStatus;
}

export interface Me {
  id: string;
  name: string;
  email: string;
  role: Role; // primary role: the default dashboard
  roles: Role[]; // every role held: show a view switch when there is more than one
  department_ids: string[];
  professor_id: string | null;
  memberships: Membership[];
}

export interface Group {
  id: string;
  name: string;
  professor_id: string;
  created_at: string;
}
export interface Member {
  user_id: string;
  name: string;
  email: string;
  status: MemberStatus;
}

export interface GroupDetail extends Group {
  members: Member[];
}

export interface AccessRequest {
  id: string;
  user_id: string;
  user_name: string;
  group_id: string;
  group_name: string;
  provider: Provider;
  justification: string | null;
  status: RequestStatus;
  reason: string | null;
  decided_by_name: string | null;
  decided_at: string | null;
  created_at: string;
}

export interface GpuOption {
  gpu_type_id: string;
  name: string;
  vram_gb: number;
  cloud: Cloud;
  price_per_hour: Money;
  availability: "none" | "low" | "medium" | "high";
  affordable_hours: string | null;
}

export interface PodLaunch {
  group_id: string;
  gpu_type_id: string;
  cloud: Cloud;
  gpu_count?: 1;
  container_disk_gb?: number;
  volume_gb?: number;
  jupyter?: boolean;
}

export interface LaunchRefused {
  detail: string;
  reason: "budget" | "grant_ceiling" | "unavailable" | "no_capacity" | "not_stopped" | "sync_stale"; // sync_stale: no sync run in 15 min
  needed_usd: Money | null;
  remaining_usd: Money | null;
}

export interface Pod {
  id: string;
  external_ref: string;
  user_id: string;
  user_name: string;
  group_id: string;
  gpu_name: string;
  cloud: Cloud;
  price_per_hour: Money;
  storage_per_hour: Money;
  container_disk_gb: number;
  volume_gb: number;
  state: PodState;
  started_at: string | null;
  stopped_by: "owner" | "professor" | "watchdog" | null;
  spent_this_month_usd: Money;
  created_at: string;
}

export interface PodConnection {
  ssh_proxy: string | null;
  ssh_direct: string | null;
  jupyter_url: string | null;
  jupyter_password: string | null; // the pod's owner only
}

export interface PodDetail extends Pod {
  connection: PodConnection | null;
  gpu_util_percent: number | null;
}

export interface IssuedKey {
  resource_id: string;
  key: string; // plaintext, shown ONCE
  limit_usd: Money;
}

export interface Notification {
  id: string;
  group_id: string;
  message: string;
  level: "info" | "warning" | "critical";
  read: boolean;
  created_at: string;
}


export interface Totals {
  funded: Money; // allocations + rollover + adjustments this month
  spent: Money;
  remaining: Money;
}
export interface BudgetPolicy {
  monthly_amount: Money;
  rollover: boolean;
  rollover_cap: Money | null; // null = default, 1 x monthly_amount
}

/** GET /groups/{group_id}/budget */
export interface GroupBudget {
  group_id: string;
  period: string; // "YYYY-MM"
  team: Totals;
  mine: Totals | null;
  my_spent: Money; // what the viewer himself spent in this group this month, limit or not
  available: Money;
  policy: BudgetPolicy | null; // null = no budget set yet
  rolled_over: Money;
  by_provider: { openrouter: Money; runpod: Money };
  funding: { label: string; billable: boolean | null } | null;
}

/** GET /budget/summary */
export interface ProfessorBudgetSummary {
  period: string;
  ceiling: Money | null; // null = tracking only
  monthly_amount: Money | null; // his monthly amount from the department; null = tracking only
  rolled_over: Money; // his own unused money carried in from last month (his teams' is separate)
  allocated: Money;
  unallocated: Money | null; // null = tracking only
  spent: Money;
  last_synced_at: string | null;
  last_sync_run_at: string | null; // the last finished sync run
  sync_stale: boolean; // no run in the last 15 minutes
}

/** GET /groups/{group_id}/member-budgets */
export interface MemberBudget {
  user_id: string;
  spent: Money; // this month, in this group
  limit: Totals | null; // null = shares the team budget, no personal limit
}

/** GET /keys: the caller's OpenRouter keys (never the secret). */
export interface KeySummary {
  id: string;
  group_id: string;
  group_name: string;
  status: "active" | "capped" | "disabled";
  limit_usd: Money | null;
  usage_usd: Money;
  created_at: string;
  user_id: string;
  user_name: string;
}



// ---- Escalations (GET /escalations, contract schema "Escalation") ----
export type EscalationStatus = "pending" | "approved" | "rejected" | "failed";
export type EscalationKind =
  | "propose_pod_stop"
  | "propose_key_disable"
  | "propose_budget_change"
  | "propose_pod_terminate"
  | "escalate_to_department";

export interface Escalation {
  id: string;
  kind: EscalationKind;
  target: string;
  reason: string; // four lines: ISSUE / EVIDENCE / PROPOSED ACTION / IF IGNORED
  recipient_type: "professor" | "department";
  group_id: string | null;
  status: EscalationStatus;
  created_at: string;
  decided_at: string | null;
  note: string | null;
  result: Record<string, unknown> | null;
}


// ---- Weekly report (GET /reports/weekly, contract schema "WeeklyReport") ----
export interface GroupWeek {
  group_id: string | null;
  this_week_usd: Money;
  last_week_usd: Money;
  change_pct: number | null; // percent, e.g. 12.5 means +12.5%; null when last week was zero
}

export interface ProfessorWeek {
  professor_id: string;
  professor_name: string;
  this_week_usd: Money;
  last_week_usd: Money;
  change_pct: number | null;
  billable_usd: Money;
  observed_usd: Money;
  groups: GroupWeek[];
}

/** GET /reports/proposals (task 12): how the review's proposals were received. */
export interface ProposalKindStats {
  kind: string;
  label: string;
  total: number;
  approved: number;
  rejected: number;
  failed: number; // approved, but carrying it out failed: still a yes
  pending: number;
  decided: number;
  approval_rate: number | null; // 0-1
  median_hours_to_decide: number | null;
}

export interface ProposalReport {
  total: number;
  decided: number;
  waiting: number;
  approval_rate: number | null;
  days: number | null;
  kinds: ProposalKindStats[];
  recent_rejections: { kind: string; label: string; decided_at: string; note: string }[];
}

/** GET/PUT /me/email-settings (task 10): true = gets it, false = opted out, null = not his email. */
export type WeeklyEmailKind = "weekly_professor" | "weekly_department";
export type EmailSettings = Partial<Record<WeeklyEmailKind, boolean | null>>;

/** POST /email/unsubscribe: whose email was stopped. */
export interface UnsubscribeResult {
  kind: WeeklyEmailKind;
  name: string;
}

/** GET /reports/weekly/summary: the LLM's short summary of the weekly report (task 7).
 *  null when there is none (its numbers failed the check, the model was down, no spend). */
export interface WeeklySummary {
  week_start: string;
  text: string | null;
  questions: string[]; // for the chat analyst, made by code from the same report
}

export interface WeeklyReport {
  week_start: string; // YYYY-MM-DD, a Monday
  rows: ProfessorWeek[];
  totals: { this_week_usd: Money; last_week_usd: Money; change_pct: number | null };
  escalations: Record<string, number>; // this week's escalations by status
}


// ---- Department dashboard ----

/** How the department funds a professor: a monthly ceiling, or tracking only (D1). */
export interface BudgetSetting {
  mode: "ceiling" | "tracking";
  monthly_amount: Money | null; // null = tracking only
  rollover: boolean;
  rollover_cap: Money | null; // null = default, 1 x monthly_amount (D2)
}

/** GET /professors: the admin sees every current professor of his department. */
export interface Professor {
  id: string;
  user_id: string;
  name: string;
  email: string;
  department_id: string;
  budget_setting: BudgetSetting;
  group_count: number;
}

/** POST /professors. invited = a new account was created and a sign-in invite was sent. */
export interface ProfessorAdded extends Professor {
  invited: boolean;
}

/** One professor's spend in a month. billable = department credentials (charged back),
 *  observed = his own credentials (monitored only), unassigned = funding source unknown. */
export interface BillingRow {
  professor_id: string; // "TOTAL" on the totals row
  professor_name: string;
  billable: Money;
  observed: Money;
  unassigned: Money;
  total: Money;
  openrouter: Money;
  runpod: Money;
}

/** GET /reports/billing?period=YYYY-MM */
export interface BillingReport {
  period: string;
  rows: BillingRow[];
  totals: BillingRow;
}

/** GET /reports/trend: one row per month, oldest first. */
export interface TrendPoint {
  period: string;
  billable: Money;
  observed: Money;
  unassigned: Money;
  total: Money;
}

/** POST /department/sync ("Sync now"). */
export interface SyncResult {
  resources_polled: number;
  spend_entries: number;
  skipped: boolean; // another sync was still running
  errors: number; // credentials a provider did not answer for
}

// ---- Credentials (A3 backend, C6 screen): provider accounts and the department's grants ----
export type OwnerType = "department" | "professor";

/** A department account lent to one professor, optionally capped in USD. */
export interface Grant {
  id: string;
  credential_id: string;
  professor_id: string;
  professor_name: string;
  ceiling_usd: Money | null; // a MONTHLY limit on this account; null = no ceiling
  spent_this_month_usd?: Money; // what his teams spent through this account this month
  status: "active" | "revoked";
}

/** GET /credentials. The secret itself is never sent, to anyone. */
export interface Credential {
  id: string;
  owner_type: OwnerType;
  owner_id: string;
  provider: Provider;
  label: string;
  status: "active" | "revoked";
  created_at: string;
  grants: Grant[];
  /** The last balance the hourly check read: department admin only, null until the provider answered. */
  balance_usd?: string | null;
  balance_prepaid?: boolean | null;
  balance_checked_at?: string | null;
}

/** GET /bindings: which account a professor's teams use for each platform (his own, or a
 *  department account granted to him). New keys and pods come from it. */
export interface Binding {
  provider: Provider;
  credential_id: string;
  credential_label: string;
  is_department: boolean; // true = the department pays and bills him for it
}

/** GET /department/sync */
export interface SyncStatus {
  last_synced_at: string | null;
  last_sync_run_at: string | null; // the last finished sync run
  sync_stale: boolean; // no run in the last 15 minutes
}

// Ask the analyst: read-only questions to the budget analyst.
export interface AnalystAnswer {
  answer: string;
  tools_used: string[];
  stopped: "done" | "max_steps";
}
// ---- Recent activity on the professor dashboard (GET /activity) ----
export type ActivityView = "professor" | "department";

export interface ActivityItem {
  id: string;
  at: string; // ISO time
  text: string; // one plain sentence with who and how much, e.g. "Topped up the team by $20.00: demo week"
  group_id: string | null;
  team_name: string | null;
  professor_name?: string | null; // whose team or grant it was about (the department view shows it)
  by: string; // a person's name, or "the system"
}

// ---------------------------------------------------------------- task 30: the platform admin
export interface DepartmentAdminPerson {
  user_id: string;
  name: string;
  email: string;
  signed_in: boolean; // false until he first signs in (the invite is still open)
}

export interface PlatformDepartment {
  id: string;
  name: string;
  created_at: string;
  admins: DepartmentAdminPerson[];
  professor_count: number;
  /** True while the department is empty (no professors ever, no accounts of its own), so it can be deleted. */
  deletable: boolean;
}

export interface DepartmentCreated extends PlatformDepartment {
  invited: boolean;
}

export interface DepartmentAdminAdded extends DepartmentAdminPerson {
  invited: boolean;
}
