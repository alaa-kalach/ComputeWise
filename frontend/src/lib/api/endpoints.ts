// Typed calls, one per contract operation. Add new ones here, not inline in pages.

import { api, apiText } from "./client";
import type {
  AccessRequest,
  ActivityItem,
  ActivityView,
  GpuOption,
  Group,
  GroupBudget,
  IssuedKey,
  KeySummary,
  Me,
  Notification,
  Pod,
  PodDetail,
  PodLaunch,
  Provider,
  BudgetPolicy,
  Money,
  Escalation,
  EscalationStatus,
  EmailSettings,
  ProposalReport,
  UnsubscribeResult,
  WeeklyEmailKind,
  WeeklyReport,
  WeeklySummary,
  ProfessorBudgetSummary,
  GroupDetail,
  Member,
  MemberBudget,
  MemberStatus,
  BillingReport,
  BudgetSetting,
  Professor,
  ProfessorAdded,
  SyncResult,
  TrendPoint,
  Binding,
  Credential,
  Grant,
  OwnerType,
  SyncStatus,
  AnalystAnswer,
  PlatformDepartment,
  DepartmentCreated,
  DepartmentAdminAdded,
} from "./types";

const q = (params: Record<string, string | boolean | undefined>) => {
  const s = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined) s.set(k, String(v));
  const str = s.toString();
  return str ? `?${str}` : "";
};

export const getMe = () => api<Me>("GET", "/me");
export const listGroups = () => api<Group[]>("GET", "/groups");
/** A5: a professor creates a team (names are unique among his teams), or renames one. */
export const createGroup = (name: string) => api<Group>("POST", "/groups", { name });
export const renameGroup = (group_id: string, name: string) => api<Group>("PATCH", `/groups/${group_id}`, { name });
/** Delete (archive) a team: refused while it has keys or pods that can spend. Its unspent money
 *  goes back to the professor; its past spend stays in the reports. */
export const deleteGroup = (group_id: string) => api<void>("DELETE", `/groups/${group_id}`);

export const listAccessRequests = (params: { status?: string; group_id?: string } = {}) =>
  api<AccessRequest[]>("GET", `/access-requests${q(params)}`);
export const requestAccess = (group_id: string, provider: Provider, justification?: string) =>
  api<AccessRequest>("POST", "/access-requests", { group_id, provider, justification });

export const listGpus = (group_id: string) => api<GpuOption[]>("GET", `/runpod/gpus${q({ group_id })}`);
export const listPods = (params: { group_id?: string; include_terminated?: boolean } = {}) =>
  api<Pod[]>("GET", `/pods${q(params)}`);
export const getPod = (id: string) => api<PodDetail>("GET", `/pods/${id}`);
export const launchPod = (body: PodLaunch) => api<Pod>("POST", "/pods", body);
export const stopPod = (id: string) => api<Pod>("POST", `/pods/${id}/stop`);
export const startPod = (id: string) => api<Pod>("POST", `/pods/${id}/start`);
export const terminatePod = (id: string) => api<void>("DELETE", `/pods/${id}`);

/** The key is in this response ONLY. */
export const getMyKey = (group_id: string) => api<IssuedKey>("POST", "/keys", { group_id });

export const listNotifications = () => api<Notification[]>("GET", "/notifications");
export const markNotificationRead = (id: string) => api<Notification>("POST", `/notifications/${id}/read`);

// PROPOSED, not in the contract yet (see types.ts).
export const getGroupBudget = (group_id: string) => api<GroupBudget>("GET", `/groups/${group_id}/budget`);
export const listMyKeys = () => api<KeySummary[]>("GET", "/keys");

export const getBudgetSummary = () => api<ProfessorBudgetSummary>("GET", "/budget/summary");
export const setTeamBudget = (group_id: string, policy: BudgetPolicy) =>
  api<GroupBudget>("PUT", `/groups/${group_id}/budget-policy`, policy);
