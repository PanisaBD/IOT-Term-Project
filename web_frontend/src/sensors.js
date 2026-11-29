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

// MQ-9 thresholds - keep in sync with GAS_ALERT_VOLTAGE / GAS_CLEAR_VOLTAGE in the ESP32 sketch
const GAS_ALERT_V = 1.2;
const GAS_RISING_V = 0.9;

/** Turns the raw MQ-9 reading into something a resident understands. */
function gasStatus(fields) {
  const v = fields.gas_voltage;
  if (v === undefined || v === null) return null;
  const reading = `Sensor ${Number(v).toFixed(2)} V`;
  if (fields.gas_warmed_up === false) {
    return { text: "Starting…", tone: "muted", detail: "Sensor warming up (~3 min)" };
  }
  if (isOn(fields.gasDanger)) {
    return { text: "DANGER", tone: "danger", detail: `Gas / CO detected — open windows, leave the room · ${reading}` };
  }
  if (v >= GAS_RISING_V) {
    const pct = Math.round(Math.min(100, (v / GAS_ALERT_V) * 100));
    return { text: "Rising", tone: "warn", detail: `Gas level at ${pct}% of the alarm limit · ${reading}` };
  }
  return { text: "Safe", tone: "ok", detail: `Air is clean, no gas detected · ${reading}` };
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
    fields: ["gas_voltage"],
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

/** Boolean / 0-1 danger flags shown as alerts on the Notifications page. */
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
