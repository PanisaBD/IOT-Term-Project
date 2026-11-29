// Base URL of the FastAPI backend.
// Empty in dev (Vite proxies /api). Set VITE_API_BASE for a production build,
// e.g. VITE_API_BASE=http://192.168.1.10:8000
export const API_BASE = (import.meta.env.VITE_API_BASE || "").replace(/\/$/, "");

async function getJson(path) {
  const res = await fetch(`${API_BASE}${path}`);
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = (await res.json()).detail || detail;
    } catch {
      /* not JSON */
    }
    throw new Error(`${res.status}: ${detail}`);
  }
  return res.json();
}

/** GET /api/health */
export const fetchHealth = () => getJson("/api/health");

/**
 * GET /api/detections
 * check_images is off by default: it makes the backend HEAD every image on
 * the Pi, which is slow when polling. Broken images are handled in the UI.
 */
export const fetchDetections = ({ hours = 24, limit = 100, checkImages = false } = {}) =>
  getJson(`/api/detections?hours=${hours}&limit=${limit}&check_images=${checkImages}`);

/** GET /api/alerts — approach alerts from the HC-SR04 */
export const fetchAlerts = ({ hours = 24, limit = 50 } = {}) =>
  getJson(`/api/alerts?hours=${hours}&limit=${limit}`);

/** GET /api/access - RFID card scans from the ESP32 */
export const fetchAccess = ({ hours = 24, limit = 50 } = {}) =>
  getJson(`/api/access?hours=${hours}&limit=${limit}`);

/** GET /api/sensors/latest */
export const fetchLatestSensors = ({ hours = 24 } = {}) =>
  getJson(`/api/sensors/latest?hours=${hours}`);

/**
 * Image URL to load in the browser.
 * Cloud images come back as absolute (presigned / public) URLs and are used as-is;
 * images only stored on the PC come back as "/api/images/..." on this backend.
 */
export const imageSrc = (url) => {
  if (!url) return null;
  return /^https?:\/\//i.test(url) ? url : `${API_BASE}${url}`;
};
