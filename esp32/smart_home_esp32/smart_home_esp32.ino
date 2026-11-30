/*
  ESP32 sensor node - Smart Home

  Sensors  : DHT22 (temp/humidity), MQ-9 (CO / flammable gas, digital DO alarm),
             RC522 RFID reader (SPI)
  Actuator : SG90 servo (door lock)
  Display  : 16x2 LCD with I2C backpack (the project's I2C device)
  Network  : WiFi + MQTT to Mosquitto on the PC -> mqtt_to_influx.py -> InfluxDB

  MQTT topics
    publish   iot/sensors/environment  temperature, humidity, gas   (every 5 s + on gas change)
    publish   iot/access/rfid          every card scan (uid, granted)
    publish   iot/actuators/status     door lock state (on every change)
    subscribe iot/actuators/door/set   {"action":"unlock"} or {"action":"lock"}

  Works offline too: if WiFi or the PC is down, the LCD, RFID door and gas
  alert keep working and it reconnects every 5 s without blocking.

  Local event log: the last 30 events are kept in memory.
  Type these in the Serial Monitor (115200 baud, line ending "Newline"):
        log     show the event log
        status  show current readings + WiFi / MQTT state
        unlock  open the door for 5 s
        lock    lock the door now
        clear   empty the event log

  Wiring (ESP32 DevKit, 30-pin: VIN = 5V from USB)
    RC522   3.3V -> 3V3 (NOT 5V), GND
            SDA(SS) -> GPIO21, SCK -> GPIO18, MOSI -> GPIO23,
            MISO -> GPIO19, RST -> GPIO22
    LCD     VCC -> VIN (5V), GND, SDA -> GPIO16, SCL -> GPIO17
    DHT22   VCC 3V3, GND, DATA -> GPIO4 (10k pull-up to 3V3 if bare sensor)
    MQ-9    VCC -> VIN (5V), GND
            DO -> GPIO25   } both through a divider: 10k from the sensor pin,
            AO -> GPIO33   } 20k to GND, ESP32 pin at the middle (5V -> 3.3V)
    Servo   red VIN (5V), brown GND, orange -> GPIO13

  Libraries (Tools > Manage Libraries)
    PubSubClient (Nick O'Leary), ArduinoJson (Benoit Blanchon, v7),
    DHT sensor library + Adafruit Unified Sensor, ESP32Servo,
    MFRC522 (GithubCommunity), LiquidCrystal I2C (Frank de Brabander)
*/

#include <WiFi.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <Wire.h>
#include <SPI.h>
#include <DHT.h>
#include <ESP32Servo.h>
#include <MFRC522.h>
#include <LiquidCrystal_I2C.h>

// ========================================
// 0. WIFI + MQTT SETTINGS (this file holds passwords)
// ========================================

// 2.4 GHz network only (the ESP32 cannot join 5 GHz). Must be the same network as the PC.
#define WIFI_SSID      "Photo..."
#define WIFI_PASSWORD  "00620206"

// PC running Mosquitto (same as SERVER_HOST in the Pi's pi.env)
#define MQTT_HOST      "10.65.173.155"
#define MQTT_PORT      1883

// Same login as MQTT_USER / MQTT_PASSWORD in C:\IOT-Server\web_backend\.env
#define MQTT_USER      "iot_pi"
#define MQTT_PASS      "yoguruto"

const char *DEVICE_ID = "esp32-node-1";   // stored as the "device" tag in InfluxDB

const char *TOPIC_ENV      = "iot/sensors/environment";
const char *TOPIC_RFID     = "iot/access/rfid";
const char *TOPIC_ACTUATOR = "iot/actuators/status";
const char *TOPIC_DOOR_SET = "iot/actuators/door/set";

const unsigned long RECONNECT_INTERVAL = 5000;

// ========================================
// 1. PIN CONFIGURATION
// ========================================

#define DHT_PIN        4
#define DHT_TYPE       DHT22

#define MQ9_DO_PIN     25      // digital: threshold set by the module's blue screw
#define MQ9_AO_PIN     33      // analog (ADC1)

// RC522 (SPI)
#define RFID_SS_PIN    21
#define RFID_RST_PIN   22
#define SPI_SCK_PIN    18
#define SPI_MISO_PIN   19
#define SPI_MOSI_PIN   23

