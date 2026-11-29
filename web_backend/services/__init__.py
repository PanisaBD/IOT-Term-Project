"""
Shared service singletons for the backend.

    image_store  - images saved on this PC + SQLite index of their state
    cloud        - S3-compatible object storage (AWS S3, Cloudflare R2, B2, MinIO)
    publisher    - MQTT publisher (sends cloud results back to Mosquitto)
    rekognition  - background worker: AWS Rekognition on each uploaded image
    image_sync   - background worker: uploads to cloud, pulls missing images from the Pi
"""

import os
from pathlib import Path

from .cloud_storage import CloudStorage
from .image_store import ImageStore
from .image_sync import ImageSyncWorker
from .mqtt_publisher import MqttPublisher
from .rekognition import RekognitionWorker

DEFAULT_STORAGE_DIR = Path(__file__).resolve().parents[2] / "storage" / "detections"

image_store = ImageStore(Path(os.environ.get("IMAGE_STORAGE_DIR", DEFAULT_STORAGE_DIR)))
cloud = CloudStorage.from_env()
publisher = MqttPublisher.from_env()
rekognition = RekognitionWorker.from_env(cloud, publisher)
image_sync = ImageSyncWorker(
    store=image_store,
    cloud=cloud,
    pi_image_server=os.environ.get("PI_IMAGE_SERVER", "http://10.65.173.157:5000"),
    on_uploaded=rekognition.submit,
)
