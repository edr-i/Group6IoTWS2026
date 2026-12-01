#pragma once

#include <Arduino.h>

namespace wifi_manager {
    bool begin();
    bool isConnected();
    void update();
    String getIPAddress();
}