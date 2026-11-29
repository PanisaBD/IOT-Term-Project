"""
Raspberry Pi -> PC image uploader.

Copy this file next to your detection script on the Pi and call
`uploader.upload(...)` right after saving the original + annotated JPGs
(before or after publishing the MQTT event; order does not matter).

    from image_uploader import ImageUploader

    uploader = ImageUploader(
        server_url="http://<PC-IP>:8000",   # or env IMAGE_SERVER_URL
        api_key="<IMAGE_UPLOAD_API_KEY>",    # or env IMAGE_UPLOAD_API_KEY
    )
    uploader.start_retry_thread()            # once, at startup

    # after each detection:
    uploader.upload(event_id, "/home/pi/images/original/x.jpg",
                    "/home/pi/images/annotated/x.jpg")

The JPG file names must match "original_image" / "annotated_image" in the MQTT
payload. If the PC is unreachable, the upload is queued in SPOOL_DIR and retried
in the background, so detections are never blocked by the network.

Requires: pip install requests
"""

import json
import logging
import os
import threading
import time
import uuid
from pathlib import Path

import requests

log = logging.getLogger("image_uploader")


class ImageUploader:
    def __init__(self, server_url: str | None = None, api_key: str | None = None,
                 spool_dir: str | None = None, timeout: float = 15.0):
        self.server_url = (server_url or os.environ["IMAGE_SERVER_URL"]).rstrip("/")
        self.api_key = api_key or os.environ["IMAGE_UPLOAD_API_KEY"]
        self.spool_dir = Path(spool_dir or os.environ.get("IMAGE_SPOOL_DIR", "~/.image_upload_queue")).expanduser()
        self.spool_dir.mkdir(parents=True, exist_ok=True)
        self.timeout = timeout
        self._lock = threading.Lock()

    # ---------- public ----------

    def upload(self, event_id: str | None, original_path: str | None,
               annotated_path: str | None) -> bool:
        """Upload now; on failure queue it for retry. Returns True if uploaded."""
        job = {"event_id": event_id, "original": original_path, "annotated": annotated_path}
        try:
            self._send(job)
            return True
        except Exception as error:
            log.warning("Upload failed (%s), queued for retry: %s", event_id, error)
            self._enqueue(job)
            return False

    def upload_async(self, event_id, original_path, annotated_path) -> None:
        """Same as upload() but doesn't block the detection loop."""
        threading.Thread(target=self.upload, args=(event_id, original_path, annotated_path),
                         daemon=True).start()

    def retry_pending(self) -> int:
        """Retry queued uploads. Returns the number that succeeded."""
        done = 0
        with self._lock:
            for job_file in sorted(self.spool_dir.glob("*.json")):
                try:
                    job = json.loads(job_file.read_text())
                except (OSError, ValueError):
                    job_file.unlink(missing_ok=True)
                    continue
                try:
                    self._send(job)
                    job_file.unlink(missing_ok=True)
                    done += 1
                except FileNotFoundError:
                    log.warning("Dropping queued upload %s: image file deleted", job.get("event_id"))
                    job_file.unlink(missing_ok=True)
                except Exception as error:
                    log.info("Server still unreachable (%s); will retry", error)
                    break  # keep order; try again later
        return done

    def start_retry_thread(self, interval: float = 30.0) -> None:
        def loop():
            while True:
                try:
                    n = self.retry_pending()
                    if n:
                        log.info("Uploaded %d queued detection(s)", n)
                except Exception:
                    log.exception("Retry loop error")
                time.sleep(interval)

        threading.Thread(target=loop, name="image-upload-retry", daemon=True).start()

    # ---------- internal ----------

    def _send(self, job: dict) -> None:
        files = {}
        handles = []
        try:
            for kind in ("original", "annotated"):
                path = job.get(kind)
                if path:
                    fh = open(path, "rb")  # FileNotFoundError if deleted
                    handles.append(fh)
                    files[kind] = (Path(path).name, fh, "image/jpeg")
            if not files:
                return

            data = {"event_id": job["event_id"]} if job.get("event_id") else {}
            res = requests.post(
                f"{self.server_url}/api/images/upload",
                headers={"X-API-Key": self.api_key},
                data=data,
                files=files,
                timeout=self.timeout,
            )
            if res.status_code in (400, 413):
                # Bad file (not a JPG / too large): retrying won't help, drop it
                log.error("Upload rejected (%s): %s", res.status_code, res.text)
                return
            if res.status_code in (401, 403):
                # Wrong IMAGE_UPLOAD_API_KEY: keep it queued so it is sent once the key is fixed
                raise RuntimeError(f"server rejected API key ({res.status_code}) - "
                                   "IMAGE_UPLOAD_API_KEY must match the PC's .env")
            if res.status_code == 503:
                raise RuntimeError(f"server not accepting uploads: {res.text}")
            res.raise_for_status()
        finally:
            for fh in handles:
                fh.close()

    def _enqueue(self, job: dict) -> None:
        name = f"{int(time.time() * 1000)}_{uuid.uuid4().hex[:8]}.json"
        (self.spool_dir / name).write_text(json.dumps(job))


