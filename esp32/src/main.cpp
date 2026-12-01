#include <Arduino.h>
#include <Wire.h>

#include "sensor.h"
#include "relay.h"
#include "wifi_manager.h"
#include "coap_server.h"

void setup() {
    Serial.begin(115200);

    Wire.begin(SDA, SCL, 100000);

    if(!sensor::begin()) {
        Serial.println("Sensor initialization failed!");
    }

    relay::begin();

    wifi_manager::begin();


    Serial.println("ESP32 initialized!");
}

void loop() {
    
    wifi_manager::update();

    static bool coap_started = false;

    if (wifi_manager::isConnected() && !coap_started) {
        coap_started = coap_server::begin();
    }

    coap_server::update();
}