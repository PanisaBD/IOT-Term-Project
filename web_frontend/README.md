# Smart Home — IoT Frontend

React + Vite dashboard for the FastAPI backend in `../web_backend`.
Styled after the Smart Home site in github.com/PanisaBD/embedded.

## Pages

| Page | Data source | Shows |
|---|---|---|
| **Home** (`#/`) | `/api/sensors/latest`, `/api/detections` | Temperature / humidity cards, people in view, visitors in last 24 h, latest Pi camera capture |
| **Visitors** (`#/visitors`) | `/api/detections` | Detection history with annotated/original Pi images, filters by range, date, and time |
| **Activity Log** (`#/activity`) | `/api/sensors/latest`, `/api/detections`, `/api/alerts`, `/api/access` | Live fire / CO / smoke status, plus one timeline of camera, door-approach and RFID events with type, date, time and sort filters |

The nav bar status pill polls `/api/health`. The pages poll every 5–10 seconds.

## Run

```bash
# 1. Backend (from ../web_backend, with INFLUX_* env vars set)
uvicorn main:app --reload --port 8000

# 2. Frontend
npm install
npm run dev        # http://localhost:5173
```

In development, Vite proxies `/api/*` to `http://127.0.0.1:8000`.
Set `VITE_API_TARGET` in `.env.local` to point the proxy somewhere else.
For a production build served separately from the API, set `VITE_API_BASE=http://<backend-host>:8000`
and add that origin to the backend's CORS list.

## Adding sensors

Sensor data flows like this: MQTT `iot/sensors/environment` or `iot/sensors/motion`, then `mqtt_to_influx.py`,
then InfluxDB, then `GET /api/sensors/latest`.

Edit [src/sensors.js](src/sensors.js):

- `STAT_SENSORS`: numeric cards on the Home page (temperature, humidity, …)
- `ALERT_SENSORS`: 0/1 or boolean danger flags shown as alarms (fire, gas, smoke)

Each entry lists the payload field names to accept, e.g. `fields: ["temperature", "temp"]`.
A sensor on a new MQTT topic also needs to be added to `mqtt_to_influx.py`
and to `SENSOR_MEASUREMENTS` in `web_backend/main.py`.