export const topUpTeam = (group_id: string, amount: Money, note: string) =>
  api<GroupBudget>("POST", `/groups/${group_id}/top-ups`, { amount, note });
export const getGroup = (group_id: string) => api<GroupDetail>("GET", `/groups/${group_id}`);
export const addMember = (group_id: string, email: string, name?: string) =>
  api<Member & { new_user: boolean; invited: boolean }>("POST", `/groups/${group_id}/members`, { email, name });
export const setMemberStatus = (group_id: string, user_id: string, status: MemberStatus) =>
  api<Member>("PATCH", `/groups/${group_id}/members/${user_id}`, { status });
export const removeMember = (group_id: string, user_id: string) =>
  api<void>("DELETE", `/groups/${group_id}/members/${user_id}`);

export const listMemberBudgets = (group_id: string) =>
  api<MemberBudget[]>("GET", `/groups/${group_id}/member-budgets`);
export const setMemberLimit = (group_id: string, user_id: string, monthly_amount: Money | null) =>
  api<MemberBudget>("PUT", `/groups/${group_id}/members/${user_id}/budget-policy`, { monthly_amount });
export const approveRequest = (id: string) => api<AccessRequest>("POST", `/access-requests/${id}/approve`);
export const rejectRequest = (id: string, reason?: string) =>
  api<AccessRequest>("POST", `/access-requests/${id}/reject`, { reason });
export const revokeKey = (id: string) => api<void>("POST", `/keys/${id}/revoke`);
export const correctTeam = (group_id: string, amount: Money, note: string) =>
  api<GroupBudget>("POST", `/groups/${group_id}/corrections`, { amount, note });

// Escalations (the agent's proposals that wait for a human).
export const listEscalations = (params: { status?: EscalationStatus } = {}) =>
  api<Escalation[]>("GET", `/escalations${q(params)}`);
export const approveEscalation = (id: string) => api<Escalation>("POST", `/escalations/${id}/approve`);
export const rejectEscalation = (id: string, note?: string) =>
  api<Escalation>("POST", `/escalations/${id}/reject`, { note: note ?? "" });

// The weekly report. Without week_start the server uses the last full week (Monday to Sunday).
export const getWeeklyReport = (week_start?: string) => api<WeeklyReport>("GET", `/reports/weekly${q({ week_start })}`);
// The LLM's summary of the same week. Separate, so the report never waits for the model.
export const getWeeklySummary = (week_start?: string) =>
  api<WeeklySummary>("GET", `/reports/weekly/summary${q({ week_start })}`);

// How the review's proposals were received. days: 30, 90, or all time.
export const getProposalReport = (days?: number) =>
  api<ProposalReport>("GET", `/reports/proposals${q({ days: days ? String(days) : undefined })}`);

// Which weekly emails I get, and the unsubscribe link (no login needed).
export const getEmailSettings = () => api<EmailSettings>("GET", "/me/email-settings");
export const setEmailSetting = (kind: WeeklyEmailKind, on: boolean) =>
  api<EmailSettings>("PUT", "/me/email-settings", { [kind]: on });
export const unsubscribe = (u: string, k: string, s: string) =>
  api<UnsubscribeResult>("POST", "/email/unsubscribe", { u, k, s });

// The latest things that happened: a professor's own teams, or (view "department") the whole
// department, optionally one professor of it.
export const listActivity = (limit = 15, days = 30, view?: ActivityView, professor_id?: string) =>
  api<ActivityItem[]>("GET", `/activity${q({ limit: String(limit), days: String(days), view, professor_id })}`);

// The department dashboard.
export const listProfessors = () => api<Professor[]>("GET", "/professors");
// budget_setting is saved in the same step; left out, he starts as tracking only.
export const addProfessor = (email: string, name: string, budget_setting?: BudgetSetting) =>
  api<ProfessorAdded>("POST", "/professors", { email, name, budget_setting });
