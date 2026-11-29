export const toDate = (iso) => (iso ? new Date(iso) : null);

export const fmtDate = (d) => (d ? d.toLocaleDateString() : "—");

export const fmtTime = (d) =>
  d ? d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "—";

export const fmtDateTime = (d) =>
  d ? `${d.toLocaleDateString()} | ${d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}` : "—";

export const fmtPercent = (v) => (typeof v === "number" ? `${Math.round(v * 100)}%` : "—");

export const fmtNum = (v, decimals = 1) =>
  typeof v === "number" ? v.toFixed(decimals) : v ?? "—";

export function timeAgo(d) {
  if (!d) return "never";
  const s = Math.max(0, Math.round((Date.now() - d.getTime()) / 1000));
  if (s < 60) return `${s}s ago`;
  const m = Math.round(s / 60);
  if (m < 60) return `${m} min ago`;
  const h = Math.round(m / 60);
  if (h < 48) return `${h} h ago`;
  return `${Math.round(h / 24)} days ago`;
}

/** yyyy-mm-dd in local time (matches <input type="date">). */
export const localDateKey = (d) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
