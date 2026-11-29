"""
Front-door security monitor (Raspberry Pi 5)

  1. HW-201 IR sensor watches for an object. The HC-SR04 can also wake the
     system when something is within ULTRASONIC_WAKE_CM.
  2. When woken, the camera runs YOLO. If a person is found, a high-res photo
     is taken and uploaded to the PC (same flow as camera_detection.py).
  3. While awake, the HC-SR04 tracks distance. If it keeps decreasing
     (someone walking towards the door), an approach alert is published.

MQTT topics (all JSON, all stored in InfluxDB by mqtt_to_influx.py on the PC):
  iot/sensors/ir          IR object detected / cleared (on change)
  iot/sensors/distance    distance, speed, approaching flag (1 s awake, 10 s idle)
  iot/camera/detection    person detection + image file names
  iot/alerts/approach     approach alert (distance kept decreasing)

Wiring (physical pins):
  HW-201   VCC -> pin 1 (3.3V!)  GND -> pin 9   OUT -> pin 11 (GPIO17)
  HC-SR04  VCC -> pin 2 (5V)     GND -> - rail -> pin 14
           Trig -> pin 16 (GPIO23)
           Echo -> divider (2 x 220 ohm) -> pin 18 (GPIO24)
  If you kept Trig/Echo on pins 8/10 and disabled the serial port,
  set ULTRASONIC_TRIGGER_PIN = 14 and ULTRASONIC_ECHO_PIN = 15.

Run with ./start_pi.sh (loads pi.env), or:
  set -a; . ./pi.env; set +a; python3 security_monitor.py
"""

import json
import os
import queue
import threading
import time
from collections import deque
from datetime import datetime

import cv2
import numpy as np
import paho.mqtt.client as mqtt
from gpiozero import DigitalInputDevice, DistanceSensor
from libcamera import controls
from picamera2 import Picamera2
from ultralytics import YOLO

from image_uploader import ImageUploader

# ==========================================
# SENSOR CONFIGURATION
# ==========================================

IR_PIN = 17                     # HW-201 OUT (active LOW)
ULTRASONIC_TRIGGER_PIN = 23     # HC-SR04 Trig
ULTRASONIC_ECHO_PIN = 24        # HC-SR04 Echo (through the voltage divider!)
ULTRASONIC_MAX_M = 4.0          # HC-SR04 rated range

SENSOR_RATE_HZ = 10             # how often IR + distance are read

# Wake the camera when the HC-SR04 sees something this close (cm).
# HW-201 only reaches ~30 cm, so this lets the system notice people further
# away. Set to None to wake on the IR sensor only.
ULTRASONIC_WAKE_CM = 150

# Keep the camera running this long after the last trigger / person seen (s)
ACTIVE_HOLD_S = 10

# Approach detection: distance must fall at least APPROACH_MIN_DROP_CM within
# APPROACH_WINDOW_S, at APPROACH_MIN_SPEED_CM_S or faster, ending closer than
# APPROACH_MAX_CM. Walking speed is ~100 cm/s, so 20 cm/s is a gentle limit.
APPROACH_WINDOW_S = 2.0
APPROACH_MIN_SAMPLES = 6
APPROACH_MIN_SPEED_CM_S = 20
APPROACH_MIN_DROP_CM = 30
APPROACH_MAX_CM = 250
ALERT_COOLDOWN_S = 10

DISTANCE_PUBLISH_ACTIVE_S = 1   # distance updates while awake
DISTANCE_PUBLISH_IDLE_S = 10    # heartbeat while idle

# ==========================================
# CAMERA CONFIGURATION
# ==========================================

IMAGE_DIR = "captured_images"
ANNOTATED_DIR = "annotated_images"

PREVIEW_SIZE = (640, 480)
# 2304x1296 is the Camera Module 3's binned mode: faster to switch to, brighter
# in low light (so shorter exposures) and still plenty for Rekognition.
# Full resolution is (4608, 2592), but it is slow to switch to and blurs more indoors.
PHOTO_SIZE = (2304, 1296)
JPEG_QUALITY = 90

