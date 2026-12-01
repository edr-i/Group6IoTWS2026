#include <Arduino.h>
#include <Wire.h>
#include <Adafruit_INA219.h>

#include "sensor.h"

namespace sensor {
    Adafruit_INA219 ina219;

    bool begin() {
        Serial.println("Initializing INA219...");

        if(!ina219.begin(&Wire)) {
            Serial.println("INA219 not found!");
            return false;
        }

        Serial.println("INA219 initialized!");
        return true;
    }

    Measurements read() {
        Measurements data;

        data.voltage = ina219.getBusVoltage_V();
        data.current = ina219.getCurrent_mA();
        data.power = ina219.getPower_mW();

        return data;
    }
}