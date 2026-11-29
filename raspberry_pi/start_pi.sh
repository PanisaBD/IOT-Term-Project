#!/usr/bin/env bash
# ==========================================================================
#  Raspberry Pi - start the camera system
#
#  Put this file in ~/Term_Project/Human_Detection/ and run once:
#      chmod +x start_pi.sh
#
#  Usage:
#      ./start_pi.sh            start image server (background) + monitor (this terminal)
#      ./start_pi.sh bg         start both in the background (keeps running after SSH closes)
#      ./start_pi.sh stop       stop both
#      ./start_pi.sh status     show what is running
#      ./start_pi.sh logs       follow the detection log (bg mode)
#      ./start_pi.sh check      test connection + API key to the PC
#      ./start_pi.sh sync       re-upload all images still on the Pi
#
#  Settings/secrets: pi.env in this folder (see pi.env.example)
#  Start the PC first (start_pc.ps1).
# ==========================================================================

set -u
cd "$(dirname "$(readlink -f "$0")")"

LOG_DIR="logs"
mkdir -p "$LOG_DIR"

# ---------------------------------------------------------------- settings
if [ -f pi.env ]; then
    set -a
    # shellcheck disable=SC1091
    . ./pi.env
    set +a
fi

for var in MQTT_USER MQTT_PASSWORD IMAGE_UPLOAD_API_KEY; do
    if [ -z "${!var:-}" ]; then
        echo "ERROR: $var is not set. Put it in $(pwd)/pi.env" >&2
        exit 1
    fi
done
export SERVER_HOST="${SERVER_HOST:-10.65.173.155}"
# Main program: security_monitor.py (IR + ultrasonic + camera) or camera_detection.py (camera only)
MAIN_SCRIPT="${MAIN_SCRIPT:-security_monitor.py}"

# ---------------------------------------------------------------- python env
if [ -f .venv/bin/activate ]; then
    # shellcheck disable=SC1091
    source .venv/bin/activate
else
    echo "WARNING: .venv not found - using system python3"
fi
PY="$(command -v python)"
[ -z "$PY" ] && PY="$(command -v python3)"

# ---------------------------------------------------------------- helpers
is_running() { pgrep -f "python.* $1" >/dev/null; }

start_image_server() {
    if is_running image_server.py; then
        echo "[SKIP] image server already running"
    else
        nohup "$PY" -u image_server.py >>"$LOG_DIR/image_server.log" 2>&1 &
        echo "[OK]   image server started (log: $LOG_DIR/image_server.log)"
    fi
}

wait_for_pc() {
    echo "Waiting for the PC at $SERVER_HOST ..."
    for _ in $(seq 1 30); do
        if curl -s -m 3 "http://$SERVER_HOST:8000/api/health" >/dev/null 2>&1; then
            echo "[OK]   PC backend is reachable"
            return 0
        fi
        sleep 2
    done
    echo "[WARN] PC backend not reachable yet - detection will start anyway and retry uploads"
    return 0
}

stop_all() {
    if is_running "$MAIN_SCRIPT"; then
        # SIGINT = Ctrl+C, so the script releases the camera and finishes uploads
        pkill -INT -f "python.* $MAIN_SCRIPT"
        for _ in $(seq 1 35); do is_running "$MAIN_SCRIPT" || break; sleep 1; done
        is_running "$MAIN_SCRIPT" && pkill -9 -f "python.* $MAIN_SCRIPT"
        echo "[OK]   detection stopped"
    else
        echo "[SKIP] detection not running"
    fi
    if is_running image_server.py; then
        pkill -f "python.* image_server.py"
        echo "[OK]   image server stopped"
    else
        echo "[SKIP] image server not running"
    fi
}

status() {
    for name in image_server.py "$MAIN_SCRIPT"; do
        if is_running "$name"; then echo "[RUNNING] $name"; else echo "[STOPPED] $name"; fi
    done
    "$PY" image_uploader.py check 2>/dev/null | sed 's/^/          /'
}

# ---------------------------------------------------------------- commands
case "${1:-start}" in
    start)
        if is_running "$MAIN_SCRIPT"; then
            echo "Detection is already running (in background). Use: ./start_pi.sh logs | stop"
            exit 0
        fi
        start_image_server
        wait_for_pc
        "$PY" image_uploader.py check
        echo
        echo "Starting detection - press Ctrl+C to stop (image server keeps running; './start_pi.sh stop' stops it)"
        exec "$PY" -u "$MAIN_SCRIPT"
        ;;
    bg)
        start_image_server
        wait_for_pc
        if is_running "$MAIN_SCRIPT"; then
            echo "[SKIP] detection already running"
        else
            nohup "$PY" -u "$MAIN_SCRIPT" >>"$LOG_DIR/camera_detection.log" 2>&1 &
            echo "[OK]   detection started in background (log: $LOG_DIR/camera_detection.log)"
        fi
        echo "Follow it with: ./start_pi.sh logs"
        ;;
    stop)   stop_all ;;
    status) status ;;
    logs)   tail -n 50 -f "$LOG_DIR/camera_detection.log" ;;
    check)  "$PY" image_uploader.py check ;;
    sync)   "$PY" image_uploader.py sync ;;
    *)
        sed -n '2,20p' "$0"
        exit 1
        ;;
esac