def check_connection(uploader: ImageUploader) -> None:
    """Diagnose Pi -> PC connectivity and the API key."""
    url = uploader.server_url
    print(f"Server: {url}")
    try:
        r = requests.get(f"{url}/api/images/status", timeout=5)
        s = r.json()
        print(f"  reachable: yes (HTTP {r.status_code})")
        print(f"  server accepts uploads: {s.get('uploads_enabled')}")
        print(f"  cloud enabled: {s.get('cloud', {}).get('enabled')}")
    except Exception as error:
        print(f"  reachable: NO -> {error}")
        print("  Check the PC IP, that the backend runs with --host 0.0.0.0, and Windows Firewall (TCP 8000).")
        return
    # An upload with no files tests only the key: 401 = wrong key, 400 = key OK
    r = requests.post(f"{url}/api/images/upload", headers={"X-API-Key": uploader.api_key}, timeout=5)
    if r.status_code == 401:
        print("  API key: WRONG - IMAGE_UPLOAD_API_KEY differs from the PC's .env")
    elif r.status_code == 400:
        print("  API key: OK")
    else:
        print(f"  API key check: HTTP {r.status_code} {r.text}")
    queued = len(list(uploader.spool_dir.glob("*.json")))
    print(f"  uploads waiting in retry queue: {queued} ({uploader.spool_dir})")


def sync_folders(uploader: ImageUploader, original_dir: str, annotated_dir: str) -> None:
    """Upload every JPG in the two folders (matched by file name). Safe to repeat."""
    names = sorted({p.name for d in (original_dir, annotated_dir)
                    for p in Path(d).glob("*.jpg")})
    print(f"Uploading {len(names)} detection(s)...")
    ok = 0
    for name in names:
        orig = Path(original_dir) / name
        ann = Path(annotated_dir) / name
        job = {
            "event_id": Path(name).stem,
            "original": str(orig) if orig.is_file() else None,
            "annotated": str(ann) if ann.is_file() else None,
        }
        try:
            uploader._send(job)
            ok += 1
            print(f"  OK   {name}")
        except Exception as error:
            print(f"  FAIL {name}: {error}")
            break
    print(f"Done: {ok}/{len(names)} uploaded")


if __name__ == "__main__":
    # python3 image_uploader.py check
    # python3 image_uploader.py sync [captured_images] [annotated_images]
    # python3 image_uploader.py <event_id> <original.jpg> <annotated.jpg>
    import sys

    logging.basicConfig(level=logging.INFO)
    host = os.environ.get("SERVER_HOST", "10.65.173.155")
    up = ImageUploader(server_url=os.environ.get("IMAGE_SERVER_URL", f"http://{host}:8000"))
    args = sys.argv[1:]

    if args[:1] == ["check"]:
        check_connection(up)
    elif args[:1] == ["sync"]:
        sync_folders(up, *(args[1:3] or ["captured_images", "annotated_images"]))
        print(f"Retrying queued uploads: {up.retry_pending()} sent")
    elif len(args) == 3:
        print("uploaded" if up.upload(*args) else "queued for retry")
    else:
        sys.exit(__doc__)
