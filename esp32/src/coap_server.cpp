#include <Arduino.h>
#include <WiFi.h>
#include <WiFiUdp.h>

#include <PulseCoAP.h>
#include <PulseCoAPTransportArduinoUDP.h>

#include "coap_server.h"
#include "relay.h"
#include "sensor.h"
#include "config.hpp"
#include <cstring>

namespace coap_server {
    using namespace pulsecoap;

    WiFiUDP udp;
    ArduinoUdpTransport transport(udp);

    pulsecoap::Server server(transport);

    bool started = false;

    void handlePower(const Request& req, Response& res, void* context) {
        Serial.println("Received GET /power");

        sensor::Measurements data = sensor::read();
        char buffer[32];

        snprintf(buffer, sizeof(buffer), "{\"power_w\": %.6f}", data.power / 1000.0f);

        res.code = Code::Content;
        res.contentFormat = ContentFormat::Json;
        res.setPayload(buffer);
    }

    void handleEnergy(const Request& req, Response& res, void* context) {
        Serial.println("Received GET /energy");

        char buffer[32];

        snprintf(buffer, sizeof(buffer), "{\"energy_wh\": %.6f}", sensor::getEnergy() / 1000.0f);

        res.code = Code::Content;
        res.contentFormat = ContentFormat::Json;
        res.setPayload(buffer);
    }

    void handleConfig(const Request& req, Response& res, void* context) {
        Serial.println("Received GET /config");

        char buffer[128];
        snprintf(
            buffer,
            sizeof(buffer),
            "{\"node_id\":\"%s\",\"sample_interval_ms\":%lu,\"observe_interval_ms\":%lu,\"sensor_enabled\":%s}",
            config::NODE_ID_VALUE,
            config::SAMPLE_INTERVAL_MS,
            config::OBSERVE_INTERVAL_MS,
            config::SENSOR_ENABLED ? "true" : "false"
        );

        res.code = Code::Content;
        res.contentFormat = ContentFormat::Json;
        res.setPayload(buffer);
    }

    void handleRelay(const Request& req, Response& res, void* context) {

        if (req.method == Code::Get) {

            const char* payload = relay::getState() ? "ON" : "OFF";
            Serial.printf("GET request /relay -> %s\n", payload);

            res.code = Code::Content;
            res.contentFormat = ContentFormat::TextPlain;
            res.setPayload(payload);

            return;
        }

        if (req.method == Code::Put) {

            const uint8_t* payload = req.payload();
            size_t length = req.payloadLength();

            

            if (length == 2 && memcmp(payload, "ON", 2) == 0) {
                relay::setState(true);

            } else if (length == 3 && memcmp(payload, "OFF", 3) == 0) {
                relay::setState(false);

            } else {
                res.code = Code::BadRequest;
                return;
            }

            Serial.printf("PUT request /relay -> %s\n", relay::getState() ?  "ON" : "OFF");

            res.code = Code::Changed;
        }
    }

    bool begin() {
        if (!WiFi.isConnected()) {
            Serial.println("Cannot start CoAP: WiFi not connected!");
            return false;
        }

        Serial.println("Starting CoAP server...");

        server.addResource(
            "/power",
            MethodGet,
            handlePower,
            nullptr,
            true
        );

        server.addResource(
            "/energy",
            MethodGet,
            handleEnergy
        );

        server.addResource(
            "/config",
            MethodGet,
            handleConfig
        );

        server.addResource(
            "/relay",
            MethodGet | MethodPut,
            handleRelay
        );

        server.begin();

        started = true;

        Serial.println("CoAP server started!");
        Serial.println("Listiening on UDP port 5683");

        return true;
    }

    void update() {
        if (started) {
            server.poll(millis());
        }
    }

    void notifyPower(float power_mW) {
        if (server.observerCount() == 0) return;

        char buffer[32];

        snprintf(buffer, sizeof(buffer), "{\"power_w\": %.6f}", power_mW / 1000.0f);

        Serial.printf("[Observe] Payload: %s\n", buffer);

        bool success = server.notify(
            "/power",
            reinterpret_cast<const uint8_t*>(buffer),
            strlen(buffer),
            ContentFormat::Json,
            true
        );

        Serial.printf(
            "[Observe] Result: %s | Observers: %u\n",
            success ? "OK" : "FAILED",
            server.observerCount()
        );
    }
}
