import { fmtNum, timeAgo, toDate } from "../format.js";

/**
 * Numeric card (value + unit), or a status card when `status` is given:
 *   status = { text: "Safe", tone: "ok" | "warn" | "danger" | "muted", detail: "No gas detected" }
 */
export default function StatCard({ icon, iconText, label, value, unit, decimals, time, hint, status }) {
  const hasValue = status ? true : value !== null && value !== undefined;
  const updated = time ? `Updated ${timeAgo(toDate(time))}` : hint;
  return (
    <article className={`card stat hover-float${status ? ` stat--${status.tone}` : ""}`}>
      {icon ? (
        <img className="icon" alt="" src={icon} />
      ) : (
        <span className="icon icon--text" aria-hidden="true">{iconText}</span>
      )}
      <div className="stat-info">
        <p className="label">{label}</p>
        {status ? (
          <>
            <p className="value value--text">{status.text}</p>
            <p className="stat-detail">{status.detail}</p>
          </>
        ) : (
          <p className="value">
            {hasValue ? fmtNum(value, decimals) : "—"}
            {hasValue && unit && <span className="unit">{unit}</span>}
          </p>
        )}
        <p className="stat-sub">{hasValue ? updated : hint ?? "Waiting for sensor…"}</p>
      </div>
    </article>
  );
}