// LCD (I2C)
#define LCD_SDA_PIN    16
#define LCD_SCL_PIN    17
#define LCD_ADDRESS    0x27    // use 0x3F if the I2C scanner found that instead
#define LCD_COLUMNS    16
#define LCD_ROWS       2

#define SERVO_PIN      13

// ========================================
// 2. SETTINGS
// ========================================

// Door (SG90 can only go 0-180 degrees, so 90 is the middle)
//   UNLOCK = 90  : arm points straight, door free
//   LOCK   = 180 : arm swings 90 degrees to the OTHER side to block the door
// If it now swings to the wrong side, set LOCK_POSITION = 0.
const int UNLOCK_POSITION = 90;
const int LOCK_POSITION = 180;
const unsigned long UNLOCK_DURATION = 5000;


// MQ-9 - DIGITAL detection only
// Gas is decided ONLY from the module's DO pin. The module compares the gas level
// with the threshold set by its blue screw (potentiometer):
//   DO = LOW  -> gas above the threshold (the module's DO LED lights up)
//   DO = HIGH -> clean air
// Calibrate after warm-up: in clean air turn the screw until the DO LED is just OFF,
// then a lighter (gas only, no flame) near the sensor should turn it ON.
// AO is still read, but only shown for information - it never triggers the alarm.
const int GAS_TRIGGER_LEVEL = LOW;         // DO level meaning "gas" (HIGH if your module is inverted)
const int GAS_CONFIRM_CHECKS = 4;          // DO must hold for 4 checks in a row (2 s) to change state
const float GAS_DIVIDER_RATIO = 1.5;       // (10k + 20k) / 20k - converts ADC voltage back to sensor voltage
const unsigned long GAS_WARMUP_MS = 60000; // 1 min: ignore DO while the heater warms up

// Timing
const unsigned long SENSOR_INTERVAL = 5000;
const unsigned long RFID_REPEAT_MS = 3000;   // ignore the same card held on the reader
const unsigned long LCD_MESSAGE_MS = 3000;   // how long access messages stay on screen
const unsigned long RFID_HEALTH_MS = 10000;  // check that the RC522 still answers every 10 s

// Residents' cards: UID (as printed in the Serial Monitor) + a short name
// shown on the indoor LCD, e.g. "Yogurt is home". Keep names <= 8 letters.
struct Resident {
  const char *uid;
  const char *name;
};
const Resident RESIDENTS[] = {
  {"B0 5F 11 5F", "Yogurt"},
  {"A3 7B 21 9C", "Guest"},
};
const int RESIDENT_COUNT = sizeof(RESIDENTS) / sizeof(RESIDENTS[0]);
const unsigned long LCD_WARNING_MS = 8000;   // unknown-card warning stays longer

// ========================================
// 3. OBJECTS AND STATE
// ========================================

DHT dht(DHT_PIN, DHT_TYPE);
Servo doorServo;
MFRC522 rfid(RFID_SS_PIN, RFID_RST_PIN);
LiquidCrystal_I2C lcd(LCD_ADDRESS, LCD_COLUMNS, LCD_ROWS);
WiFiClient wifiClient;
PubSubClient mqtt(wifiClient);
unsigned long lastWifiAttempt = 0;
unsigned long lastMqttAttempt = 0;

bool doorUnlocked = false;
bool gasDanger = false;
float lastGasVoltage = 0.0;
int lastGasRaw = 0;
int lastGasDigital = HIGH;
bool gasWarmedUp = false;

float lastTemperature = NAN;
float lastHumidity = NAN;

unsigned long unlockTime = 0;
unsigned long lastSensorRead = 0;
unsigned long lastCardTime = 0;
unsigned long lcdMessageUntil = 0;
String lastCardUID = "";

// ========================================
// 4. LOCAL EVENT LOG (kept in RAM)
// ========================================

const int LOG_SIZE = 30;

struct LogEntry {
  unsigned long timeMs;   // millis() when it happened
  String text;
};

LogEntry eventLog[LOG_SIZE];
int logCount = 0;   // how many entries are stored (max LOG_SIZE)
int logNext = 0;    // where the next entry goes (oldest is overwritten)

// "hh:mm:ss" since the board started
String uptimeText(unsigned long ms) {
  unsigned long s = ms / 1000;
  char buf[12];
  snprintf(buf, sizeof(buf), "%02lu:%02lu:%02lu", s / 3600, (s / 60) % 60, s % 60);
  return String(buf);
}

