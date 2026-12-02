import { Notice } from "./ui";

/** The sentence shown when the automatic sync has stopped (backend rule: no run in 15 minutes). */
export function syncStaleText(lastRun: string | null, now: Date = new Date()): string {
  if (!lastRun) return "The automatic sync has not run yet. Spend and budget figures may be out of date.";
  const minutes = Math.max(0, Math.round((now.getTime() - new Date(lastRun).getTime()) / 60_000));
  const ago =
    minutes < 120 ? `${minutes} minutes ago`
    : minutes < 48 * 60 ? `${Math.round(minutes / 60)} hours ago`
    : `${Math.round(minutes / (24 * 60))} days ago`;
  return `The automatic sync last ran ${ago}. Spend and budget figures may be out of date.`;
}

/** Red banner for the department and professor dashboards. Shows nothing while the sync is healthy. */
export function SyncStaleBanner({ stale, lastRun }: { stale: boolean; lastRun: string | null }) {
  if (!stale) return null;
  return (
    <div className="notices">
      <Notice kind="critical">{syncStaleText(lastRun)}</Notice>
    </div>
  );
}
