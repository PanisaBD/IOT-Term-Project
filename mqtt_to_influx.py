
import os
import json
from datetime import datetime

import paho.mqtt.client as mqtt
from influxdb_client import InfluxDBClient, Point, WritePrecision

# InfluxDB configuration
INFLUX_URL = "http://localhost:8086"
INFLUX_ORG = "yogurt"
INFLUX_BUCKET = "IOT"
INFLUX_TOKEN = os.environ["INFLUX_TOKEN"]

# MQTT configuration
MQTT_HOST = "127.0.0.1"
MQTT_PORT = 1883
MQTT_USER = os.environ["MQTT_USER"]
MQTT_PASSWORD = os.environ["MQTT_PASSWORD"]

# Connect to InfluxDB
influx = InfluxDBClient(
    url=INFLUX_URL,
    token=INFLUX_TOKEN,
    org=INFLUX_ORG
)

write_api = influx.write_api()

# MQTT topic -> InfluxDB measurement
TOPIC_MEASUREMENTS = {
    "iot/camera/detection": "human_detection",    # YOLO person detection + image names
    "iot/sensors/environment": "environment",     # temperature / humidity / gas (ESP32)
    "iot/sensors/motion": "motion",
    "iot/sensors/ir": "ir_presence",              # HW-201 object detected / cleared
    "iot/sensors/distance": "distance",           # HC-SR04 distance + approach speed
    "iot/alerts/approach": "approach_alert",      # someone walking towards the door
    "iot/access/rfid": "rfid_access",             # ESP32 PN532 card scans (granted / denied)
    "iot/actuators/status": "actuator_status",    # ESP32 door servo + fan relay state
    "iot/cloud/rekognition": "cloud_analysis",    # AWS Rekognition result for each S3 image
}

# Fields that must always be stored as float. InfluxDB rejects a field whose
# type changes, and ArduinoJson sends 25.0 as 25 (an int).
FLOAT_FIELDS = {
    "temperature", "humidity", "gas_voltage",
    "distance_cm", "start_distance_cm", "speed_cm_s",
    "confidence", "fps", "inference_ms",
    "top_label_confidence", "match_similarity",
}

DEFAULT_DEVICE = "pi-6733116521"

def on_connect(client, userdata, flags, reason_code, properties):
    print(f"MQTT connected: {reason_code}")
    client.subscribe("iot/#")
    print("Subscribed to iot/#")

def on_message(client, userdata, msg):
    try:
        payload = json.loads(msg.payload.decode("utf-8"))

        # Choose measurement based on MQTT topic
        measurement = TOPIC_MEASUREMENTS.get(msg.topic)
        if measurement is None:
            print(f"Skipped unsupported topic: {msg.topic}")
            return

        # Devices that send "device" (the ESP32) are tagged with it
        point = (
            Point(measurement)
            .tag("device", str(payload.pop("device", DEFAULT_DEVICE)))
        )

        # Add payload values as InfluxDB fields
        for key, value in payload.items():
            if key == "timestamp":
                continue

            if isinstance(value, bool):
                point = point.field(key, value)
            elif isinstance(value, int):
                point = point.field(key, float(value) if key in FLOAT_FIELDS else value)
            elif isinstance(value, float):
                point = point.field(key, value)
            elif isinstance(value, str):
                point = point.field(key, value)

        # Use supplied timestamp if available
        if "timestamp" in payload:
            timestamp = datetime.fromisoformat(
                payload["timestamp"].replace("Z", "+00:00")
            )
            # ms precision: IR / distance events can be < 1 s apart
            point = point.time(timestamp, WritePrecision.MS)
        
        write_api.write(
            bucket=INFLUX_BUCKET,
            org=INFLUX_ORG,
            record=point
        )

        print(f"Saved to InfluxDB: {msg.topic} -> {payload}")

    except Exception as e:
        print(f"Error processing message: {e}")

# Start MQTT client
client = mqtt.Client(
    callback_api_version=mqtt.CallbackAPIVersion.VERSION2
)
client.username_pw_set(MQTT_USER, MQTT_PASSWORD)
client.on_connect = on_connect
client.on_message = on_message

print("Connecting to MQTT broker...")
client.connect(MQTT_HOST, MQTT_PORT, 60)
client.loop_forever()
