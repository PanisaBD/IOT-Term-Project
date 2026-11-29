"""
Cloud processing of camera images with AWS Rekognition.

After an original (person) image is uploaded to S3, this worker asks Rekognition
to analyse it straight from the bucket (no second upload) and publishes the
result to MQTT, where mqtt_to_influx.py stores it in InfluxDB:

    iot/cloud/rekognition  ->  measurement "cloud_analysis"

Per image it runs:
    DetectLabels        what is in the picture ("Person", "Backpack", "Dog"...)
    DetectFaces         number of faces, age range + emotion of the largest face
    SearchFacesByImage  is the largest face a known resident? (face collection
                        filled once with register_face.py)

Environment variables (all optional):
    REKOGNITION_ENABLED     "0" turns it off (default: on when S3 on AWS is configured)
    REKOGNITION_COLLECTION  face collection id, default "iot-residents"
    REKOGNITION_FACE_MATCH  minimum similarity % for a known face, default 90
    REKOGNITION_MIN_LABEL   minimum label confidence %, default 80
Uses the same S3_REGION / S3_ACCESS_KEY_ID / S3_SECRET_ACCESS_KEY as the upload.
"""

import logging
import os
import queue
import threading
from datetime import datetime, timezone
from pathlib import PurePosixPath

from .cloud_storage import CloudStorage
from .mqtt_publisher import MqttPublisher

log = logging.getLogger("rekognition")

TOPIC = "iot/cloud/rekognition"
MAX_LABELS = 8


class RekognitionWorker(threading.Thread):
    def __init__(self, cloud: CloudStorage, publisher: MqttPublisher, enabled: bool,
                 collection_id: str = "iot-residents", face_match: float = 90.0,
                 min_label: float = 80.0):
        super().__init__(name="rekognition", daemon=True)
        self.cloud = cloud
        self.publisher = publisher
        self.enabled = enabled and cloud.enabled and cloud.is_aws
        self.collection_id = collection_id
        self.face_match = face_match
        self.min_label = min_label

        self._queue: queue.Queue[tuple[str, str]] = queue.Queue(maxsize=500)
        self._client = None
        self._collection_ok: bool | None = None   # None = not checked yet

    @classmethod
    def from_env(cls, cloud: CloudStorage, publisher: MqttPublisher) -> "RekognitionWorker":
        return cls(
            cloud=cloud,
            publisher=publisher,
            enabled=os.environ.get("REKOGNITION_ENABLED", "1") != "0",
            collection_id=os.environ.get("REKOGNITION_COLLECTION", "iot-residents"),
            face_match=float(os.environ.get("REKOGNITION_FACE_MATCH", "90")),
            min_label=float(os.environ.get("REKOGNITION_MIN_LABEL", "80")),
        )

    def describe(self) -> dict:
        return {
            "enabled": self.enabled,
            "collection": self.collection_id,
            "known_faces": self._collection_ok,
            "queued": self._queue.qsize(),
        }

    # ---------- called by the image sync worker ----------

    def submit(self, kind: str, filename: str, key: str) -> None:
        """Queue an uploaded image. Only originals are analysed (annotated has YOLO boxes drawn on it)."""
        if not self.enabled or kind != "original":
            return
        try:
            self._queue.put_nowait((filename, key))
        except queue.Full:
            log.warning("Rekognition queue full, skipped %s", filename)

    # ---------- worker ----------

    def _rek(self):
        if self._client is None:
            import boto3
            self._client = boto3.client(
                "rekognition",
                region_name=self.cloud.region,
                aws_access_key_id=self.cloud.access_key,
                aws_secret_access_key=self.cloud.secret_key,
            )
        return self._client

    def run(self) -> None:
        if not self.enabled:
            log.info("Rekognition disabled")
            return
        log.info("Rekognition worker started (region %s, collection %s)",
                 self.cloud.region, self.collection_id)
        while True:
            filename, key = self._queue.get()
            try:
                result = self.analyze(filename, key)
                self.publisher.publish(TOPIC, result)
                log.info("Rekognition %s: faces=%s known=%s labels=%s", filename,
                         result["face_count"], result["person_name"] or "-", result["labels"])
            except Exception as error:
                log.warning("Rekognition failed for %s: %s", filename, error)

    def analyze(self, filename: str, key: str) -> dict:
        rek = self._rek()
        image = {"S3Object": {"Bucket": self.cloud.bucket, "Name": key}}

        # 1. Labels
        labels_res = rek.detect_labels(Image=image, MaxLabels=MAX_LABELS,
                                       MinConfidence=self.min_label)
        labels = labels_res.get("Labels", [])

        # 2. Faces (age range + emotion of the largest face)
        faces_res = rek.detect_faces(Image=image, Attributes=["AGE_RANGE", "EMOTIONS"])
        faces = faces_res.get("FaceDetails", [])

        result = {
            "device": "aws-rekognition",
            "event_id": PurePosixPath(filename).stem,
            "image": filename,
            "labels": ",".join(l["Name"] for l in labels),
            "top_label": labels[0]["Name"] if labels else "",
            "top_label_confidence": round(labels[0]["Confidence"], 1) if labels else 0.0,
            "face_count": len(faces),
            "known_person": False,
            "person_name": "",
            "match_similarity": 0.0,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

        if faces:
            largest = max(faces, key=lambda f: f["BoundingBox"]["Width"] * f["BoundingBox"]["Height"])
            age = largest.get("AgeRange", {})
            emotions = sorted(largest.get("Emotions", []), key=lambda e: e["Confidence"], reverse=True)
            result["age_low"] = age.get("Low", 0)
            result["age_high"] = age.get("High", 0)
            result["emotion"] = emotions[0]["Type"].lower() if emotions else ""

            # 3. Known resident? (SearchFacesByImage uses the largest face)
            match = self._search_face(image)
            if match:
                result["known_person"] = True
                result["person_name"] = match["Face"].get("ExternalImageId", "")
                result["match_similarity"] = round(match["Similarity"], 1)
            else:
                result["person_name"] = "Unknown"

        return result

    def _search_face(self, image: dict) -> dict | None:
        if self._collection_ok is False:
            return None
        rek = self._rek()
        try:
            res = rek.search_faces_by_image(CollectionId=self.collection_id, Image=image,
                                            MaxFaces=1, FaceMatchThreshold=self.face_match)
            self._collection_ok = True
        except rek.exceptions.ResourceNotFoundException:
            log.warning("Face collection '%s' not found - run register_face.py to add residents",
                        self.collection_id)
            self._collection_ok = False
            return None
        except rek.exceptions.InvalidParameterException:
            # Face too small / blurry for search
            return None
        matches = res.get("FaceMatches", [])
        return matches[0] if matches else None
