#include <Arduino.h>
#include <WiFi.h>

#include "wifi_manager.h"
#include "secrets.h"

namespace wifi_manager {
    bool was_connected = false;

    bool begin() {
        WiFi.mode(WIFI_STA);
        WiFi.setAutoReconnect(true);

        Serial.println("Connecting to WiFi...");
        WiFi.begin(WIFI_SSID, WIFI_PASSWORD);

        return true;
    }

    bool isConnected() {
        return WiFi.status() == WL_CONNECTED;
    }

    void update() {
        if (isConnected() && !was_connected) {
            Serial.println("WiFi connected!");
            Serial.println(WiFi.localIP());

            was_connected = true;
        }

        if (!isConnected() && was_connected) {
            Serial.println("WiFi connection lost!");

            was_connected = false;
        }
    }

    String getIPAddress() {
        return isConnected() ? WiFi.localIP().toString() : "";
    }
}