void logEvent(const String &text) {
  eventLog[logNext].timeMs = millis();
  eventLog[logNext].text = text;
  logNext = (logNext + 1) % LOG_SIZE;
  if (logCount < LOG_SIZE) logCount++;
  Serial.printf("[LOG %s] %s\n", uptimeText(millis()).c_str(), text.c_str());
}

void printLog() {
  Serial.println("\n===== EVENT LOG (oldest first, time since boot) =====");
  if (logCount == 0) {
    Serial.println("(empty)");
  }
  int start = (logNext - logCount + LOG_SIZE) % LOG_SIZE;
  for (int i = 0; i < logCount; i++) {
    const LogEntry &e = eventLog[(start + i) % LOG_SIZE];
    Serial.printf("%2d. %s  %s\n", i + 1, uptimeText(e.timeMs).c_str(), e.text.c_str());
  }
  Serial.println("=====================================================");
}

// ========================================
// 4b. MQTT PUBLISH HELPERS
// ========================================

void publishJson(const char *topic, JsonDocument &doc) {
  if (!mqtt.connected()) return;   // offline: local control keeps working
  char buffer[384];
  size_t length = serializeJson(doc, buffer, sizeof(buffer));
  mqtt.publish(topic, (const uint8_t *)buffer, length, false);
}

void publishActuatorStatus(const char *reason) {
  JsonDocument doc;
  doc["device"] = DEVICE_ID;
  doc["door_unlocked"] = doorUnlocked;
  doc["reason"] = reason;
  publishJson(TOPIC_ACTUATOR, doc);
}

// ========================================
// 5. LCD
// ========================================

// Writes a full line padded with spaces, so old text is erased without flicker
void lcdLine(uint8_t row, const String &text) {
  String line = text.substring(0, LCD_COLUMNS);
  while (line.length() < LCD_COLUMNS) line += ' ';
  lcd.setCursor(0, row);
  lcd.print(line);
}

// Temporary message (door events), then back to the status screen
void lcdMessageFor(const String &line1, const String &line2, unsigned long durationMs) {
  if (gasDanger) return;   // keep the gas alert on screen
  lcdLine(0, line1);
  lcdLine(1, line2);
  lcdMessageUntil = millis() + durationMs;
}

void lcdMessage(const String &line1, const String &line2) {
  lcdMessageFor(line1, line2, LCD_MESSAGE_MS);
}

// Normal screen:  "T:25.3C H:61%"  /  "Gas:OK  LOCKED"
// Gas alert screen (takes priority): "!! GAS ALERT !!" / "Open windows!"
void lcdStatus() {
  // Gas alert always wins, even over a door message
  if (gasDanger) {
    lcdMessageUntil = 0;
    lcdLine(0, "!! GAS ALERT !!");
    lcdLine(1, "Open windows!");
    return;
  }

  if (millis() < lcdMessageUntil) return;

  String line1;
  if (isnan(lastTemperature)) {
    line1 = "T:--.-C H:--%";
  } else {
    line1 = "T:" + String(lastTemperature, 1) + "C H:" + String((int)round(lastHumidity)) + "%";
  }

  String gasText = !gasWarmedUp ? "WARM" : "OK";
  String line2 = "Gas:" + gasText + (doorUnlocked ? " DOOR OPEN" : "  LOCKED");

  lcdLine(0, line1);
  lcdLine(1, line2);
}

// ========================================
// 6. ACTUATORS
// ========================================

void lockDoor(const char *reason) {
  doorServo.write(LOCK_POSITION);
  doorUnlocked = false;
  logEvent(String("Door LOCKED (") + reason + ")");
  publishActuatorStatus(reason);
  lcdStatus();
}

void unlockDoor(const char *reason) {
  doorServo.write(UNLOCK_POSITION);
  doorUnlocked = true;
  unlockTime = millis();
  logEvent(String("Door UNLOCKED (") + reason + ")");
  publishActuatorStatus(reason);
}

void updateDoorLock() {
  if (doorUnlocked && millis() - unlockTime >= UNLOCK_DURATION) {
    lockDoor("auto_lock");
    lcdMessage("Front door", "locked again");
  }
}

// ========================================
// 7. RFID (RC522 over SPI)
// ========================================

String getCardUID() {
  String uid = "";
  for (byte i = 0; i < rfid.uid.size; i++) {
    if (rfid.uid.uidByte[i] < 0x10) uid += "0";
    uid += String(rfid.uid.uidByte[i], HEX);
    if (i < rfid.uid.size - 1) uid += " ";
  }
  uid.toUpperCase();
  return uid;
}