# Anti motion-blur: the exposure can never be longer than one frame.
# 33333 us = 30 fps = at most 1/30 s exposure (the still mode default allows ~1 s).
# Sharper: 16666 (1/60 s) - photos get darker / noisier in a dim room.
MAX_FRAME_US = 33333

# The camera is mounted sideways: rotate every image 90 degrees to the left
# (counter-clockwise) before YOLO sees it and before it is saved.
# Other options: cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_180, or None for no rotation.
ROTATION = cv2.ROTATE_90_COUNTERCLOCKWISE


def rotate(image):
    return cv2.rotate(image, ROTATION) if ROTATION is not None else image

CONFIDENCE_THRESHOLD = 0.35
CAPTURE_COOLDOWN = 5
MODEL_SIZE = 416

DELETE_AFTER_UPLOAD = False

os.makedirs(IMAGE_DIR, exist_ok=True)
os.makedirs(ANNOTATED_DIR, exist_ok=True)

# ==========================================
# SERVER CONFIGURATION (PC)
# ==========================================

SERVER_HOST = os.environ.get("SERVER_HOST", "10.65.173.155")

MQTT_HOST = SERVER_HOST
MQTT_PORT = 1883
MQTT_USERNAME = os.environ["MQTT_USER"]
MQTT_PASSWORD = os.environ["MQTT_PASSWORD"]

TOPIC_IR = "iot/sensors/ir"
TOPIC_DISTANCE = "iot/sensors/distance"
TOPIC_DETECTION = "iot/camera/detection"
TOPIC_ALERT = "iot/alerts/approach"

IMAGE_SERVER_URL = os.environ.get("IMAGE_SERVER_URL", f"http://{SERVER_HOST}:8000")
IMAGE_UPLOAD_API_KEY = os.environ["IMAGE_UPLOAD_API_KEY"]


def now_iso() -> str:
    return datetime.now().astimezone().isoformat()


# ==========================================
# MQTT CLIENT
# ==========================================

mqtt_connected = threading.Event()


def on_connect(client, userdata, flags, reason_code, properties):
    if reason_code == 0:
        mqtt_connected.set()
        print("MQTT connected!")
    else:
        print(f"MQTT connection refused: {reason_code}")


def on_disconnect(client, userdata, flags, reason_code, properties):
    mqtt_connected.clear()
    print(f"MQTT disconnected ({reason_code}); reconnecting in background...")


mqtt_client = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2)
mqtt_client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)
mqtt_client.on_connect = on_connect
mqtt_client.on_disconnect = on_disconnect
mqtt_client.reconnect_delay_set(min_delay=1, max_delay=30)

print(f"Connecting to MQTT broker {MQTT_HOST}:{MQTT_PORT}...")
mqtt_client.connect_async(MQTT_HOST, MQTT_PORT, 60)
mqtt_client.loop_start()

if not mqtt_connected.wait(timeout=10):
    print("WARNING: MQTT broker not reachable yet - will keep retrying.")


def publish(topic: str, payload: dict, qos: int = 1) -> None:
    """Never blocks: paho queues QoS 1 messages and resends after reconnect."""
    try:
        mqtt_client.publish(topic, json.dumps(payload), qos=qos)
    except Exception as error:
        print(f"MQTT publish to {topic} failed: {error}")


# ==========================================
# SHARED STATE (sensor thread <-> camera loop)
# ==========================================

