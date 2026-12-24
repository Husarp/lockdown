// How long ago something was asked. From OLD_HOURS on it is old: shown in red, and it can be sent again
// (supervisor_requests.py: OLD_REQUEST).
export const OLD_HOURS = 3;

const plural = (n, unit) => `${n} ${unit}${n === 1 ? "" : "s"}`;

/** {text, old}: "now", "5 min ago", "2 hours ago", then "3 hours old", "2 days old". */
export function age(since, now = Date.now()) {
  const minutes = Math.floor((now - new Date(since).getTime()) / 60000);
  if (!(minutes >= 1)) return { text: "now", old: false };
  if (minutes < 60) return { text: `${minutes} min ago`, old: false };
  const hours = Math.floor(minutes / 60);
  if (hours < OLD_HOURS) return { text: `${plural(hours, "hour")} ago`, old: false };
  return { text: hours < 48 ? `${plural(hours, "hour")} old` : `${plural(Math.floor(hours / 24), "day")} old`, old: true };
}

/** The red "3 hours old" label, "" while the request is not old. */
export function oldBadge(since, now) {
  const { text, old } = age(since, now);
  return old ? `<small class="old-badge">${text}</small>` : "";
}
