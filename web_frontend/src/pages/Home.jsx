import { useState } from "react";
import { fetchDetections, fetchLatestSensors } from "../api.js";
import { usePolling } from "../hooks.js";
import { useMissingImages } from "../missingImages.js";
import { STAT_SENSORS, readSensor } from "../sensors.js";
import { fmtDateTime, fmtNum, fmtPercent, timeAgo, toDate } from "../format.js";
import StatCard from "../components/StatCard.jsx";
import DetectionImage from "../components/DetectionImage.jsx";
import Lightbox from "../components/Lightbox.jsx";
import Notice from "../components/Notice.jsx";

export default function Home() {
  const sensors = usePolling(() => fetchLatestSensors(), 5000);
  const detections = usePolling(() => fetchDetections({ hours: 0, limit: 5000 }), 5000);
  const [lightbox, setLightbox] = useState(null);

  const isMissing = useMissingImages();

  const list = (detections.data?.detections ?? []).filter((d) => !isMissing(d));
  const latest = list[0];
  const visitorsTotal = list.filter((d) => d.detected).length;
  const dayAgo = Date.now() - 24 * 3600 * 1000;
  const visitorsToday = list.filter((d) => d.detected && (toDate(d.time)?.getTime() ?? 0) >= dayAgo).length;

  return (
    <section className="pane pane--home">
      <header className="hero reveal in-view">
        <svg viewBox="0 0 400 220" preserveAspectRatio="xMidYMid slice" className="hero-svg" aria-hidden="true">
          <defs>
            <linearGradient id="sky" x1="0" x2="0" y1="0" y2="1">
              <stop offset="0%" stopColor="#eaf5ff" />
              <stop offset="100%" stopColor="#dff2ff" />
            </linearGradient>
          </defs>
          <rect x="0" y="0" width="400" height="220" fill="url(#sky)" />
          <circle cx="340" cy="40" r="60" fill="#F8C440" />
          <g fill="#fff" opacity="0.9">
            <ellipse cx="70" cy="60" rx="40" ry="18" />
            <ellipse cx="110" cy="70" rx="50" ry="22" />
            <ellipse cx="160" cy="60" rx="35" ry="16" />
          </g>
        </svg>
        <div className="hero-copy">
          <h1>
            Welcome
            <br />
            to Smart Home
          </h1>
        </div>
      </header>

      <div className="grid-2">
        {STAT_SENSORS.map((cfg) => {
          const { value, time } = readSensor(sensors.data, cfg);
          const fields = sensors.data?.sensors?.[cfg.measurement]?.fields;
          const status = cfg.status && fields ? cfg.status(fields) : null;
          return (
            <StatCard
              key={cfg.id}
              status={status}
              icon={cfg.icon}
              iconText={cfg.iconText}
              label={cfg.label}
              value={value}
              unit={cfg.unit}
              decimals={cfg.decimals}
              time={time}
              hint={sensors.error ? "Backend unreachable" : "Waiting for sensor…"}
            />
          );
        })}
        <StatCard
          iconText="👤"
          label="People in view"
          value={latest ? latest.person_count ?? 0 : null}
          decimals={0}
          time={latest?.time}
          hint={detections.error ? "Backend unreachable" : "No camera data yet"}
        />
        <StatCard
          iconText="👥"
          label="Visitors (all history)"
          value={detections.data ? visitorsTotal : null}
          decimals={0}
          hint={detections.error ? "Backend unreachable" : detections.data ? `${visitorsToday} in the last 24 h` : "Loading…"}
        />
      </div>

      <h2 className="section-title">Latest camera capture</h2>
      {latest ? (
        <article className="card live-card">
          <DetectionImage detection={latest} tall onOpen={setLightbox} />
          <div className="live-meta">
            <div className="live-head">
              <span className={`badge ${latest.detected ? "badge--alert" : "badge--ok"}`}>
                {latest.detected ? "Person detected" : "No person"}
              </span>
              <span className="muted">{timeAgo(toDate(latest.time))}</span>
            </div>
            <dl className="meta-grid">
              <div><dt>Time</dt><dd>{fmtDateTime(toDate(latest.time))}</dd></div>
              <div><dt>People</dt><dd>{latest.person_count ?? "—"}</dd></div>
              <div><dt>Confidence</dt><dd>{fmtPercent(latest.confidence)}</dd></div>
              <div><dt>FPS</dt><dd>{fmtNum(latest.fps, 1)}</dd></div>
              <div><dt>Inference</dt><dd>{latest.inference_ms != null ? `${fmtNum(latest.inference_ms, 0)} ms` : "—"}</dd></div>
              <div><dt>Event ID</dt><dd className="mono">{latest.event_id ?? "—"}</dd></div>
            </dl>
            <a className="link" href="#/visitors">View all visitors →</a>
          </div>
        </article>
      ) : (
        <Notice error={detections.error}>
          {detections.loading ? "Loading camera data…" : "No detections from the Raspberry Pi yet."}
        </Notice>
      )}

      <figure className="svg-stage">
        <img className="svg-flat" alt="" src="/Resource/SmartHome.svg" />
      </figure>

      <Lightbox src={lightbox} onClose={() => setLightbox(null)} />
    </section>
  );
}