class State:
    def __init__(self):
        self._lock = threading.Lock()
        self.active_until = 0.0
        self.wake_reason = ""
        self.distance_cm = None
        self.last_person_time = 0.0
        self.last_person_count = 0

    def wake(self, reason: str) -> None:
        with self._lock:
            if time.time() >= self.active_until:
                self.wake_reason = reason
            self.active_until = time.time() + ACTIVE_HOLD_S

    def is_active(self) -> bool:
        with self._lock:
            return time.time() < self.active_until

    def person_seen(self, count: int) -> None:
        with self._lock:
            self.last_person_time = time.time()
            self.last_person_count = count
            self.active_until = time.time() + ACTIVE_HOLD_S

    def recent_person(self, within_s: float = ACTIVE_HOLD_S) -> int:
        """Number of people seen within the last `within_s` seconds (0 = none)."""
        with self._lock:
            if time.time() - self.last_person_time <= within_s:
                return self.last_person_count
            return 0


state = State()
stop_event = threading.Event()


# ==========================================
# SENSOR THREAD: HW-201 + HC-SR04
# ==========================================

def approach_speed(history) -> float | None:
    """Least-squares slope of distance over time, in cm/s (negative = closer)."""
    if len(history) < APPROACH_MIN_SAMPLES:
        return None
    times = np.array([t for t, _ in history])
    dists = np.array([d for _, d in history])
    if times[-1] - times[0] < APPROACH_WINDOW_S * 0.5:
        return None
    slope, _ = np.polyfit(times - times[0], dists, 1)
    return float(slope)


def sensor_loop():
    ir = DigitalInputDevice(IR_PIN, pull_up=None, active_state=False)
    ultrasonic = DistanceSensor(
        echo=ULTRASONIC_ECHO_PIN,
        trigger=ULTRASONIC_TRIGGER_PIN,
        max_distance=ULTRASONIC_MAX_M,
        queue_len=3,            # light smoothing, still responsive
    )

    history = deque()
    previous_ir = None
    last_distance_publish = 0.0
    last_alert = 0.0
    period = 1.0 / SENSOR_RATE_HZ
    max_cm = ULTRASONIC_MAX_M * 100

    print("Sensors ready (HW-201 + HC-SR04).")

    try:
        while not stop_event.is_set():
            loop_start = time.time()

            # ---------- read sensors ----------
            ir_object = ir.is_active
            distance_cm = ultrasonic.distance * 100
            in_range = distance_cm < max_cm - 1    # max_distance = nothing in range
            state.distance_cm = distance_cm if in_range else None

            if in_range:
                history.append((loop_start, distance_cm))
            while history and loop_start - history[0][0] > APPROACH_WINDOW_S:
                history.popleft()

            # ---------- IR events ----------
            if ir_object != previous_ir:
                publish(TOPIC_IR, {"object_detected": ir_object, "timestamp": now_iso()})
                if ir_object:
                    print("[IR] Object detected")
                previous_ir = ir_object

            # ---------- wake the camera ----------
            if ir_object:
                state.wake("ir")
            elif ULTRASONIC_WAKE_CM and in_range and distance_cm <= ULTRASONIC_WAKE_CM:
                state.wake("ultrasonic")

            active = state.is_active()

            # ---------- approach detection ----------
            speed = approach_speed(history)
            drop = history[0][1] - history[-1][1] if history else 0.0
            approaching = (
                active
                and speed is not None
                and speed <= -APPROACH_MIN_SPEED_CM_S
                and drop >= APPROACH_MIN_DROP_CM
                and in_range
                and distance_cm <= APPROACH_MAX_CM
            )

            if approaching and loop_start - last_alert >= ALERT_COOLDOWN_S:
                last_alert = loop_start
                people = state.recent_person()
                alert = {
                    "event_id": f"approach_{datetime.now():%Y%m%d_%H%M%S}",
                    "distance_cm": round(distance_cm, 1),
                    "start_distance_cm": round(history[0][1], 1),
                    "speed_cm_s": round(-speed, 1),
                    "ir_object": ir_object,
                    "person_detected": people > 0,
                    "person_count": people,
                    "timestamp": now_iso(),
                }
                publish(TOPIC_ALERT, alert)
                print(f"\n[ALERT] Approaching: {alert['start_distance_cm']} -> "
                      f"{alert['distance_cm']} cm at {alert['speed_cm_s']} cm/s "
                      f"(person: {alert['person_detected']})")

            # ---------- periodic distance ----------
            interval = DISTANCE_PUBLISH_ACTIVE_S if active else DISTANCE_PUBLISH_IDLE_S
            if loop_start - last_distance_publish >= interval:
                last_distance_publish = loop_start
                publish(TOPIC_DISTANCE, {
                    "distance_cm": round(distance_cm, 1),
                    "in_range": in_range,
                    "speed_cm_s": round(-speed, 1) if speed is not None else 0.0,
                    "approaching": bool(approaching),
                    "active": active,
                    "timestamp": now_iso(),
                }, qos=0)

            time.sleep(max(0.0, period - (time.time() - loop_start)))
    finally:
        ir.close()
        ultrasonic.close()


