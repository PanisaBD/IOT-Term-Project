import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import PurePosixPath

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from influxdb_client import InfluxDBClient

from routes.images import describe_image, router as images_router
from services import cloud, image_store, image_sync, publisher, rekognition


# ==========================================
# CONFIGURATION
# ==========================================

INFLUX_URL = os.environ["INFLUX_URL"]
INFLUX_TOKEN = os.environ["INFLUX_TOKEN"]
INFLUX_ORG = os.environ["INFLUX_ORG"]
INFLUX_BUCKET = os.environ["INFLUX_BUCKET"]

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")


# ==========================================
# INITIALIZE APPLICATION
# ==========================================

@asynccontextmanager
async def lifespan(app: FastAPI):
    # MQTT publisher + Rekognition worker: analyse uploaded images in AWS,
    # publish the result to iot/cloud/rekognition
    publisher.start()
    if not rekognition.is_alive():
        rekognition.start()
    # Background worker: uploads PC images to the cloud, pulls missing ones from the Pi
    if not image_sync.is_alive():
        image_sync.start()
    yield
    image_sync.stop()
    publisher.stop()


app = FastAPI(
    title="Human Detection API",
    description="API for YOLO detection history and camera images",
    version="2.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173"
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"]
)

app.include_router(images_router)


# ==========================================
# INFLUXDB CONNECTION
# ==========================================

influx_client = InfluxDBClient(
    url=INFLUX_URL,
    token=INFLUX_TOKEN,
    org=INFLUX_ORG
)

query_api = influx_client.query_api()


# ==========================================
# HELPER FUNCTIONS
# ==========================================

def serialize_value(value):
    """Convert InfluxDB values into JSON-compatible values."""

    if isinstance(value, datetime):
        return value.isoformat()

    return value


def flux_start(hours: int) -> str:
    """Flux range start: the last `hours` hours, or all history when hours == 0."""
    return f"-{hours}h" if hours > 0 else "0"


def image_filename(value) -> str | None:
    """MQTT events may contain a path; only the file name is used."""
    if not value:
        return None
    return PurePosixPath(str(value).replace("\\", "/")).name


# ==========================================
# HEALTH CHECK
# ==========================================

@app.get("/api/health")
def health_check():

    try:
        influx_client.ping()

        return {
            "status": "healthy",
            "influxdb": "connected",
            "image_storage": str(image_store.root),
            "cloud_storage": cloud.describe(),
            "cloud_analysis": rekognition.describe(),
            "image_sync_running": image_sync.is_alive(),
        }

    except Exception as error:
        raise HTTPException(
            status_code=503,
            detail=f"InfluxDB connection failed: {error}"
        )


# ==========================================
# GET HISTORICAL DETECTION RECORDS
# ==========================================