// Name of the resident who owns this card, or "" if the card is unknown
String residentName(const String &uid) {
  for (int i = 0; i < RESIDENT_COUNT; i++) {
    if (uid == RESIDENTS[i].uid) return String(RESIDENTS[i].name);
  }
  return "";
}

// The RC522 can lock up (loose wire, power dip when the servo moves) and then
// never sees a card again. Every 10 s, ask for its version; if it doesn't
// answer, restart it. Uses millis(), so nothing else is paused.
void checkReaderHealth() {
  static unsigned long lastCheck = 0;
  if (millis() - lastCheck < RFID_HEALTH_MS) return;
  lastCheck = millis();

  byte version = rfid.PCD_ReadRegister(MFRC522::VersionReg);
  if (version == 0x00 || version == 0xFF) {
    Serial.println("RC522: not responding - restarting reader");
    rfid.PCD_Init();
    rfid.PCD_SetAntennaGain(rfid.RxGain_max);
  }
}

void checkRFID() {
  if (!rfid.PICC_IsNewCardPresent()) return;
  if (!rfid.PICC_ReadCardSerial()) return;

  String scannedUID = getCardUID();
  rfid.PICC_HaltA();
  rfid.PCD_StopCrypto1();

  // Ignore the same card scanned again within a few seconds
  if (scannedUID == lastCardUID && millis() - lastCardTime < RFID_REPEAT_MS) {
    return;
  }
  lastCardUID = scannedUID;
  lastCardTime = millis();

  String name = residentName(scannedUID);
  bool granted = name.length() > 0;
  if (granted) {
    logEvent("Card " + scannedUID + " (" + name + ") -> ACCESS GRANTED");
  } else {
    logEvent("Card " + scannedUID + " -> ACCESS DENIED");
  }

  JsonDocument doc;
  doc["device"] = DEVICE_ID;
  doc["uid"] = scannedUID;
  doc["granted"] = granted;
  doc["name"] = granted ? name : String("unknown");
  publishJson(TOPIC_RFID, doc);

  // The LCD is inside the house: tell the residents who came in,
  // and warn them when a stranger tries a card at the front door.
  static unsigned long deniedTimes[3] = {0, 0, 0};
  if (granted) {
    lcdMessage(name + " is home", "Front door open");
    unlockDoor("rfid");
  } else {
    // remember the last 3 failed attempts
    deniedTimes[0] = deniedTimes[1];
    deniedTimes[1] = deniedTimes[2];
    deniedTimes[2] = millis();
    bool repeated = deniedTimes[0] != 0 && deniedTimes[2] - deniedTimes[0] < 60000;
    if (repeated) {
      lcdMessageFor("!! WARNING !!", "3 tries at door", LCD_WARNING_MS);
    } else {
      lcdMessageFor("Unknown card at", "the front door!", LCD_WARNING_MS);
    }
  }
}

// ========================================
// 8. SENSORS (DHT22 + MQ-9)
// ========================================

// Reads the MQ-9 and updates gasDanger (from DO only). Returns true when the alert state changed.
bool updateGas() {
  // Digital output decides the alarm
  lastGasDigital = digitalRead(MQ9_DO_PIN);

  // Analog output: information only (shown in Serial / dashboard), never triggers the alarm.
  // Average 32 samples: a single ESP32 ADC reading is noisy (+/- 50 counts)
  long rawSum = 0;
  long mvSum = 0;
  for (int i = 0; i < 32; i++) {
    rawSum += analogRead(MQ9_AO_PIN);
    mvSum += analogReadMilliVolts(MQ9_AO_PIN);
    delayMicroseconds(100);
  }
  lastGasRaw = rawSum / 32;                                            // 0-4095
  lastGasVoltage = (mvSum / 32.0) / 1000.0 * GAS_DIVIDER_RATIO;        // volts at the sensor's AO pin

  bool wasWarm = gasWarmedUp;
  gasWarmedUp = millis() >= GAS_WARMUP_MS;
  if (gasWarmedUp && !wasWarm) {
    logEvent(String("MQ-9 warmed up (DO ") + (lastGasDigital == GAS_TRIGGER_LEVEL ?
             "= GAS - turn the blue screw until the DO LED is off)" : "= clean air)"));
  }

  // Alarm = DO pin at the trigger level (after warm-up)
  bool wantDanger = gasWarmedUp && lastGasDigital == GAS_TRIGGER_LEVEL;

  // Only switch after the new state holds for several checks in a row
  static int confirmCount = 0;
  if (wantDanger == gasDanger) {
    confirmCount = 0;
    return false;
  }
  if (++confirmCount < GAS_CONFIRM_CHECKS) {
    return false;
  }
  confirmCount = 0;
  gasDanger = wantDanger;
  logEvent(String("*** GAS ") + (gasDanger ? "DETECTED" : "CLEARED") + " (DO " +
           (lastGasDigital == HIGH ? "HIGH" : "LOW") + ") ***");
  return true;
}

