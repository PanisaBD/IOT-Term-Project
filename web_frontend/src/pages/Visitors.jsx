import { useState } from "react";
import { useMissingImages } from "../missingImages.js";
import { fetchDetections } from "../api.js";
import { usePolling } from "../hooks.js";
import { fmtDate, fmtNum, fmtPercent, fmtTime, localDateKey, toDate } from "../format.js";
import DetectionImage from "../components/DetectionImage.jsx";
import Lightbox from "../components/Lightbox.jsx";
import Notice from "../components/Notice.jsx";
import ShowMore from "../components/ShowMore.jsx";

// hours: 0 = all history stored in InfluxDB
const RANGES = [
  { hours: 0, label: "All history" },
  { hours: 24, label: "Last 24 hours" },
  { hours: 72, label: "Last 3 days" },
  { hours: 168, label: "Last 7 days" },
  { hours: 720, label: "Last 30 days" },
];

// AWS Rekognition result for one image (known resident / unknown, labels, age, emotion)
function CloudAnalysis({ analysis, pending, time }) {
  if (!analysis) {
    // Results normally arrive within ~30 s; older images were never analysed
    const age = Date.now() - (toDate(time)?.getTime() ?? 0);
    if (!pending) return null;
    return (
      <p className="cloud-line muted">
        {age < 120000 ? "☁️ Cloud analysis pending…" : "☁️ Not analysed in the cloud"}
      </p>
    );
  }
  const who = analysis.known_person
    ? `✅ ${analysis.person_name} (${fmtNum(analysis.match_similarity, 0)}%)`
    : analysis.face_count > 0
      ? "⚠️ Unknown visitor"
      : "No face visible";
  const age = analysis.age_low != null ? `age ${analysis.age_low}–${analysis.age_high}` : null;
  const extra = [age, analysis.emotion].filter(Boolean).join(" · ");
  return (
    <div className="cloud-line">
      <p>
        <span className={`badge ${analysis.known_person ? "badge--ok" : "badge--alert"}`}>☁️ {who}</span>
        {extra && <span className="muted"> {extra}</span>}
      </p>
      {analysis.labels && <p className="muted cloud-labels">{analysis.labels.split(",").join(" · ")}</p>}
    </div>
  );
}

const toMinutes = (hhmm) => {
  const [h, m] = hhmm.split(":").map(Number);
  return h * 60 + m;
};

export default function Visitors() {
  const [hours, setHours] = useState(0);
  const [date, setDate] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [onlyPeople, setOnlyPeople] = useState(true);
  const [showFilters, setShowFilters] = useState(false);
  const [lightbox, setLightbox] = useState(null);

  const detections = usePolling(() => fetchDetections({ hours, limit: 5000 }), 10000, [hours]);
  const isMissing = useMissingImages();

  const visible = (detections.data?.detections ?? []).filter((d) => !isMissing(d));

  const filtered = (() => {
    return visible.filter((d) => {
      if (onlyPeople && !d.detected) return false;
      const dt = toDate(d.time);
      if (!dt) return false;
      if (date && localDateKey(dt) !== date) return false;
      const mins = dt.getHours() * 60 + dt.getMinutes();
      if (from && mins < toMinutes(from)) return false;
      if (to && mins > toMinutes(to)) return false;
      return true;
    });
  })();

  const hasFilters = date || from || to;

  return (
    <section className="pane">
      <div className="page-head">
        <h1 className="page-title">Visitors Detected</h1>
        <p className="muted">Monitor and filter human detections from the Raspberry Pi camera</p>
      </div>

      <button type="button" className="filter-toggle" onClick={() => setShowFilters((v) => !v)}>
        ⚙︎ {showFilters ? "Hide filters" : "Show filters"}
      </button>

      <div className={`filters${showFilters ? " is-open" : ""}`}>
        <label className="field">
          <span>Range</span>
          <select value={hours} onChange={(e) => setHours(Number(e.target.value))}>
            {RANGES.map((r) => (
              <option key={r.hours} value={r.hours}>{r.label}</option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>📅 Date</span>
          <input type="date" value={date} onChange={(e) => setDate(e.target.value)} />
        </label>
        <div className="field">
          <span>🕒 Time range</span>
          <div className="field-row">
            <input type="time" aria-label="From" value={from} onChange={(e) => setFrom(e.target.value)} />
            <input type="time" aria-label="To" value={to} onChange={(e) => setTo(e.target.value)} />
          </div>
        </div>
        <label className="check">
          <input type="checkbox" checked={onlyPeople} onChange={(e) => setOnlyPeople(e.target.checked)} />
          Only frames with people
        </label>
        {hasFilters && (
          <button
            type="button"
            className="clear-btn"
            onClick={() => {
              setDate("");
              setFrom("");
              setTo("");
            }}
          >
            ✕ Clear all filters
          </button>
        )}
      </div>

      {detections.data && (
        <p className="result-count muted">
          Showing {filtered.length} of {visible.length} records
        </p>
      )}

      {filtered.length > 0 ? (
        <div className="visit-list">
          <ShowMore
            // reset the paging whenever the range or a filter changes
            key={`${hours}|${date}|${from}|${to}|${onlyPeople}`}
            items={filtered}
            step={24}
            render={(d) => {
            const dt = toDate(d.time);
            return (
              <article key={`${d.event_id ?? ""}-${d.time}`} className="card visit-card hover-float">
                <header className="visit-header">
                  <div>
                    <p className="visit-date">{fmtDate(dt)}</p>
                    <p className="visit-time">{fmtTime(dt)}</p>
                  </div>
                  <span className={`badge ${d.detected ? "badge--alert" : "badge--ok"}`}>
                    {d.detected ? `👤 ${d.person_count ?? 1}` : "Empty"}
                  </span>
                </header>
                <DetectionImage detection={d} onOpen={setLightbox} />
                <dl className="meta-row">
                  <div><dt>Confidence</dt><dd>{fmtPercent(d.confidence)}</dd></div>
                  <div><dt>FPS</dt><dd>{fmtNum(d.fps, 1)}</dd></div>
                  <div><dt>Inference</dt><dd>{d.inference_ms != null ? `${fmtNum(d.inference_ms, 0)} ms` : "—"}</dd></div>
                </dl>
                <CloudAnalysis analysis={d.cloud_analysis} pending={d.detected} time={d.time} />
              </article>
            );
            }}
          />
        </div>
      ) : (
        <Notice error={detections.error}>
          {detections.loading ? "Loading detections…" : "No detection events found for the selected filters."}
        </Notice>
      )}

      <Lightbox src={lightbox} onClose={() => setLightbox(null)} />
    </section>
  );
}
