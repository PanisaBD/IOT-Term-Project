# Smart Home Security & Environment Monitor (IoT Term Project)

2110575 IoT Systems and Digital Solutions 2026/1

An IoT system with three devices:

| Device | Runs | Role |
|---|---|---|
| **ESP32** (sensor node) | `.ino` sketch, uploaded with the **Arduino IDE** | DHT22, MQ-9 gas, RC522 RFID, I2C LCD, servo door lock, fan relay |
| **Raspberry Pi 5** (gateway) | **Python** scripts in `raspberry_pi/` | HC-SR04 ultrasonic, HW-201 IR, Pi Camera + YOLO person detection |
| **PC** (on-premise server) | Python + Node.js, started with `start_pc.ps1` | Mosquitto MQTT broker, InfluxDB, FastAPI backend, React dashboard, AWS S3 + Rekognition |

## Architecture

```
ESP32 ──┐                       ┌─▶ mqtt_to_influx.py ─▶ InfluxDB ─▶ FastAPI ─▶ React dashboard
        ├─ MQTT ─▶ Mosquitto ───┤
Pi 5  ──┘   (PC :1883)          └─▶ (backend also publishes cloud results back to MQTT)

Pi 5 ── HTTP image upload ─▶ FastAPI ─▶ AWS S3 ─▶ AWS Rekognition ─▶ MQTT iot/cloud/rekognition
```

### MQTT topics

| Topic | Publisher | Purpose |
|---|---|---|
| `iot/sensors/environment` | ESP32 | temperature, humidity, gas level, gas alarm (every 5 s) |
| `iot/access/rfid` | ESP32 | every RFID card scan (uid, granted / denied) |
| `iot/actuators/status` | ESP32 | door lock + fan relay state on every change |
| `iot/actuators/door/set` | dashboard / any client → ESP32 | remote `{"action":"unlock"}` / `{"action":"lock"}` |
| `iot/sensors/ir` | Pi | HW-201 object in front of the door |
| `iot/sensors/distance` | Pi | HC-SR04 distance (1 s while active, 10 s idle) |
| `iot/alerts/approach` | Pi | someone walking towards the door |
| `iot/camera/detection` | Pi | YOLO person detection (count, confidence, fps, image names) |
| `iot/cloud/rekognition` | PC backend | AWS Rekognition result (labels, faces, known resident) |

Each topic is stored by `mqtt_to_influx.py` as its own InfluxDB measurement (bucket `IOT`).

## Folder / file guide

```
IOT-Server/
├── README.md                 this file
├── mqtt_to_influx.py         PC: subscribes to iot/#, writes every topic to InfluxDB
├── requirements.txt          PC: Python packages for mqtt_to_influx.py
├── start_pc.ps1 / .bat       PC: starts Mosquitto, Grafana, InfluxDB, bridge, backend, frontend
├── stop_pc.ps1               PC: stops the bridge, backend and frontend
├── test_detection.json       sample MQTT payload for testing
│
├── esp32/smart_home_esp32/   ESP32 - open in the ARDUINO IDE
│   ├── smart_home_esp32.ino  sensor node: DHT22, MQ-9, RC522, LCD, servo, relay, WiFi + MQTT
│   ├── secrets.example.h     template for WiFi + MQTT passwords
│   └── secrets.h             (not in git) your real passwords - copy from secrets.example.h
│
├── raspberry_pi/             Raspberry Pi 5 - Python, runs ON THE PI
│   ├── security_monitor.py   main program: IR + ultrasonic wake the camera, YOLO detection,
│   │                         approach alerts, MQTT publishing
│   ├── camera_detection.py   older camera-only version (no IR / ultrasonic)
│   ├── image_uploader.py     uploads captured photos to the PC backend (with retry queue)
│   ├── collect_test_frames.py  records labelled test frames (person / no_person) for evaluation
│   ├── evaluate_yolo.py      YOLO accuracy, precision, recall, FPS + success / failure examples
│   ├── start_pi.sh           start / stop / status / logs helper (also starts image_server.py,
│   │                         which is on the Pi but not yet in this repo)
│   ├── requirements.txt      Pi Python packages
│   └── pi.env.example        template for pi.env (PC IP, MQTT login, upload API key)
│
├── web_backend/              PC - FastAPI (Python)
│   ├── main.py               REST API: detections, alerts, sensors, RFID access, cloud analysis
│   ├── routes/images.py      image upload (from the Pi) and image serving
│   ├── services/
│   │   ├── image_store.py    images saved on the PC + SQLite index
│   │   ├── image_sync.py     background upload to S3 (retry) + pull missing images from the Pi
│   │   ├── cloud_storage.py  S3 client + presigned URLs
│   │   ├── rekognition.py    AWS Rekognition on each uploaded image -> MQTT
│   │   └── mqtt_publisher.py MQTT client used by the backend
│   ├── register_face.py/.ps1 add residents' faces to the Rekognition collection (faces/ folder)
│   ├── start_backend.ps1     start the backend alone
│   ├── requirements.txt      backend Python packages
│   └── .env.example          template for .env (InfluxDB, MQTT, S3/AWS, API key)
│
└── web_frontend/             PC - React + Vite dashboard
    ├── src/pages/            Home (live sensors), Visitors (history), Notifications (alerts, RFID)
    ├── src/components/       stat cards, images, lightbox
    ├── src/sensors.js        which sensor fields appear on the dashboard
    └── src/api.js            calls to the backend
```

