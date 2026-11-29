// Copy this file to secrets.h (same folder) and fill in your values.
// secrets.h is ignored by git, so passwords never get committed.
#pragma once

// 2.4 GHz network only (the ESP32 cannot join 5 GHz). Must be the same network as the PC.
#define WIFI_SSID      "your-wifi-name"
#define WIFI_PASSWORD  "your-wifi-password"

// PC running Mosquitto
#define MQTT_HOST      "192.168.1.10"
#define MQTT_PORT      1883

// Same login as MQTT_USER / MQTT_PASSWORD in web_backend/.env
#define MQTT_USER      "your-mqtt-user"
#define MQTT_PASS      "your-mqtt-password"
