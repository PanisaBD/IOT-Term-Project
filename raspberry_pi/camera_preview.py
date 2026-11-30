"""
Live camera view for testing (run ON THE RASPBERRY PI).

Streams the camera as video to a web page, so it works over SSH without a
monitor on the Pi. Uses the same size, rotation and anti-blur settings as
security_monitor.py, so what you see is what YOLO sees.

Stop the monitor first (it holds the camera):   ./start_pi.sh stop

Usage:
    python camera_preview.py                 # then open http://<pi-ip>:8080 on the PC / phone
    python camera_preview.py --yolo          # also draw YOLO person boxes (slower)
    python camera_preview.py --rotate none   # try other rotations: left | right | 180 | none
Ctrl+C to stop.
"""

import argparse
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import cv2
from libcamera import controls
from picamera2 import Picamera2

PREVIEW_SIZE = (640, 480)   # same as security_monitor.py
MAX_FRAME_US = 33333
ROTATIONS = {
    "left": cv2.ROTATE_90_COUNTERCLOCKWISE,   # what security_monitor.py uses
    "right": cv2.ROTATE_90_CLOCKWISE,
    "180": cv2.ROTATE_180,
    "none": None,
}

PAGE = """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Pi camera</title>
<style>body{margin:0;background:#111;color:#ddd;font:14px sans-serif;text-align:center}
img{max-width:100%;max-height:92vh;margin-top:8px}</style></head>
<body><div>Pi camera live view - rotation: ROT</div><img src="/stream.mjpg"></body></html>"""

latest_jpeg = None
frame_ready = threading.Condition()


def camera_loop(rotation, use_yolo: bool) -> None:
    global latest_jpeg
    picam2 = Picamera2()
    picam2.configure(picam2.create_preview_configuration(
        main={"size": PREVIEW_SIZE, "format": "RGB888"},
        controls={
            "FrameDurationLimits": (MAX_FRAME_US, MAX_FRAME_US),
            "AeExposureMode": controls.AeExposureModeEnum.Short,
            "AfMode": controls.AfModeEnum.Continuous,
            "AfSpeed": controls.AfSpeedEnum.Fast,
        },
    ))
    picam2.start()

    model = None
    if use_yolo:
        from ultralytics import YOLO
        model = YOLO("yolo26n.pt")

    fps, last = 0.0, time.perf_counter()
    try:
        while True:
            frame = picam2.capture_array()   # BGR (OpenCV order)
            if rotation is not None:
                frame = cv2.rotate(frame, rotation)

            people = 0
            if model is not None:
                result = model.predict(frame, imgsz=416, conf=0.35, classes=[0],
                                       device="cpu", verbose=False)[0]
                for box in result.boxes:
                    people += 1
                    x1, y1, x2, y2 = map(int, box.xyxy[0].tolist())
                    cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 255, 0), 2)
                    cv2.putText(frame, f"person {float(box.conf[0]):.2f}", (x1, max(y1 - 8, 18)),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)

            now = time.perf_counter()
            fps = 0.9 * fps + 0.1 * (1 / max(now - last, 1e-6))
            last = now
            label = f"{fps:.1f} FPS" + (f" | people: {people}" if model is not None else "")
            cv2.putText(frame, label, (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 0), 4)
            cv2.putText(frame, label, (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)

            ok, jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
            if ok:
                with frame_ready:
                    latest_jpeg = jpeg.tobytes()
                    frame_ready.notify_all()
    finally:
        picam2.stop()
        picam2.close()


class Handler(BaseHTTPRequestHandler):
    rotation_name = "left"

    def do_GET(self):
        if self.path == "/":
            body = PAGE.replace("ROT", self.rotation_name).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/stream.mjpg":
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            try:
                while True:
                    with frame_ready:
                        frame_ready.wait(timeout=2)
                        jpeg = latest_jpeg
                    if jpeg is None:
                        continue
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\n")
                    self.wfile.write(f"Content-Length: {len(jpeg)}\r\n\r\n".encode())
                    self.wfile.write(jpeg + b"\r\n")
            except (BrokenPipeError, ConnectionResetError):
                pass   # browser tab closed
        else:
            self.send_error(404)

    def log_message(self, *args):
        pass   # keep the terminal quiet


def local_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return "<pi-ip>"


def main() -> None:
    parser = argparse.ArgumentParser(description="Live camera view in the browser")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--rotate", choices=ROTATIONS.keys(), default="left")
    parser.add_argument("--yolo", action="store_true", help="draw YOLO person boxes")
    args = parser.parse_args()

    Handler.rotation_name = args.rotate
    threading.Thread(target=camera_loop, args=(ROTATIONS[args.rotate], args.yolo),
                     daemon=True).start()

    server = ThreadingHTTPServer(("0.0.0.0", args.port), Handler)
    print(f"Live view: http://{local_ip()}:{args.port}   (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
