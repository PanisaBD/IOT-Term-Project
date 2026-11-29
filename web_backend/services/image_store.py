"""
Local image storage on the PC.

Files:   <root>/original/<filename>.jpg, <root>/annotated/<filename>.jpg
Index:   <root>/images.db (SQLite), one row per (kind, filename)

status:
    local    stored on the PC, waiting for (or retrying) cloud upload
    cloud    stored on the PC and uploaded to cloud storage
    missing  not on the PC; the Pi did not have it either (re-checked later)

Images are indexed by filename, so it does not matter whether an image is
uploaded before or after its MQTT detection event reaches InfluxDB.
"""

import hashlib
import os
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath

KINDS = ("original", "annotated")
JPEG_MAGIC = b"\xff\xd8\xff"


def is_valid_filename(filename: str) -> bool:
    """Only allow simple JPG filenames (no paths)."""
    return (
        bool(filename)
        and filename == PurePosixPath(filename).name
        and "\\" not in filename
        and filename not in (".", "..")
        and filename.lower().endswith((".jpg", ".jpeg"))
    )


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class ImageStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        for kind in KINDS:
            (self.root / kind).mkdir(parents=True, exist_ok=True)

        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.root / "images.db", check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock, self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS images (
                    kind            TEXT NOT NULL,
                    filename        TEXT NOT NULL,
                    event_id        TEXT,
                    status          TEXT NOT NULL,
                    source          TEXT,
                    size            INTEGER,
                    sha256          TEXT,
                    cloud_key       TEXT,
                    upload_attempts INTEGER NOT NULL DEFAULT 0,
                    last_error      TEXT,
                    next_attempt_at TEXT,
                    created_at      TEXT NOT NULL,
                    updated_at      TEXT NOT NULL,
                    PRIMARY KEY (kind, filename)
                )
                """
            )

    # ---------- reads ----------

    def path_for(self, kind: str, filename: str) -> Path:
        return self.root / kind / filename

    def get(self, kind: str, filename: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM images WHERE kind = ? AND filename = ?", (kind, filename)
            ).fetchone()
        return dict(row) if row else None

    def has_local_file(self, kind: str, filename: str) -> bool:
        return self.path_for(kind, filename).is_file()

    def needs_pull(self, kind: str, filename: str) -> bool:
        """True if the image is not on the PC and is due for a (re)check on the Pi."""
        row = self.get(kind, filename)
        if row is None:
            return not self.has_local_file(kind, filename)
        if row["status"] != "missing":
            return False
        return (row["next_attempt_at"] or "") <= _iso(_now())

    def due_uploads(self, limit: int = 20) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM images
                WHERE status = 'local' AND (next_attempt_at IS NULL OR next_attempt_at <= ?)
                ORDER BY created_at
                LIMIT ?
                """,
                (_iso(_now()), limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def stats(self) -> dict:
        with self._lock:
            rows = self._conn.execute(
                "SELECT status, COUNT(*) AS n FROM images GROUP BY status"
            ).fetchall()
        return {r["status"]: r["n"] for r in rows}

    # ---------- writes ----------

    def save_bytes(self, kind: str, filename: str, data: bytes,
                   event_id: str | None = None, source: str = "upload") -> str:
        """
        Store an image on the PC. Idempotent: re-sending the same file is a no-op.
        Returns "stored", "replaced" or "unchanged".
        """
        if kind not in KINDS or not is_valid_filename(filename):
            raise ValueError("invalid image kind or filename")

        sha = hashlib.sha256(data).hexdigest()
        existing = self.get(kind, filename)
        path = self.path_for(kind, filename)

        if existing and existing["sha256"] == sha and path.is_file():
            if event_id and not existing["event_id"]:
                self._update(kind, filename, event_id=event_id)
            return "unchanged"

        # Atomic write: temp file in the same folder, then rename
        tmp = path.with_name(f".{filename}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)

        now = _iso(_now())
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO images (kind, filename, event_id, status, source, size, sha256,
                                    cloud_key, upload_attempts, last_error, next_attempt_at,
                                    created_at, updated_at)
                VALUES (?, ?, ?, 'local', ?, ?, ?, NULL, 0, NULL, NULL, ?, ?)
                ON CONFLICT (kind, filename) DO UPDATE SET
                    event_id = COALESCE(excluded.event_id, images.event_id),
                    status = 'local', source = excluded.source,
                    size = excluded.size, sha256 = excluded.sha256,
                    cloud_key = NULL, upload_attempts = 0, last_error = NULL,
                    next_attempt_at = NULL, updated_at = excluded.updated_at
                """,
                (kind, filename, event_id, source, len(data), sha, now, now),
            )
        return "replaced" if existing and existing["status"] != "missing" else "stored"

    def mark_missing(self, kind: str, filename: str, error: str, retry_after: timedelta) -> None:
        """Record that an image could not be fetched; it will be re-checked later."""
        now = _now()
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO images (kind, filename, status, last_error, next_attempt_at,
                                    created_at, updated_at)
                VALUES (?, ?, 'missing', ?, ?, ?, ?)
                ON CONFLICT (kind, filename) DO UPDATE SET
                    last_error = excluded.last_error,
                    next_attempt_at = excluded.next_attempt_at,
                    updated_at = excluded.updated_at
                WHERE images.status = 'missing'
                """,
                (kind, filename, error, _iso(now + retry_after), _iso(now), _iso(now)),
            )

    def mark_uploaded(self, kind: str, filename: str, cloud_key: str) -> None:
        self._update(kind, filename, status="cloud", cloud_key=cloud_key,
                     last_error=None, next_attempt_at=None)

    def mark_upload_failed(self, kind: str, filename: str, error: str) -> None:
        row = self.get(kind, filename)
        attempts = (row["upload_attempts"] if row else 0) + 1
        delay = timedelta(seconds=min(30 * 2 ** (attempts - 1), 3600))  # 30s, 1m, 2m ... 1h
        self._update(kind, filename, upload_attempts=attempts, last_error=error[:500],
                     next_attempt_at=_iso(_now() + delay))

    def requeue_uploads(self) -> None:
        """Re-upload everything that is local-only (e.g. after cloud was configured)."""
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE images SET next_attempt_at = NULL WHERE status = 'local'"
            )

    def scan(self) -> int:
        """Index JPGs that are in the storage folders but not in the index."""
        added = 0
        for kind in KINDS:
            for path in (self.root / kind).iterdir():
                if not path.is_file() or not is_valid_filename(path.name):
                    continue
                row = self.get(kind, path.name)
                if row is None or row["status"] == "missing":
                    self.save_bytes(kind, path.name, path.read_bytes(), source="scan")
                    added += 1
        return added

    def _update(self, kind: str, filename: str, **fields) -> None:
        fields["updated_at"] = _iso(_now())
        cols = ", ".join(f"{k} = ?" for k in fields)
        with self._lock, self._conn:
            self._conn.execute(
                f"UPDATE images SET {cols} WHERE kind = ? AND filename = ?",
                (*fields.values(), kind, filename),
            )