void printStatus() {
  Serial.println("\n--- SENSORS ---");
  if (isnan(lastTemperature)) {
    Serial.println("DHT22 read error!");
  } else {
    Serial.printf("Temperature: %.1f C | Humidity: %.1f %%\n", lastTemperature, lastHumidity);
  }
  const char *gasNote = !gasWarmedUp ? " | warming up" : (gasDanger ? " | WARNING: GAS DETECTED" : "");
  Serial.printf("MQ-9: DO %s (%s)%s | AO %.2f V (info only)\n",
                lastGasDigital == HIGH ? "HIGH" : "LOW",
                lastGasDigital == GAS_TRIGGER_LEVEL ? "gas" : "clean air",
                gasNote, lastGasVoltage);
  Serial.printf("Door: %s\n", doorUnlocked ? "UNLOCKED" : "LOCKED");
  Serial.printf("WiFi: %s | MQTT: %s\n",
                WiFi.status() == WL_CONNECTED ? WiFi.localIP().toString().c_str() : "not connected",
                mqtt.connected() ? "connected" : "not connected");
}

void readSensors() {
  float temperature = dht.readTemperature();
  float humidity = dht.readHumidity();
  bool dhtOk = !isnan(temperature) && !isnan(humidity);
  if (dhtOk) {
    lastTemperature = temperature;
    lastHumidity = humidity;
  }

  printStatus();
  lcdStatus();

  // Field names match the web app (sensors.js) and mqtt_to_influx.py
  JsonDocument doc;
  doc["device"] = DEVICE_ID;
  if (dhtOk) {
    doc["temperature"] = round(temperature * 10) / 10.0;
    doc["humidity"] = round(humidity * 10) / 10.0;
  }
  doc["gas_raw"] = lastGasRaw;
  doc["gas_voltage"] = round(lastGasVoltage * 100) / 100.0;           // info only
  doc["gas_detected_do"] = lastGasDigital == GAS_TRIGGER_LEVEL;      // raw DO reading
  doc["gasDanger"] = gasDanger;
  doc["gas_warmed_up"] = gasWarmedUp;
  doc["door_unlocked"] = doorUnlocked;
  publishJson(TOPIC_ENV, doc);
}

// ========================================
// 8b. WIFI + MQTT (non-blocking reconnect)
// ========================================

void onMqttMessage(char *topic, byte *payload, unsigned int length) {
  JsonDocument doc;
  if (deserializeJson(doc, payload, length)) {
    Serial.println("MQTT: ignored non-JSON command");
    return;
  }

  if (strcmp(topic, TOPIC_DOOR_SET) == 0) {
    const char *action = doc["action"] | "";
    if (strcmp(action, "unlock") == 0) {
      lcdMessage("Door opened", "from the app");
      unlockDoor("remote");
    } else if (strcmp(action, "lock") == 0) {
      lockDoor("remote");
    }
  }
}

void maintainConnections() {
  unsigned long now = millis();

  if (WiFi.status() != WL_CONNECTED) {
    // Joining can take several seconds, so only restart the attempt every 15 s
    if (lastWifiAttempt == 0 || now - lastWifiAttempt >= 3 * RECONNECT_INTERVAL) {
      lastWifiAttempt = now;
      Serial.println("WiFi: connecting...");
      WiFi.disconnect();
      WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    }
    return;
  }

  if (!mqtt.connected()) {
    if (lastMqttAttempt == 0 || now - lastMqttAttempt >= RECONNECT_INTERVAL) {
      lastMqttAttempt = now;
      Serial.printf("MQTT: connecting to %s:%d (WiFi IP %s)...\n",
                    MQTT_HOST, MQTT_PORT, WiFi.localIP().toString().c_str());
      if (mqtt.connect(DEVICE_ID, MQTT_USER, MQTT_PASS)) {
        logEvent("MQTT connected");
        mqtt.subscribe(TOPIC_DOOR_SET);
        publishActuatorStatus("boot");
      } else {
        Serial.printf("MQTT: failed, state %d (retry in 5 s)\n", mqtt.state());
      }
    }
    return;
  }

  mqtt.loop();
}

