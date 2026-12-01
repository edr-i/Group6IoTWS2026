#include <Arduino.h>
#include <Wire.h>

#include "sensor.h"
#include "relay.h"
#include "wifi_manager.h"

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
    
    sensor::Measurements data = sensor::read();

    Serial.printf("Voltage: %.2f V\n", data.voltage);
    Serial.printf("Current: %.2f mA\n", data.current);
    Serial.printf("Power: %.2f mW\n", data.power);

    relay::setState(!relay::getState());

    wifi_manager::update();

    delay(1000);
}