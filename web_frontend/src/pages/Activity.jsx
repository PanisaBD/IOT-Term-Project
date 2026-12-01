import { useMemo, useState } from "react";
import { fetchAccess, fetchAlerts, fetchDetections, fetchLatestSensors } from "../api.js";
import { usePolling } from "../hooks.js";
import { useMissingImages } from "../missingImages.js";
import { ALERT_SENSORS, isOn, readSensor } from "../sensors.js";
import { fmtDateTime, fmtPercent, localDateKey, timeAgo, toDate } from "../format.js";
import Notice from "../components/Notice.jsx";
import ShowMore from "../components/ShowMore.jsx";

// ===========================================================
// Activity Log: one timeline of everything the house recorded
// (camera, door approach sensor, RFID door access), with
// type / date / time filters and sort order.
// ===========================================================

const TYPES = [
  { id: "person", icon: "👤", label: "Person detected" },
  { id: "approach", icon: "🚶", label: "Approach" },
  { id: "granted", icon: "🔓", label: "Door unlocked" },
  { id: "denied", icon: "⛔", label: "Access denied" },
];
const ALL_TYPES = TYPES.map((t) => t.id);

const toMinutes = (hhmm) => {
  const [h, m] = hhmm.split(":").map(Number);
  return h * 60 + m;
};

/** Convert the three API lists into one list of { id, type, time, date, title, sub, danger, href }. */
function buildEvents(detections, alerts, scans) {
  const events = [];
  for (const d of detections) {
    events.push({
      id: `p-${d.event_id ?? ""}-${d.time}`,
      type: "person",
      time: d.time,
      title: d.person_count > 1 ? `${d.person_count} people detected by the camera` : "Person detected by the camera",
      sub: `Confidence ${fmtPercent(d.confidence)}`,
      href: "#/visitors",
    });
  }
  for (const a of alerts) {
    events.push({
      id: `a-${a.event_id ?? ""}-${a.time}`,
      type: "approach",
      time: a.time,
      title: a.person_detected ? "Person approaching the door" : "Object approaching the door",
      sub: `${Math.round(a.start_distance_cm ?? 0)} → ${Math.round(a.distance_cm ?? 0)} cm · ${Math.round(a.speed_cm_s ?? 0)} cm/s`,
    });
  }
  for (const s of scans) {
    const known = s.name && s.name !== "unknown";
    events.push({
      id: `r-${s.uid}-${s.time}`,
      type: s.granted ? "granted" : "denied",
      time: s.time,
      title: s.granted
        ? `${known ? s.name : "A resident"} came home — door unlocked`
        : "Unknown card tried at the front door",
      sub: `Card ${s.uid}`,
      danger: !s.granted,
    });
  }
  for (const e of events) e.date = toDate(e.time);
  return events.filter((e) => e.date);
}

