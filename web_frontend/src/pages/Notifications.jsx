import { fetchAccess, fetchAlerts, fetchDetections, fetchLatestSensors } from "../api.js";
import { usePolling } from "../hooks.js";
import { useMissingImages } from "../missingImages.js";
import { ALERT_SENSORS, isOn, readSensor } from "../sensors.js";
import { fmtDateTime, fmtPercent, toDate } from "../format.js";
import Notice from "../components/Notice.jsx";

export default function Notifications() {
  const sensors = usePolling(() => fetchLatestSensors(), 5000);
  const detections = usePolling(() => fetchDetections({ hours: 24, limit: 50 }), 10000);
  const alerts = usePolling(() => fetchAlerts({ hours: 24, limit: 50 }), 3000);
  const approachList = alerts.data?.alerts ?? [];
  const access = usePolling(() => fetchAccess({ hours: 24, limit: 30 }), 3000);
  const scans = access.data?.scans ?? [];

  // Live danger alerts (fire / gas / smoke) from the latest sensor readings
  const active = ALERT_SENSORS.map((cfg) => ({ cfg, ...readSensor(sensors.data, cfg) })).filter((a) =>
    isOn(a.value)
  );
  const anyAlarmSensor = ALERT_SENSORS.some((cfg) => readSensor(sensors.data, cfg).value !== null);

  // Person-detection notifications from the camera
  const isMissing = useMissingImages();
  const people = (detections.data?.detections ?? []).filter((d) => d.detected && !isMissing(d));

  return (
    <section className="pane pane--notifications">
      <h1 className="pane-title">Notifications</h1>

      <h2 className="section-title">Safety alarms</h2>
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

      <h2 className="section-title">Approach alerts — last 24 hours</h2>
      <div className="notif-list">
        {approachList.map((a, i) => {
          const recent = i === 0 && Date.now() - (toDate(a.time)?.getTime() ?? 0) < 60000;
          return (
            <article
              key={`${a.event_id ?? ""}-${a.time}`}
              className={`card notif hover-float${recent ? " notif--danger" : ""}`}
            >
              <span className="icon icon--text" aria-hidden="true">🚶</span>
              <div>
                <p className="notif-title">
                  {a.person_detected ? "Person approaching the door" : "Object approaching the door"}
                </p>
                <p className="notif-sub">
                  {fmtDateTime(toDate(a.time))} · {Math.round(a.start_distance_cm ?? 0)} → {Math.round(a.distance_cm ?? 0)} cm
                  {" · "}{Math.round(a.speed_cm_s ?? 0)} cm/s
                </p>
              </div>
            </article>
          );
        })}
        {approachList.length === 0 && (
          <Notice error={alerts.error}>
            {alerts.loading ? "Loading…" : "Nothing approached the door in the last 24 hours."}
          </Notice>
        )}
      </div>

      <h2 className="section-title">Door access (RFID) — last 24 hours</h2>
      <div className="notif-list">
        {scans.map((s) => (
          <article
            key={`${s.uid}-${s.time}`}
            className={`card notif hover-float${s.granted ? "" : " notif--danger"}`}
          >
            <span className="icon icon--text" aria-hidden="true">{s.granted ? "🔓" : "⛔"}</span>
            <div>
              <p className="notif-title">
                {s.granted
                  ? `${s.name && s.name !== "unknown" ? s.name : "A resident"} came home — door unlocked`
                  : "Unknown card tried at the front door"}
              </p>
              <p className="notif-sub">
                {fmtDateTime(toDate(s.time))} · card <span className="mono">{s.uid}</span>
              </p>
            </div>
          </article>
        ))}
        {scans.length === 0 && (
          <Notice error={access.error}>
            {access.loading ? "Loading…" : "No card scans in the last 24 hours."}
          </Notice>
        )}
      </div>

      <h2 className="section-title">Camera — last 24 hours</h2>
      <div className="notif-list">
        {people.map((d) => (
          <a key={`${d.event_id ?? ""}-${d.time}`} href="#/visitors" className="card notif notif-link hover-float">
            <span className="icon icon--text" aria-hidden="true">👤</span>
            <div>
              <p className="notif-title">
                {d.person_count > 1 ? `${d.person_count} people detected` : "Person detected"}
              </p>
              <p className="notif-sub">
                {fmtDateTime(toDate(d.time))} · confidence {fmtPercent(d.confidence)}
              </p>
            </div>
          </a>
        ))}
        {people.length === 0 && (
          <Notice error={detections.error}>
            {detections.loading ? "Loading…" : "No one was detected in the last 24 hours."}
          </Notice>
        )}
      </div>
    </section>
  );
}