# ==========================================
# IMAGE UPLOAD (Pi -> PC -> cloud)
# ==========================================

uploader = ImageUploader(server_url=IMAGE_SERVER_URL, api_key=IMAGE_UPLOAD_API_KEY)
uploader.start_retry_thread(interval=30)

upload_queue: "queue.Queue[tuple[str, str, str] | None]" = queue.Queue()


def upload_worker():
    while True:
        job = upload_queue.get()
        if job is None:
            break
        event_id, original_path, annotated_path = job
        if uploader.upload(event_id, original_path, annotated_path):
            print(f"Images uploaded to server: {event_id}")
            if DELETE_AFTER_UPLOAD:
                for path in (original_path, annotated_path):
                    try:
                        os.remove(path)
                    except (OSError, TypeError):
                        pass
        else:
            print(f"Upload failed, queued for retry: {event_id}")
        upload_queue.task_done()


upload_thread = threading.Thread(target=upload_worker, name="upload-worker", daemon=True)
upload_thread.start()

# ==========================================
# YOLO + CAMERA
# ==========================================

print("Loading YOLO26n model...")
model = YOLO("yolo26n.pt")
# Warm-up so the first real trigger isn't slowed by model initialisation
model.predict(rotate(np.zeros((PREVIEW_SIZE[1], PREVIEW_SIZE[0], 3), dtype=np.uint8)),
              imgsz=MODEL_SIZE, device="cpu", verbose=False)
print("YOLO model loaded!")

picam2 = Picamera2()

# Same controls for both modes. Without a frame-duration limit, the still mode
# lets auto-exposure use exposures up to ~1 s indoors -> motion blur.
CAMERA_CONTROLS = {
    "FrameDurationLimits": (MAX_FRAME_US, MAX_FRAME_US),   # caps exposure time
    "AeExposureMode": controls.AeExposureModeEnum.Short,   # prefer gain over long exposure
    "AfMode": controls.AfModeEnum.Continuous,
    "AfSpeed": controls.AfSpeedEnum.Fast,
}

# Picamera2 "RGB888" is [B, G, R] = OpenCV / YOLO order
preview_config = picam2.create_preview_configuration(
    main={"size": PREVIEW_SIZE, "format": "RGB888"}, controls=CAMERA_CONTROLS)
still_config = picam2.create_still_configuration(
    main={"size": PHOTO_SIZE, "format": "RGB888"}, controls=CAMERA_CONTROLS)
picam2.options["quality"] = JPEG_QUALITY
picam2.configure(preview_config)
picam2.start()
time.sleep(2)
print("Camera initialized!")

sensor_thread = threading.Thread(target=sensor_loop, name="sensors", daemon=True)
sensor_thread.start()

print("Waiting for the IR / ultrasonic sensor to trigger. Ctrl+C to stop.")

# ==========================================
# MAIN LOOP: camera runs only while awake
# ==========================================

last_capture_time = 0
total_frames = 0
total_inference_time = 0
was_active = False

