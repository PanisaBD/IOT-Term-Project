"""
Small MQTT publisher used by the backend to send cloud results back into the
message queue (Mosquitto), so mqtt_to_influx.py stores them like any sensor.

Environment variables:
    MQTT_HOST      default 127.0.0.1 (Mosquitto runs on this PC)
    MQTT_PORT      default 1883
    MQTT_USER / MQTT_PASSWORD
"""

import json
import logging
import os

import paho.mqtt.client as mqtt

log = logging.getLogger("mqtt_publisher")


class MqttPublisher:
    def __init__(self, host: str, port: int, user: str | None, password: str | None):
        self.host = host
        self.port = port
        self._client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id="iot-backend-cloud",
        )
        if user:
            self._client.username_pw_set(user, password)
        self._client.on_connect = lambda c, u, f, rc, p: log.info("MQTT publisher connected: %s", rc)
        self._started = False

    @classmethod
    def from_env(cls) -> "MqttPublisher":
        return cls(
            host=os.environ.get("MQTT_HOST", "127.0.0.1"),
            port=int(os.environ.get("MQTT_PORT", "1883")),
            user=os.environ.get("MQTT_USER"),
            password=os.environ.get("MQTT_PASSWORD"),
        )

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        # connect_async + loop_start: reconnects on its own, never blocks the API
        self._client.connect_async(self.host, self.port, keepalive=60)
        self._client.loop_start()

    def stop(self) -> None:
        if self._started:
            self._client.loop_stop()
            self._client.disconnect()
            self._started = False

    def publish(self, topic: str, payload: dict) -> None:
        info = self._client.publish(topic, json.dumps(payload), qos=1)
        if info.rc == mqtt.MQTT_ERR_NO_CONN:
            # QoS 1 messages are kept and sent once the broker is reachable again
            log.warning("MQTT broker not connected - %s queued", topic)
        elif info.rc != mqtt.MQTT_ERR_SUCCESS:
            raise RuntimeError(f"MQTT publish failed (rc={info.rc})")
