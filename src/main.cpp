#include <Arduino.h>

#ifdef TRANSPORT_BLE
#include <BLEDevice.h>
#include <BLEServer.h>
#include <BLEUtils.h>
#include <BLE2902.h>
#define SIM_MODE 0
#else
#define SIM_MODE 1
#endif

const int PIN_A = 34;
const int PIN_B = 35;
const int LED_PIN = 4;
const unsigned long PERIOD_MS = 15000;

float simOverrideA = -1.0;
float simOverrideB = -1.0;

unsigned long lastSample = 0;
unsigned long seq = 0;
String line;
bool overflow = false;
String lastCmdId = "";

#ifdef TRANSPORT_BLE
#define SERVICE_UUID "4fafc201-1fb5-459e-8fcc-c5c9c331914b"
#define TEL_UUID     "beb5483e-36e1-4688-b7f5-ea07361b26a8"
#define CMD_UUID     "beb5483e-36e1-4688-b7f5-ea07361b26a9"
#define ACK_UUID     "beb5483e-36e1-4688-b7f5-ea07361b26aa"

BLECharacteristic *telChar = nullptr;
BLECharacteristic *ackChar = nullptr;
volatile bool bleConnected = false;
String pendingCmd;
volatile bool hasPending = false;

class SrvCb : public BLEServerCallbacks {
  void onConnect(BLEServer *s) override { bleConnected = true; }
  void onDisconnect(BLEServer *s) override {
    bleConnected = false;
    BLEDevice::getAdvertising()->start();
  }
};

class CmdCb : public BLECharacteristicCallbacks {
  void onWrite(BLECharacteristic *c) override {
    auto v = c->getValue();
    String s;
    for (size_t i = 0; i < v.length(); i++) s += (char)v[i];
    if (!hasPending && s.length() <= 48) {
      pendingCmd = s;
      hasPending = true;
    }
  }
};
#endif

float readIndex(int pin) {
#if SIM_MODE
  if (pin == PIN_A && simOverrideA >= 0) return simOverrideA;
  if (pin == PIN_B && simOverrideB >= 0) return simOverrideB;
  long sum = 0;
  for (int i = 0; i < 16; i++) { sum += analogRead(pin); delay(1); }
  return (sum / 16.0) / 4095.0 * 100.0;
#else
  int mn = 4095, mx = 0;
  unsigned long t = millis();
  while (millis() - t < 50) {
    int v = analogRead(pin);
    if (v < mn) mn = v;
    if (v > mx) mx = v;
  }
  return (mx - mn) / 4095.0 * 100.0;
#endif
}

void emitTelemetry(const String &l) {
  Serial.println(l);
#ifdef TRANSPORT_BLE
  if (bleConnected && telChar) {
    telChar->setValue((uint8_t *)l.c_str(), l.length());
    telChar->notify();
  }
#endif
}

void emitAck(const String &l) {
  Serial.println(l);
#ifdef TRANSPORT_BLE
  if (bleConnected && ackChar) {
    ackChar->setValue((uint8_t *)l.c_str(), l.length());
    ackChar->notify();
  }
#endif
}

void sendSample(const char *zone, int pin) {
  String l = "S," + String(++seq) + "," + zone + "," + String(readIndex(pin), 2);
  emitTelemetry(l);
}

void handleLine(const String &l) {
#if SIM_MODE
  String diag = l;
  diag.trim();
  if (diag == "AUTO") {
    simOverrideA = -1.0;
    simOverrideB = -1.0;
    Serial.println("[DIAG] Auto ADC mode");
    return;
  }
  if (diag.startsWith("A=") || diag.startsWith("B=")) {
    String text = diag.substring(2);
    bool valid = text.length() > 0;
    bool hasDigit = false;
    bool hasDot = false;
    for (unsigned int i = 0; i < text.length(); i++) {
      char ch = text.charAt(i);
      if (ch >= '0' && ch <= '9') {
        hasDigit = true;
      } else if (ch == '.' && !hasDot) {
        hasDot = true;
      } else {
        valid = false;
      }
    }
    float value = valid && hasDigit ? text.toFloat() : -1.0;
    if (!valid || !hasDigit || value < 0 || value > 100) {
      Serial.println("[DIAG] Invalid value");
      return;
    }
    if (diag.charAt(0) == 'A') {
      simOverrideA = value;
      Serial.print("[DIAG] Zone A override = ");
    } else {
      simOverrideB = value;
      Serial.print("[DIAG] Zone B override = ");
    }
    Serial.println(value);
    return;
  }
#endif
  if (!l.startsWith("C,")) return;
  int comma = l.indexOf(',', 2);
  if (comma <= 2) return;
  String id = l.substring(2, comma);
  String bit = l.substring(comma + 1);
  bit.trim();
  if (id.length() > 24 || !(bit == "0" || bit == "1")) return;
  if (id != lastCmdId) {
    digitalWrite(LED_PIN, bit == "1" ? HIGH : LOW);
    lastCmdId = id;
  }
  emitAck("A," + id + ",applied");
}

void setup() {
  Serial.begin(115200);
  pinMode(LED_PIN, OUTPUT);
  digitalWrite(LED_PIN, LOW);
#ifdef TRANSPORT_BLE
  BLEDevice::init("NoiseNode");
  BLEDevice::setMTU(185);
  BLEServer *server = BLEDevice::createServer();
  server->setCallbacks(new SrvCb());
  BLEService *svc = server->createService(SERVICE_UUID);
  telChar = svc->createCharacteristic(TEL_UUID, BLECharacteristic::PROPERTY_NOTIFY);
  telChar->addDescriptor(new BLE2902());
  ackChar = svc->createCharacteristic(ACK_UUID, BLECharacteristic::PROPERTY_NOTIFY);
  ackChar->addDescriptor(new BLE2902());
  BLECharacteristic *cmdChar = svc->createCharacteristic(CMD_UUID, BLECharacteristic::PROPERTY_WRITE);
  cmdChar->setCallbacks(new CmdCb());
  svc->start();
  BLEAdvertising *adv = BLEDevice::getAdvertising();
  adv->addServiceUUID(SERVICE_UUID);
  adv->setScanResponse(true);
  BLEDevice::startAdvertising();
#endif
}

void loop() {
  if (millis() - lastSample >= PERIOD_MS) {
    lastSample = millis();
    sendSample("A", PIN_A);
    sendSample("B", PIN_B);
  }
#ifdef TRANSPORT_BLE
  if (hasPending) {
    String c = pendingCmd;
    hasPending = false;
    handleLine(c);
  }
#endif
  while (Serial.available()) {
    char ch = Serial.read();
    if (ch == '\n') {
      if (!overflow) handleLine(line);
      line = "";
      overflow = false;
    } else if (ch != '\r') {
      if (line.length() < 48) line += ch;
      else overflow = true;
    }
  }
}
