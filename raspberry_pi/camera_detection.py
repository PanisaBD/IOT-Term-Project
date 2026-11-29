import json
import os
import queue
import threading
import time
from datetime import datetime

import cv2
import paho.mqtt.client as mqtt
from libcamera import controls
from picamera2 import Picamera2
from ultralytics import YOLO

from image_uploader import ImageUploader

# ==========================================
# CONFIGURATION
# ==========================================

IMAGE_DIR = "captured_images"
ANNOTATED_DIR = "annotated_images"

PREVIEW_SIZE = (640, 480)
PHOTO_SIZE = (4608, 2592)
JPEG_QUALITY = 90             # keeps a full-res photo well under the server's 10 MB limit

CONFIDENCE_THRESHOLD = 0.35
CAPTURE_COOLDOWN = 5
MODEL_SIZE = 416

# Delete the JPGs on the Pi once the PC has confirmed the upload.
# The PC keeps a copy and uploads it to AWS S3, so the Pi doesn't fill up.
DELETE_AFTER_UPLOAD = False

os.makedirs(IMAGE_DIR, exist_ok=True)
os.makedirs(ANNOTATED_DIR, exist_ok=True)

# ==========================================
# SERVER CONFIGURATION (PC)
# ==========================================

SERVER_HOST = os.environ.get("SERVER_HOST", "10.65.173.155")

MQTT_HOST = SERVER_HOST
MQTT_PORT = 1883
MQTT_TOPIC = "iot/camera/detection"

MQTT_USERNAME = os.environ["MQTT_USER"]
MQTT_PASSWORD = os.environ["MQTT_PASSWORD"]

# FastAPI image upload: http://<PC>:8000/api/images/upload
IMAGE_SERVER_URL = os.environ.get("IMAGE_SERVER_URL", f"http://{SERVER_HOST}:8000")
IMAGE_UPLOAD_API_KEY = os.environ["IMAGE_UPLOAD_API_KEY"]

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


mqtt_client = mqtt.Client(
    callback_api_version=mqtt.CallbackAPIVersion.VERSION2
)
mqtt_client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)
mqtt_client.on_connect = on_connect
mqtt_client.on_disconnect = on_disconnect
mqtt_client.reconnect_delay_set(min_delay=1, max_delay=30)

print(f"Connecting to MQTT broker {MQTT_HOST}:{MQTT_PORT}...")

# connect_async + loop_start: detection keeps running (and auto-reconnects)
# even if the PC/broker is offline when the Pi boots.
mqtt_client.connect_async(MQTT_HOST, MQTT_PORT, 60)
mqtt_client.loop_start()

if not mqtt_connected.wait(timeout=10):
    print("WARNING: MQTT broker not reachable yet - will keep retrying.")


def publish_detection(payload: dict) -> None:
    """Publish without ever blocking the detection loop for long."""
    try:
        info = mqtt_client.publish(MQTT_TOPIC, json.dumps(payload), qos=1)
        # QoS 1 messages are queued by paho and resent after reconnect,
        # so a timeout here doesn't lose the event.
        info.wait_for_publish(timeout=5)
        print(f"MQTT published: rc={info.rc} delivered={info.is_published()}")
    except Exception as error:
        print(f"MQTT publish failed: {error}")


# ==========================================
# IMAGE UPLOAD (Pi -> PC -> AWS S3)
# ==========================================

uploader = ImageUploader(
    server_url=IMAGE_SERVER_URL,
    api_key=IMAGE_UPLOAD_API_KEY,
)

# Uploads that failed (PC offline, network down) are retried every 30 s
uploader.start_retry_thread(interval=30)

upload_queue: "queue.Queue[tuple[str, str, str] | None]" = queue.Queue()


def upload_worker():
    """Uploads one detection at a time in the background."""
    while True:
        job = upload_queue.get()
        if job is None:
            break

        event_id, original_path, annotated_path = job
        ok = uploader.upload(event_id, original_path, annotated_path)

        if ok:
            print(f"Images uploaded to server: {event_id}")
            if DELETE_AFTER_UPLOAD:
                for path in (original_path, annotated_path):
                    try:
                        os.remove(path)
                    except OSError:
                        pass
        else:
            # Kept on disk and queued by the uploader; retried automatically
            print(f"Upload failed, queued for retry: {event_id}")

        upload_queue.task_done()


upload_thread = threading.Thread(target=upload_worker, name="upload-worker", daemon=True)
upload_thread.start()

# ==========================================
# LOAD YOLO MODEL
# ==========================================

print("Loading YOLO26n model...")

model = YOLO("yolo26n.pt")

print("YOLO model loaded!")

# ==========================================
# INITIALIZE CAMERA
# ==========================================

picam2 = Picamera2()

# Picamera2 "RGB888" is stored as [B, G, R] = OpenCV's native order.
# ("BGR888" is actually [R, G, B], which swaps red/blue in cv2.imwrite
#  and in YOLO, which also expects BGR numpy arrays.)
preview_config = picam2.create_preview_configuration(
    main={
        "size": PREVIEW_SIZE,
        "format": "RGB888"
    }
)

still_config = picam2.create_still_configuration(
    main={
        "size": PHOTO_SIZE,
        "format": "RGB888"
    }
)

