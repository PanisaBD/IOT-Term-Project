"""
Background worker that keeps images in sync:

1. Uploads images stored on the PC to cloud storage (with exponential backoff retry).
2. Pulls images from the Raspberry Pi's HTTP server when a detection references an
   image the PC doesn't have yet (fallback for older images / failed Pi uploads).
"""

import logging
import threading
from datetime import timedelta
from typing import Callable

import requests

from .image_store import JPEG_MAGIC, KINDS, ImageStore
from .cloud_storage import CloudStorage

log = logging.getLogger("image_sync")


class ImageSyncWorker(threading.Thread):
    def __init__(self, store: ImageStore, cloud: CloudStorage,
                 pi_image_server: str | None, interval: float = 15.0,
                 on_uploaded: Callable[[str, str, str], None] | None = None):
        super().__init__(name="image-sync", daemon=True)
        self.store = store
        self.cloud = cloud
        # Called as on_uploaded(kind, filename, key) after each successful upload
        # (used to send the image to AWS Rekognition)
        self.on_uploaded = on_uploaded
        self.pi_image_server = (pi_image_server or "").rstrip("/")
        self.interval = interval

        self._pulls: set[tuple[str, str]] = set()
        self._pulls_lock = threading.Lock()
        self._wake = threading.Event()
        self._stop_event = threading.Event()

    # ---------- API used by the request handlers ----------

    def notify(self) -> None:
        """Wake the worker (e.g. right after an upload)."""
        self._wake.set()

    def request_pull(self, kind: str, filename: str) -> None:
        if not self.pi_image_server or kind not in KINDS:
            return
        with self._pulls_lock:
            if (kind, filename) in self._pulls or len(self._pulls) > 2000:
                return
        if self.store.needs_pull(kind, filename):
            with self._pulls_lock:
                self._pulls.add((kind, filename))
            self._wake.set()

    def stop(self) -> None:
        self._stop_event.set()
        self._wake.set()

    # ---------- worker loop ----------

    def run(self) -> None:
        try:
            added = self.store.scan()
            if added:
                log.info("Indexed %d existing image(s) from disk", added)
        except Exception:
            log.exception("Initial storage scan failed")

        while not self._stop_event.is_set():
            try:
                self._process_pulls()
                self._process_uploads()
            except Exception:
                log.exception("Image sync iteration failed")
            self._wake.wait(self.interval)
            self._wake.clear()

    def _process_pulls(self) -> None:
        while not self._stop_event.is_set():
            with self._pulls_lock:
                if not self._pulls:
                    return
                kind, filename = self._pulls.pop()
            if not self.store.needs_pull(kind, filename):
                continue
            self._pull_one(kind, filename)

    def _pull_one(self, kind: str, filename: str) -> None:
        url = f"{self.pi_image_server}/images/{kind}/{filename}"
        try:
            res = requests.get(url, timeout=(3, 30))
        except requests.RequestException as error:
            # Pi offline: try again in a minute
            self.store.mark_missing(kind, filename, f"Pi unreachable: {error}",
                                    retry_after=timedelta(minutes=1))
            return

        with res:
            if res.status_code == 200 and res.content.startswith(JPEG_MAGIC):
                self.store.save_bytes(kind, filename, res.content, source="pi-pull")
                log.info("Pulled %s/%s from Pi", kind, filename)
            else:
                # Not on the Pi (deleted). Re-check occasionally in case it gets uploaded.
                self.store.mark_missing(kind, filename, f"Pi returned HTTP {res.status_code}",
                                        retry_after=timedelta(minutes=30))

    def _process_uploads(self) -> None:
        if not self.cloud.enabled:
            return
        while not self._stop_event.is_set():
            batch = self.store.due_uploads(limit=20)
            if not batch:
                return
            for row in batch:
                kind, filename = row["kind"], row["filename"]
                path = self.store.path_for(kind, filename)
                if not path.is_file():
                    self.store.mark_upload_failed(kind, filename, "local file disappeared")
                    continue
                key = self.cloud.key_for(kind, filename)
                try:
                    self.cloud.upload(path, key)
                    self.store.mark_uploaded(kind, filename, key)
                    log.info("Uploaded %s/%s to cloud", kind, filename)
                except Exception as error:
                    self.store.mark_upload_failed(kind, filename, str(error))
                    log.warning("Cloud upload failed for %s/%s: %s", kind, filename, error)
                    continue
                if self.on_uploaded:
                    try:
                        self.on_uploaded(kind, filename, key)
                    except Exception:
                        log.exception("on_uploaded hook failed for %s/%s", kind, filename)