// ========================================
// 9. SERIAL COMMANDS (type in the Serial Monitor)
// ========================================

void handleSerialCommands() {
  if (!Serial.available()) return;

  String cmd = Serial.readStringUntil('\n');
  cmd.trim();
  cmd.toLowerCase();
  if (cmd.length() == 0) return;

  if (cmd == "log") {
    printLog();
  } else if (cmd == "status") {
    printStatus();
  } else if (cmd == "unlock") {
    lcdMessage("Front door open", "(manual)");
    unlockDoor("serial");
  } else if (cmd == "lock") {
    lockDoor("serial");
  } else if (cmd == "clear") {
    logCount = 0;
    logNext = 0;
    Serial.println("Event log cleared");
  } else {
    Serial.println("Commands: log | status | unlock | lock | clear");
  }
}

// ========================================
// 10. SETUP
// ========================================

void setup() {
  Serial.begin(115200);
  Serial.setTimeout(50);
  delay(200);

  pinMode(MQ9_DO_PIN, INPUT);
  analogReadResolution(12);
  analogSetPinAttenuation(MQ9_AO_PIN, ADC_11db);   // 0-3.3 V range

  dht.begin();

  doorServo.setPeriodHertz(50);
  doorServo.attach(SERVO_PIN, 500, 2400);
  doorServo.write(LOCK_POSITION);

  // LCD on I2C (GPIO16/17). Wire must start on these pins before lcd.init().
  Wire.begin(LCD_SDA_PIN, LCD_SCL_PIN);
  lcd.init();
  lcd.backlight();
  lcdLine(0, "Smart Home");
  lcdLine(1, "Starting...");

  // RC522 on SPI
  SPI.begin(SPI_SCK_PIN, SPI_MISO_PIN, SPI_MOSI_PIN, RFID_SS_PIN);
  rfid.PCD_Init();
  rfid.PCD_SetAntennaGain(rfid.RxGain_max);   // longer read range
  delay(100);
  byte version = rfid.PCD_ReadRegister(MFRC522::VersionReg);

  Serial.println("\n============================");
  Serial.println("   SMART HOME ESP32 NODE");
  Serial.println("============================");

  if (version == 0x00 || version == 0xFF) {
    Serial.println("WARNING: RC522 NOT DETECTED - check SPI wiring and 3.3V power");
    lcdLine(1, "RFID not found!");
    delay(2000);
  } else {
    Serial.printf("RC522: ready (firmware 0x%02X)\n", version);
  }

  Serial.println("LCD: ready (I2C 16/17)");
  Serial.println("DHT22: ready");
  Serial.println("MQ-9: warming up (~1 min), digital (DO) detection");
  Serial.println("Servo: ready");
  Serial.println("Commands: log | status | unlock | lock | clear");

  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setCallback(onMqttMessage);
  mqtt.setBufferSize(512);
  mqtt.setSocketTimeout(2);   // a failed connect blocks at most ~2 s

  logEvent("Board started");
  lcdStatus();
  Serial.println("\nScan your RFID card...");
}

// ========================================
// 11. MAIN LOOP
// ========================================

void loop() {
  maintainConnections();
  handleSerialCommands();
  checkReaderHealth();
  checkRFID();
  updateDoorLock();

  // Check the MQ-9 every 0.5 s. When gas appears or clears,
  // update the screen immediately instead of waiting up to 5 s.
  static unsigned long lastGasCheck = 0;
  if (millis() - lastGasCheck >= 500) {
    lastGasCheck = millis();
    if (updateGas()) {
      lastSensorRead = millis();
      readSensors();
    }
  }

  if (millis() - lastSensorRead >= SENSOR_INTERVAL) {
    lastSensorRead = millis();
    readSensors();
  }

  // Return to the status screen once a message has expired
  static bool messageShown = false;
  if (millis() < lcdMessageUntil) {
    messageShown = true;
  } else if (messageShown) {
    messageShown = false;
    lcdStatus();
  }
}
