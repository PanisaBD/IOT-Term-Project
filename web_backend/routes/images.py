"""
Image routes.

POST /api/images/upload            Raspberry Pi uploads original/annotated JPGs
GET  /api/images/{kind}/{filename} Image from cloud (redirect) or this PC
GET  /api/images/status            Storage / sync statistics
"""

import os
import secrets
from pathlib import PurePosixPath

from fastapi import APIRouter, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, RedirectResponse

from services import cloud, image_store, image_sync
from services.image_store import JPEG_MAGIC, KINDS, is_valid_filename

router = APIRouter(prefix="/api/images", tags=["images"])

UPLOAD_API_KEY = os.environ.get("IMAGE_UPLOAD_API_KEY", "")
MAX_IMAGE_BYTES = int(os.environ.get("IMAGE_MAX_BYTES", str(10 * 1024 * 1024)))


def describe_image(kind: str, filename: str | None) -> dict:
    """
    Where an image can be loaded from. Used by /api/detections.
    location: "cloud" | "local" | "pending" (being fetched) | "missing" | None
    """
    if not filename or kind not in KINDS or not is_valid_filename(filename):
        return {"available": False, "url": None, "location": None}

    row = image_store.get(kind, filename)

    if row and row["status"] == "cloud" and cloud.enabled and row["cloud_key"]:
        try:
            return {"available": True, "url": cloud.url_for(row["cloud_key"]), "location": "cloud"}
        except Exception:
            pass  # fall back to the local copy

    if row and row["status"] in ("local", "cloud") and image_store.has_local_file(kind, filename):
        return {"available": True, "url": f"/api/images/{kind}/{filename}", "location": "local"}

    image_sync.request_pull(kind, filename)
    status = "missing" if row and row["status"] == "missing" else "pending"
    return {"available": False, "url": None, "location": status}


def _read_limited(upload: UploadFile) -> bytes:
    data = upload.file.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(413, f"{upload.filename}: larger than {MAX_IMAGE_BYTES} bytes")
    return data


@router.post("/upload")
def upload_images(
    x_api_key: str | None = Header(default=None),
    event_id: str | None = Form(default=None),
    original: UploadFile | None = File(default=None),
    annotated: UploadFile | None = File(default=None),
):
    """
    multipart/form-data upload from the Raspberry Pi.

    Header:  X-API-Key: <IMAGE_UPLOAD_API_KEY>
    Fields:  event_id (optional), original (file), annotated (file); at least one file.

    The filenames must match original_image / annotated_image in the MQTT event.
    Re-uploading the same file is harmless (idempotent).
    """
    if not UPLOAD_API_KEY:
        raise HTTPException(503, "Uploads disabled: set IMAGE_UPLOAD_API_KEY on the server")
    if not secrets.compare_digest(x_api_key or "", UPLOAD_API_KEY):
        raise HTTPException(401, "Invalid or missing X-API-Key")

    files = {k: f for k, f in (("original", original), ("annotated", annotated)) if f is not None}
    if not files:
        raise HTTPException(400, "Send at least one file: 'original' and/or 'annotated'")

    # Validate everything before storing anything
    prepared = {}
    for kind, upload in files.items():
        filename = PurePosixPath((upload.filename or "").replace("\\", "/")).name
        if not is_valid_filename(filename):
            raise HTTPException(400, f"{kind}: filename must be a plain .jpg name")
        data = _read_limited(upload)
        if not data.startswith(JPEG_MAGIC):
            raise HTTPException(400, f"{kind}: file is not a JPEG image")
        prepared[kind] = (filename, data)

    results = {}
    for kind, (filename, data) in prepared.items():
        result = image_store.save_bytes(kind, filename, data, event_id=event_id, source="pi-upload")
        results[kind] = {"filename": filename, "result": result, "size": len(data)}

    image_sync.notify()  # start the cloud upload right away
    return {"event_id": event_id, "images": results, "cloud_upload": cloud.enabled}


@router.get("/status")
def storage_status():
    return {
        "storage_dir": str(image_store.root),
        "images": image_store.stats(),
        "cloud": cloud.describe(),
        "uploads_enabled": bool(UPLOAD_API_KEY),
    }


@router.get("/{kind}/{filename}")
def get_image(kind: str, filename: str):
    if kind not in KINDS or not is_valid_filename(filename):
        raise HTTPException(400, "Invalid image type or filename")

    row = image_store.get(kind, filename)

    if row and row["status"] == "cloud" and cloud.enabled and row["cloud_key"]:
        try:
            return RedirectResponse(cloud.url_for(row["cloud_key"]), status_code=307)
        except Exception:
            pass

    path = image_store.path_for(kind, filename)
    if path.is_file():
        return FileResponse(path, media_type="image/jpeg",
                            headers={"Cache-Control": "private, max-age=86400"})

    image_sync.request_pull(kind, filename)
    raise HTTPException(404, "Image not stored on the server (yet)")
