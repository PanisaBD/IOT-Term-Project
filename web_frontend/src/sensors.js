// ===========================================================
// SENSOR CONFIGURATION
// -----------------------------------------------------------
// Data comes from GET /api/sensors/latest, which returns the
// latest fields of each InfluxDB measurement written by
// mqtt_to_influx.py (iot/sensors/environment, iot/sensors/motion).
//
// To show a new sensor: add an entry below. `fields` lists the
// payload keys to look for (first one found wins), so it works
// whatever the Pi / ESP32 names the field.
// ===========================================================

/**
 * Turns the MQ-9 reading into something a resident understands.
 * The ESP32 decides gas from the module's digital output (DO) only,
 * so the card follows gasDanger; the analog voltage is not used.
 */
function gasStatus(fields) {
  if (fields.gasDanger === undefined || fields.gasDanger === null) return null;
  if (fields.gas_warmed_up === false) {
    return { text: "Starting…", tone: "muted", detail: "Gas sensor warming up (~1 min)" };
  }
  if (isOn(fields.gasDanger)) {
    return { text: "DANGER", tone: "danger", detail: "Gas / CO detected — open windows, leave the room" };
  }
  return { text: "Safe", tone: "ok", detail: "Air is clean, no gas detected" };
}

/** Numeric readings shown as stat cards on the Home page. */
export const STAT_SENSORS = [
  {
    id: "temperature",
    label: "Temperature",
    unit: "°C",
    icon: "/Resource/tempreture.svg",
    measurement: "environment",
    fields: ["temperature", "temp"],
    decimals: 1,
  },
  {
    id: "humidity",
    label: "Humidity",
    unit: "%",
    icon: "/Resource/humidity.svg",
    measurement: "environment",
    fields: ["humidity", "hum"],
    decimals: 0,
  },
  {
    id: "gas",
    label: "Gas / CO level",
    iconText: "💨",
    measurement: "environment",
    fields: ["gasDanger"],
    status: gasStatus,
  },
  {
    id: "distance",
    label: "Door distance",
    unit: "cm",
    iconText: "📏",
    measurement: "distance",
    fields: ["distance_cm"],
    decimals: 0,
  },
];

/** Boolean / 0-1 danger flags shown as live alarms on the Activity Log page. */
export const ALERT_SENSORS = [
  {
    id: "fire",
    title: "Fire Alarm",
    icon: "/Resource/fire.svg",
    anim: "anim-flicker",
    measurement: "environment",
    fields: ["fireDanger", "fire_danger", "fire"],
  },
  {
    id: "gas",
    title: "Carbon Monoxide Alarm",
    icon: "/Resource/co.svg",
    anim: "anim-bob",
    measurement: "environment",
    fields: ["gasDanger", "gas_danger", "co", "gas"],
  },
  {
    id: "smoke",
    title: "Smoke Alarm",
    icon: "/Resource/smoke.svg",
    anim: "anim-pulse",
    measurement: "environment",
    fields: ["smokeDanger", "smoke_danger", "smoke"],
  },
];

/** Find the value for a sensor config in the /api/sensors/latest payload. */
export function readSensor(sensorsPayload, config) {
  const entry = sensorsPayload?.sensors?.[config.measurement];
  if (!entry) return { value: null, time: null };
  for (const key of config.fields) {
    if (entry.fields[key] !== undefined && entry.fields[key] !== null) {
      return { value: entry.fields[key], time: entry.time };
    }
  }
  return { value: null, time: entry.time };
}

export const isOn = (v) => v === true || v === 1 || v === "1" || v === "true";