Not in git (see `.gitignore`): `.env`, `pi.env`, `secrets.h`, `faces/` (face photos), `storage/` (camera images), virtual environments, `node_modules`.

## How to run

### 0. One-time setup

**PC (Windows)**

1. Install [Mosquitto](https://mosquitto.org/download/) (as a Windows service, with a username/password),
   [InfluxDB 2](https://portal.influxdata.com/downloads/) (org `yogurt`, bucket `IOT`),
   Python 3.12 and Node.js 20+.
2. Python environments:
   ```powershell
   cd C:\IOT-Server
   python -m venv .venv;  .\.venv\Scripts\pip install -r requirements.txt
   cd web_backend
   python -m venv .venv;  .\.venv\Scripts\pip install -r requirements.txt
   copy .env.example .env      # then fill in the values
   ```
3. Frontend:
   ```powershell
   cd C:\IOT-Server\web_frontend;  npm install
   ```
4. Optional face recognition: put 2-3 photos per person in `faces\<Name>\`, then run
   `web_backend\register_face.ps1`.

**Raspberry Pi 5** (Python runs on the Pi, not on the PC)

```bash
mkdir -p ~/Term_Project/Human_Detection && cd ~/Term_Project/Human_Detection
# copy the files from raspberry_pi/ here
sudo apt install -y python3-picamera2 python3-lgpio
python3 -m venv --system-site-packages .venv
source .venv/bin/activate && pip install -r requirements.txt
cp pi.env.example pi.env && nano pi.env      # PC IP, MQTT login, upload API key
chmod 600 pi.env && chmod +x start_pi.sh
```
Wiring: HW-201 OUT → GPIO17, HC-SR04 Trig → GPIO23, Echo → GPIO24 (through a voltage divider).

**ESP32** (`.ino` runs on the ESP32, uploaded with the Arduino IDE)

1. Arduino IDE → Boards Manager: install **esp32 by Espressif**, select **ESP32 Dev Module**.
2. Library Manager: **PubSubClient**, **ArduinoJson** (v7), **DHT sensor library** + **Adafruit Unified Sensor**,
   **ESP32Servo**, **MFRC522** (GithubCommunity), **LiquidCrystal I2C** (Frank de Brabander).
3. In `esp32/smart_home_esp32/`, copy `secrets.example.h` to `secrets.h` and fill in WiFi (2.4 GHz) and MQTT.
4. Open `smart_home_esp32.ino`, add your card UID to `AUTHORIZED_UIDS`, click **Upload**
   (hold **BOOT** if it says "Wrong boot mode"). Wiring is listed at the top of the sketch.

### 1. Start (every time, in this order)

1. **PC**
   ```powershell
   C:\IOT-Server\start_pc.ps1
   ```
   Opens windows for the bridge, backend (:8000) and frontend (:5173).
2. **Raspberry Pi**
   ```bash
   cd ~/Term_Project/Human_Detection && ./start_pi.sh        # or: ./start_pi.sh bg
   ```
3. **ESP32**: just power it (USB). It connects to WiFi + MQTT by itself.
   Serial Monitor (115200 baud) commands: `status`, `log`, `unlock`, `lock`, `clear`.

### 2. Open

| What | URL |
|---|---|
| Dashboard | http://localhost:5173 (from a phone: `http://<PC-IP>:5173`) |
| API docs | http://localhost:8000/docs |
| InfluxDB | http://localhost:8086 |
| Grafana | http://localhost:3000 |

### 3. Stop

- PC: `C:\IOT-Server\stop_pc.ps1`
- Pi: `./start_pi.sh stop`

## Troubleshooting

| Problem | Fix |
|---|---|
| Pi stuck at "Waiting for the PC" | backend not running or crashed - check the "Backend :8000" window, PC IP in `pi.env` |
| ESP32 `MQTT: failed, state 5` | wrong MQTT user/password in `secrets.h` |
| ESP32 `MQTT: failed, state -2` | wrong PC IP, or Windows Firewall blocks port 1883 |
| Dashboard values don't change | hard refresh (Ctrl+Shift+R); check `mqtt_to_influx.py` window shows `Saved to InfluxDB` |
| `KeyError: 'INFLUX_TOKEN'` | start the bridge with `start_pc.ps1` (it loads `.env`) |
| MQ-9 barely reacts | MQ-9 VCC must be on **VIN (5 V)**, not 3V3; wait 3 min warm-up |