@app.get("/api/detections")
def get_detections(
    hours: int = Query(default=0, ge=0, le=87600, description="0 = all history"),
    limit: int = Query(default=100, ge=1, le=5000),
    check_images: bool = Query(
        default=True,
        description="Kept for compatibility; availability now comes from the local image index"
    )
):

    flux_query = f'''
    from(bucket: "{INFLUX_BUCKET}")
        |> range(start: {flux_start(hours)})
        |> filter(fn: (r) =>
            r._measurement == "human_detection"
        )
        |> pivot(
            rowKey: ["_time"],
            columnKey: ["_field"],
            valueColumn: "_value"
        )
        |> sort(columns: ["_time"], desc: true)
        |> limit(n: {limit})
    '''

    try:
        tables = query_api.query(
            flux_query,
            org=INFLUX_ORG
        )

        # Rekognition results for the same images, matched by event_id
        try:
            analysis = {a["event_id"]: a for a in query_cloud_analysis(hours, 5000)}
        except Exception as error:
            logging.getLogger("api").warning("Cloud analysis query failed: %s", error)
            analysis = {}

        detections = []

        for table in tables:
            for record in table.records:

                values = record.values

                original_image = values.get("original_image")
                annotated_image = values.get("annotated_image")

                original = describe_image("original", image_filename(original_image))
                annotated = describe_image("annotated", image_filename(annotated_image))

                detection = {
                    "time": serialize_value(values.get("_time")),
                    "event_id": values.get("event_id"),
                    "detected": values.get("detected"),
                    "person_count": values.get("person_count"),
                    "confidence": values.get("confidence"),
                    "fps": values.get("fps"),
                    "inference_ms": values.get("inference_ms"),

                    "original_image": original_image,
                    "annotated_image": annotated_image,

                    "original_image_available": original["available"],
                    "annotated_image_available": annotated["available"],

                    # Cloud URL when uploaded, otherwise this server's /api/images URL
                    "original_image_url": original["url"],
                    "annotated_image_url": annotated["url"],

                    # "cloud" | "local" | "pending" | "missing" | null
                    "original_image_location": original["location"],
                    "annotated_image_location": annotated["location"],

                    # AWS Rekognition result (null until the image is analysed)
                    "cloud_analysis": analysis.get(values.get("event_id")),
                }

                detections.append(detection)

        return {
            "total": len(detections),
            "hours": hours,
            "detections": detections
        }

    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to retrieve detections: {error}"
        )


# ==========================================
# GET CLOUD ANALYSIS (AWS REKOGNITION)
# ==========================================

CLOUD_ANALYSIS_FIELDS = (
    "event_id", "image", "labels", "top_label", "top_label_confidence",
    "face_count", "known_person", "person_name", "match_similarity",
    "age_low", "age_high", "emotion",
)


def query_cloud_analysis(hours: int, limit: int) -> list[dict]:
    flux_query = f'''
    from(bucket: "{INFLUX_BUCKET}")
        |> range(start: {flux_start(hours)})
        |> filter(fn: (r) => r._measurement == "cloud_analysis")
        |> pivot(
            rowKey: ["_time"],
            columnKey: ["_field"],
            valueColumn: "_value"
        )
        |> sort(columns: ["_time"], desc: true)
        |> limit(n: {limit})
    '''
    tables = query_api.query(flux_query, org=INFLUX_ORG)
    return [
        {
            "time": serialize_value(record.values.get("_time")),
            **{name: record.values.get(name) for name in CLOUD_ANALYSIS_FIELDS},
        }
        for table in tables
        for record in table.records
    ]


@app.get("/api/cloud-analysis")
def get_cloud_analysis(
    hours: int = Query(default=0, ge=0, le=87600, description="0 = all history"),
    limit: int = Query(default=100, ge=1, le=5000)
):
    """AWS Rekognition results published on iot/cloud/rekognition."""
    try:
        results = query_cloud_analysis(hours, limit)
        return {"total": len(results), "hours": hours, "results": results}
    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to retrieve cloud analysis: {error}"
        )


# ==========================================
# GET RFID ACCESS LOG (ESP32)
# ==========================================

@app.get("/api/access")
def get_access(
    hours: int = Query(default=0, ge=0, le=87600, description="0 = all history"),
    limit: int = Query(default=50, ge=1, le=5000)
):
    """RFID card scans published by the ESP32 on iot/access/rfid."""

    flux_query = f'''
    from(bucket: "{INFLUX_BUCKET}")
        |> range(start: {flux_start(hours)})
        |> filter(fn: (r) => r._measurement == "rfid_access")
        |> pivot(
            rowKey: ["_time"],
            columnKey: ["_field"],
            valueColumn: "_value"
        )
        |> sort(columns: ["_time"], desc: true)
        |> limit(n: {limit})
    '''

    try:
        tables = query_api.query(flux_query, org=INFLUX_ORG)
        scans = [
            {
                "time": serialize_value(record.values.get("_time")),
                "device": record.values.get("device"),
                "uid": record.values.get("uid"),
                "name": record.values.get("name"),
                "granted": record.values.get("granted"),
            }
            for table in tables
            for record in table.records
        ]
        return {"total": len(scans), "hours": hours, "scans": scans}

    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to retrieve access log: {error}"
        )