export default function Activity() {
  // --- data (all history) ---
  const sensors = usePolling(() => fetchLatestSensors(), 5000);
  const detections = usePolling(() => fetchDetections({ hours: 0, limit: 5000 }), 10000);
  const alerts = usePolling(() => fetchAlerts({ hours: 0, limit: 5000 }), 5000);
  const access = usePolling(() => fetchAccess({ hours: 0, limit: 5000 }), 5000);
  const isMissing = useMissingImages();

  // --- filters ---
  const [types, setTypes] = useState(ALL_TYPES);
  const [fromDate, setFromDate] = useState("");
  const [toDateKey, setToDateKey] = useState("");
  const [fromTime, setFromTime] = useState("");
  const [toTime, setToTime] = useState("");
  const [sort, setSort] = useState("newest");
  const [showFilters, setShowFilters] = useState(false);

  // Live danger alarms (fire / gas / smoke) from the latest sensor readings
  const active = ALERT_SENSORS.map((cfg) => ({ cfg, ...readSensor(sensors.data, cfg) })).filter((a) => isOn(a.value));
  const anyAlarmSensor = ALERT_SENSORS.some((cfg) => readSensor(sensors.data, cfg).value !== null);

  const events = useMemo(
    () =>
      buildEvents(
        (detections.data?.detections ?? []).filter((d) => d.detected && !isMissing(d)),
        alerts.data?.alerts ?? [],
        access.data?.scans ?? []
      ),
    [detections.data, alerts.data, access.data, isMissing]
  );

  // Everything except the type filter, so the chips can show how many of each type match
  const inRange = events.filter((e) => {
    const key = localDateKey(e.date);
    if (fromDate && key < fromDate) return false;
    if (toDateKey && key > toDateKey) return false;
    const mins = e.date.getHours() * 60 + e.date.getMinutes();
    if (fromTime && mins < toMinutes(fromTime)) return false;
    if (toTime && mins > toMinutes(toTime)) return false;
    return true;
  });
  const counts = Object.fromEntries(TYPES.map((t) => [t.id, inRange.filter((e) => e.type === t.id).length]));

  const shown = inRange
    .filter((e) => types.includes(e.type))
    .sort((a, b) => (sort === "newest" ? b.date - a.date : a.date - b.date));

  const toggleType = (id) =>
    setTypes((cur) => (cur.includes(id) ? cur.filter((t) => t !== id) : [...cur, id]));

  const hasFilters = fromDate || toDateKey || fromTime || toTime || types.length !== ALL_TYPES.length || sort !== "newest";
  const clearFilters = () => {
    setTypes(ALL_TYPES);
    setFromDate("");
    setToDateKey("");
    setFromTime("");
    setToTime("");
    setSort("newest");
  };

  const loading = detections.loading || alerts.loading || access.loading;
  const error = detections.error || alerts.error || access.error;
  const newestTime = events.reduce((max, e) => (e.date > max ? e.date : max), null);

  return (
    <section className="pane pane--activity">
      <div className="page-head">
        <h1 className="page-title">Activity Log</h1>
        <p className="muted">Everything that happened at home: camera, door sensor and card access</p>
      </div>

      <h2 className="section-title">Safety status (live)</h2>
      <div className="notif-list">
        {active.map(({ cfg, time }) => (
          <article key={cfg.id} className="card notif notif--danger hover-float">
            <img className={`icon ${cfg.anim}`} alt="" src={cfg.icon} />
            <div>
              <p className="notif-title">{cfg.title}</p>
              <p className="notif-sub">{fmtDateTime(toDate(time) ?? new Date())}</p>
            </div>
          </article>
        ))}
        {active.length === 0 && (
          <Notice error={sensors.error}>
            {anyAlarmSensor ? "✅ No fire or gas danger." : "Fire / gas sensors have not reported yet."}
          </Notice>
        )}
      </div>

      <h2 className="section-title">History</h2>

      <div className="type-chips" role="group" aria-label="Event types">
        {TYPES.map((t) => {
          const on = types.includes(t.id);
          return (
            <button
              key={t.id}
              type="button"
              className={`type-chip type-chip--${t.id}${on ? " is-on" : ""}`}
              aria-pressed={on}
              onClick={() => toggleType(t.id)}
            >
              <span aria-hidden="true">{t.icon}</span> {t.label}
              <span className="type-chip-count">{counts[t.id]}</span>
            </button>
          );
        })}
      </div>

      <button type="button" className="filter-toggle" onClick={() => setShowFilters((v) => !v)}>
        ⚙︎ {showFilters ? "Hide date & sort" : "Date, time & sort"}
      </button>

      <div className={`filters${showFilters ? " is-open" : ""}`}>
        <div className="field">
          <span>📅 Date range</span>
          <div className="field-row">
            <input type="date" aria-label="From date" value={fromDate} max={toDateKey || undefined}
              onChange={(e) => setFromDate(e.target.value)} />
            <input type="date" aria-label="To date" value={toDateKey} min={fromDate || undefined}
              onChange={(e) => setToDateKey(e.target.value)} />
          </div>
        </div>
        <div className="field">
          <span>🕒 Time of day</span>
          <div className="field-row">
            <input type="time" aria-label="From time" value={fromTime} onChange={(e) => setFromTime(e.target.value)} />
            <input type="time" aria-label="To time" value={toTime} onChange={(e) => setToTime(e.target.value)} />
          </div>
        </div>
        <label className="field">
          <span>↕ Sort</span>
          <select value={sort} onChange={(e) => setSort(e.target.value)}>
            <option value="newest">Newest first</option>
            <option value="oldest">Oldest first</option>
          </select>
        </label>
        {hasFilters && (
          <button type="button" className="clear-btn" onClick={clearFilters}>
            ✕ Reset filters
          </button>
        )}
      </div>

      {events.length > 0 && (
        <p className="result-count muted">
          Showing {shown.length} of {events.length} events
          {newestTime && ` · last activity ${timeAgo(newestTime)}`}
        </p>
      )}

      <div className="notif-list">
        <ShowMore
          // start from the top again whenever a filter changes
          key={`${types.join()}|${fromDate}|${toDateKey}|${fromTime}|${toTime}|${sort}`}
          items={shown}
          step={25}
          render={(e) => {
            const type = TYPES.find((t) => t.id === e.type);
            const recent = Date.now() - e.date.getTime() < 60000;
            const Tag = e.href ? "a" : "article";
            return (
              <Tag
                key={e.id}
                href={e.href}
                className={`card notif hover-float${e.href ? " notif-link" : ""}${e.danger || (recent && e.type === "approach") ? " notif--danger" : ""}`}
              >
                <span className="icon icon--text" aria-hidden="true">{type.icon}</span>
                <div>
                  <p className="notif-title">{e.title}</p>
                  <p className="notif-sub">
                    <span className={`type-tag type-tag--${e.type}`}>{type.label}</span>
                    {fmtDateTime(e.date)} · {e.sub}
                  </p>
                </div>
              </Tag>
            );
          }}
        />
        {shown.length === 0 && (
          <Notice error={error}>
            {loading && events.length === 0
              ? "Loading activity…"
              : events.length === 0
                ? "No activity recorded yet."
                : "No events match the selected filters."}
          </Notice>
        )}
      </div>
    </section>
  );
}