picam2.options["quality"] = JPEG_QUALITY

picam2.configure(preview_config)
picam2.start()

# Enable continuous autofocus
picam2.set_controls({
    "AfMode": controls.AfModeEnum.Continuous
})

time.sleep(2)

print("Camera initialized!")
print("Human detection started...")
print("Press Ctrl+C to stop.")

# ==========================================
# DETECTION VARIABLES
# ==========================================

last_capture_time = 0

total_frames = 0
total_inference_time = 0

try:

    while True:

        loop_start = time.perf_counter()

        # ----------------------------------
        # Capture low-resolution frame
        # ----------------------------------

        frame = picam2.capture_array()

        # ----------------------------------
        # YOLO HUMAN DETECTION
        # ----------------------------------

        inference_start = time.perf_counter()

        results = model.predict(
            source=frame,
            imgsz=MODEL_SIZE,
            conf=CONFIDENCE_THRESHOLD,
            classes=[0],  # COCO class 0 = person
            device="cpu",
            verbose=False
        )

        inference_time = time.perf_counter() - inference_start

        total_inference_time += inference_time
        total_frames += 1

        # ----------------------------------
        # PROCESS DETECTION RESULTS
        # ----------------------------------

        human_count = 0
        max_confidence = 0.0

        for result in results:

            for box in result.boxes:

                confidence = float(box.conf[0])
                max_confidence = max(max_confidence, confidence)
                human_count += 1

                x1, y1, x2, y2 = map(
                    int, box.xyxy[0].tolist()
                )

                # Draw bounding box
                cv2.rectangle(
                    frame,
                    (x1, y1),
                    (x2, y2),
                    (0, 255, 0),
                    2
                )

                # Display confidence
                cv2.putText(
                    frame,
                    f"Person: {confidence:.2f}",
                    (x1, max(y1 - 10, 20)),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.6,
                    (0, 255, 0),
                    2
                )

        human_detected = human_count > 0

        # Calculate FPS before publishing MQTT data
        elapsed = time.perf_counter() - loop_start
        fps = 1 / elapsed if elapsed > 0 else 0

        # ----------------------------------
        # CAPTURE HIGH-RESOLUTION PHOTO
        # ----------------------------------

        current_time = time.time()

        if human_detected and (
            current_time - last_capture_time >= CAPTURE_COOLDOWN
        ):

            captured_at = datetime.now().astimezone()
            timestamp = captured_at.strftime("%Y%m%d_%H%M%S")

            event_id = f"human_{timestamp}"
            filename = f"{event_id}.jpg"

            original_path = os.path.join(IMAGE_DIR, filename)
            annotated_path = os.path.join(ANNOTATED_DIR, filename)

            print("\n[HUMAN DETECTED]")
            print(f"People detected: {human_count}")
            print("Capturing high-resolution photo...")

            try:
                # Switch to still mode, capture, then return to preview
                picam2.switch_mode_and_capture_file(
                    still_config,
                    original_path
                )
            except Exception as error:
                print(f"High-resolution capture failed: {error}")
                original_path = None

            # Save annotated detection frame
            if not cv2.imwrite(annotated_path, frame, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY]):
                print("Saving annotated image failed")
                annotated_path = None

            print(f"Original photo: {original_path}")
            print(f"Annotated photo: {annotated_path}")

            # ----------------------------------
            # PUBLISH DETECTION DATA TO MQTT
            # ----------------------------------
            # Only file names are sent - the server matches them with the
            # uploaded images (works in either arrival order).

            payload = {
                "event_id": event_id,
                "detected": True,
                "person_count": human_count,
                "confidence": round(max_confidence, 4),
                "fps": round(fps, 2),
                "inference_ms": round(inference_time * 1000, 1),
                "original_image": filename if original_path else "",
                "annotated_image": filename if annotated_path else "",
                "timestamp": captured_at.isoformat()
            }

            publish_detection(payload)

            # ----------------------------------
            # UPLOAD IMAGES TO SERVER (background)
            # ----------------------------------

            if original_path or annotated_path:
                upload_queue.put((event_id, original_path, annotated_path))

            last_capture_time = time.time()

        # ----------------------------------
        # PERFORMANCE MONITORING
        # ----------------------------------

        status = (
            f"HUMAN DETECTED ({human_count})"
            if human_detected
            else "NO HUMAN"
        )

        print(
            f"[{status}] "
            f"Inference: {inference_time * 1000:.1f} ms | "
            f"FPS: {fps:.2f}"
        )

except KeyboardInterrupt:

    print("\nStopping detection...")

finally:

    picam2.stop()

    print("Camera released.")

    # Give pending uploads a chance to finish (failed ones stay queued on disk)
    pending = upload_queue.qsize()
    if pending:
        print(f"Finishing {pending} pending upload(s)...")
    upload_queue.put(None)
    upload_thread.join(timeout=30)

    mqtt_client.loop_stop()
    mqtt_client.disconnect()

    print("MQTT disconnected.")

    if total_frames > 0:

        average_fps = (
            total_frames / total_inference_time
            if total_inference_time > 0
            else 0
        )

        print(f"Total frames processed: {total_frames}")
        print(f"Average inference FPS: {average_fps:.2f}")