export const removeProfessor = (id: string) => api<void>("DELETE", `/professors/${id}`);
export const setProfessorBudget = (id: string, setting: BudgetSetting) =>
  api<Professor>("PUT", `/professors/${id}/budget-setting`, setting);
export const getBillingReport = (period: string) => api<BillingReport>("GET", `/reports/billing${q({ period })}`);
/** The same report as CSV text, for the download button. */
export const getBillingCsv = (period: string) => apiText("GET", `/reports/billing${q({ period, format: "csv" })}`);
export const getSpendTrend = () => api<TrendPoint[]>("GET", "/reports/trend");
/** "Sync now": the department admin runs the usage sync without waiting for the next 5 minutes. */
export const syncNow = () => api<SyncResult>("POST", "/department/sync");
export const getSyncStatus = () => api<SyncStatus>("GET", "/department/sync");

// Provider accounts. The secret goes in once and never comes back.
export const listCredentials = () => api<Credential[]>("GET", "/credentials");
export const addCredential = (owner: OwnerType, provider: Provider, label: string, secret: string) =>
  api<Credential>("POST", "/credentials", { owner, provider, label, secret });
/** Revoke for everyone: grants end, keys issued under it are disabled, its pods are stopped. */
export const revokeCredential = (id: string) => api<void>("DELETE", `/credentials/${id}`);
export const grantCredential = (id: string, professor_id: string, ceiling_usd: Money | null) =>
  api<Grant>("POST", `/credentials/${id}/grants`, { professor_id, ceiling_usd });
export const setGrantCeiling = (id: string, grant_id: string, ceiling_usd: Money | null) =>
  api<Grant>("PATCH", `/credentials/${id}/grants/${grant_id}`, { ceiling_usd });
/** End one professor's grant: same cut-off as revoking, for him only. */
export const revokeGrant = (id: string, grant_id: string) => api<void>("DELETE", `/credentials/${id}/grants/${grant_id}`);
/** Professors: which account their teams use for each platform. */
export const listBindings = () => api<Binding[]>("GET", "/bindings");
/** Switch the account for one platform. Keys and pods already issued stay on the account they came from. */
export const setBinding = (provider: Provider, credential_id: string) =>
  api<Binding>("PUT", `/bindings/${provider}`, { credential_id });

// Ask the analyst a read-only question (professors and the department only).
// history: the last few chat messages, so a follow-up question makes sense.
export const askAnalyst = (question: string, history: { role: "user" | "assistant"; content: string }[] = []) =>
  api<AnalystAnswer>("POST", "/analyst/ask", { question, history });
// ---------------------------------------------------------------- task 30: platform admin
export const listDepartments = () => api<PlatformDepartment[]>("GET", "/platform/departments");
export const createDepartment = (name: string, admin: { email: string; name: string }) =>
  api<DepartmentCreated>("POST", "/platform/departments", { name, admin });
export const addDepartmentAdmin = (department_id: string, email: string, name: string) =>
  api<DepartmentAdminAdded>("POST", `/platform/departments/${department_id}/admins`, { email, name });
/** For an admin still marked Invited: a fresh invite, or a set-your-password link if Supabase
 *  already has his account. 409 if he has signed in, 502 if no email could be sent. */
export const resendAdminInvite = (department_id: string, user_id: string) =>
  api<{ email: string }>("POST", `/platform/departments/${department_id}/admins/${user_id}/invite`);
/** Never the last admin of a department: that is a 409. */
export const removeDepartmentAdmin = (department_id: string, user_id: string) =>
  api<void>("DELETE", `/platform/departments/${department_id}/admins/${user_id}`);
export const renameDepartment = (department_id: string, name: string) =>
  api<PlatformDepartment>("PATCH", `/platform/departments/${department_id}`, { name });
/** Only an empty department (no professors ever, no accounts of its own); anything else is a 409. */
export const deleteDepartment = (department_id: string) =>
  api<void>("DELETE", `/platform/departments/${department_id}`);