try:
    while True:
        if not state.is_active():
            if was_active:
                print("[IDLE] No trigger - camera paused.")
                was_active = False
            time.sleep(0.1)
            continue

        if not was_active:
            print(f"\n[WAKE] Triggered by {state.wake_reason} - camera active.")
            was_active = True

        loop_start = time.perf_counter()
        frame = rotate(picam2.capture_array())

        inference_start = time.perf_counter()
        results = model.predict(
            source=frame,
            imgsz=MODEL_SIZE,
            conf=CONFIDENCE_THRESHOLD,
            classes=[0],  # COCO class 0 = person
            device="cpu",
            verbose=False,
        )
        inference_time = time.perf_counter() - inference_start
        total_inference_time += inference_time
        total_frames += 1

        human_count = 0
        max_confidence = 0.0
        for result in results:
            for box in result.boxes:
                confidence = float(box.conf[0])
                max_confidence = max(max_confidence, confidence)
                human_count += 1
                x1, y1, x2, y2 = map(int, box.xyxy[0].tolist())
                cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 255, 0), 2)
                cv2.putText(frame, f"Person: {confidence:.2f}", (x1, max(y1 - 10, 20)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)

        human_detected = human_count > 0
        if human_detected:
            state.person_seen(human_count)

        elapsed = time.perf_counter() - loop_start
        fps = 1 / elapsed if elapsed > 0 else 0

        current_time = time.time()
        if human_detected and current_time - last_capture_time >= CAPTURE_COOLDOWN:
            captured_at = datetime.now().astimezone()
            event_id = f"human_{captured_at:%Y%m%d_%H%M%S}"
            filename = f"{event_id}.jpg"
            original_path = os.path.join(IMAGE_DIR, filename)
            annotated_path = os.path.join(ANNOTATED_DIR, filename)

            print(f"\n[HUMAN DETECTED] People: {human_count} - capturing photo...")

            try:
                # Capture the high-res photo as an array so it can be rotated before saving
                photo = rotate(picam2.switch_mode_and_capture_array(still_config))
                if not cv2.imwrite(original_path, photo, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY]):
                    raise RuntimeError("cv2.imwrite failed")
            except Exception as error:
                print(f"High-resolution capture failed: {error}")
                original_path = None

            if not cv2.imwrite(annotated_path, frame, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY]):
                print("Saving annotated image failed")
                annotated_path = None

            distance_now = state.distance_cm
            publish(TOPIC_DETECTION, {
                "event_id": event_id,
                "detected": True,
                "person_count": human_count,
                "confidence": round(max_confidence, 4),
                "fps": round(fps, 2),
                "inference_ms": round(inference_time * 1000, 1),
                "trigger": state.wake_reason,
                "distance_cm": round(distance_now, 1) if distance_now is not None else -1.0,
                "original_image": filename if original_path else "",
                "annotated_image": filename if annotated_path else "",
                "timestamp": captured_at.isoformat(),
            })

            if original_path or annotated_path:
                upload_queue.put((event_id, original_path, annotated_path))

            last_capture_time = time.time()

        status = f"HUMAN DETECTED ({human_count})" if human_detected else "NO HUMAN"
        distance_now = state.distance_cm
        distance_txt = f"{distance_now:.0f} cm" if distance_now is not None else "out of range"
        print(f"[{status}] Distance: {distance_txt} | "
              f"Inference: {inference_time * 1000:.1f} ms | FPS: {fps:.2f}")

except KeyboardInterrupt:
    print("\nStopping...")

finally:
    stop_event.set()
    sensor_thread.join(timeout=2)
    picam2.stop()
    print("Camera released.")

    pending = upload_queue.qsize()
    if pending:
        print(f"Finishing {pending} pending upload(s)...")
    upload_queue.put(None)
    upload_thread.join(timeout=30)

    mqtt_client.loop_stop()
    mqtt_client.disconnect()
    print("MQTT disconnected.")

    if total_frames > 0 and total_inference_time > 0:
        print(f"Total frames processed: {total_frames}")
        print(f"Average inference FPS: {total_frames / total_inference_time:.2f}")
