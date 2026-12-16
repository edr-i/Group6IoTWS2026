#include <Arduino.h>
#include "relay.h"

namespace relay {
    constexpr uint8_t RELAY_PIN = 25;

    bool relay_state = false;

    void begin() {
        pinMode(RELAY_PIN, OUTPUT);
        setState(false);
    }

    void setState(bool state) {
        uint8_t SIGNAL = state ? HIGH : LOW;
        digitalWrite(RELAY_PIN, SIGNAL);
        relay_state = state;
    }

    bool getState() {
        return relay_state;
    }
}