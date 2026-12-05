#include <Arduino.h>
#include <Wire.h>

#include "sensor.h"
#include "relay.h"
#include "wifi_manager.h"
#include "coap_server.h"

constexpr unsigned long SENSOR_INTERVAL_MS = 1000;
constexpr unsigned long WIFI_CHECK_INTERVAL_MS = 1000;
constexpr unsigned long OBSERVE_INTERVAL_MS = 3000;

unsigned long lastSensorMeasurement = 0;
unsigned long lastWifiCheck = 0;
unsigned long lastObserveNotification = 0;

bool sensor_ready = false;
bool coap_started = false;

void setup() {
    Serial.begin(115200);

    Wire.begin(SDA, SCL, 100000);

    sensor_ready = sensor::begin();
    sensor_ready = true;

    relay::begin();

    wifi_manager::begin();


    Serial.println("ESP32 initialized!");
}

void loop() {
    
    unsigned long now = millis();

    if (coap_started) {
        coap_server::update();
    }

    if (now - lastWifiCheck >= WIFI_CHECK_INTERVAL_MS) {
        lastWifiCheck = now;

        wifi_manager::update();

        if (wifi_manager::isConnected() && !coap_started) {
            coap_started = coap_server::begin();
        }
    }

    if (sensor_ready && now - lastSensorMeasurement >= SENSOR_INTERVAL_MS) {
        float deltaTime = (now - lastSensorMeasurement) / 1000.0f;

        lastSensorMeasurement = now;

        sensor::Measurements data = sensor::read();

        sensor::updateEnergy(data, deltaTime);

        if (coap_started && now - lastObserveNotification >= OBSERVE_INTERVAL_MS) {
            lastObserveNotification = now;
            coap_server::notifyPower(10.0);
        }
    }

    delay(1);
}