# ==========================================
# GET APPROACH ALERTS
# ==========================================

@app.get("/api/alerts")
def get_alerts(
    hours: int = Query(default=0, ge=0, le=87600, description="0 = all history"),
    limit: int = Query(default=50, ge=1, le=5000)
):
    """
    Approach alerts published by the Pi on iot/alerts/approach
    (HC-SR04 distance kept decreasing while the system was awake).
    """

    flux_query = f'''
    from(bucket: "{INFLUX_BUCKET}")
        |> range(start: {flux_start(hours)})
        |> filter(fn: (r) => r._measurement == "approach_alert")
        |> pivot(
            rowKey: ["_time"],
            columnKey: ["_field"],
            valueColumn: "_value"
        )
        |> sort(columns: ["_time"], desc: true)
        |> limit(n: {limit})
    '''

    try:
        tables = query_api.query(flux_query, org=INFLUX_ORG)

        alerts = [
            {
                "time": serialize_value(record.values.get("_time")),
                "event_id": record.values.get("event_id"),
                "distance_cm": record.values.get("distance_cm"),
                "start_distance_cm": record.values.get("start_distance_cm"),
                "speed_cm_s": record.values.get("speed_cm_s"),
                "ir_object": record.values.get("ir_object"),
                "person_detected": record.values.get("person_detected"),
                "person_count": record.values.get("person_count"),
            }
            for table in tables
            for record in table.records
        ]

        return {"total": len(alerts), "hours": hours, "alerts": alerts}

    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to retrieve alerts: {error}"
        )


# ==========================================
# GET LATEST SENSOR READINGS
# ==========================================

SENSOR_MEASUREMENTS = ("environment", "motion", "ir_presence", "distance", "actuator_status")


@app.get("/api/sensors/latest")
def get_latest_sensors(
    hours: int = Query(default=0, ge=0, le=87600, description="0 = all history")
):
    """
    Latest value of every field for each sensor measurement
    written by mqtt_to_influx.py (iot/sensors/*).

    Response shape:
    {
      "sensors": {
        "environment": {"time": "...", "fields": {"temperature": 25.1, ...}},
        "motion":      {"time": "...", "fields": {"motion": true, ...}}
      }
    }
    """

    measurement_filter = " or ".join(
        f'r._measurement == "{name}"'
        for name in SENSOR_MEASUREMENTS
    )

    flux_query = f'''
    from(bucket: "{INFLUX_BUCKET}")
        |> range(start: {flux_start(hours)})
        |> filter(fn: (r) => {measurement_filter})
        |> last()
    '''

    try:
        tables = query_api.query(flux_query, org=INFLUX_ORG)

        sensors = {}
        # Time of the value currently kept for each (measurement, field).
        # The same field can exist in several series (e.g. old data tagged with
        # another device), so keep the newest one instead of the last table read.
        field_times = {}

        for table in tables:
            for record in table.records:
                measurement = record.get_measurement()
                record_time = record.get_time()

                entry = sensors.setdefault(
                    measurement,
                    {"time": None, "fields": {}}
                )

                key = (measurement, record.get_field())
                if key in field_times and record_time and record_time <= field_times[key]:
                    continue
                field_times[key] = record_time

                entry["fields"][record.get_field()] = serialize_value(
                    record.get_value()
                )

                # Keep the most recent timestamp across fields
                if record_time and (
                    entry["time"] is None
                    or record_time.isoformat() > entry["time"]
                ):
                    entry["time"] = record_time.isoformat()

        return {"hours": hours, "sensors": sensors}

    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to retrieve sensor data: {error}"
        )
