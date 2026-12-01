#include <Arduino.h>
#include <WiFi.h>
#include <WiFiUdp.h>

#include <PulseCoAP.h>
#include <PulseCoAPTransportArduinoUDP.h>

#include "coap_server.h"
#include "relay.h"
#include <cstring>

namespace coap_server {
    using namespace pulsecoap;

    WiFiUDP udp;
    ArduinoUdpTransport transport(udp);

    pulsecoap::Server server(transport);

    bool started = false;

    void handleHello(const Request& req, Response& res, void* context) {
        Serial.println("Received GET /hello");

        res.code = Code::Content;
        res.setPayload("Hello from ESP32!");
    }

    void handleRelay(const Request& req, Response& res, void* context) {

        if (req.method == Code::Get) {

            const char* payload = relay::getState() ? "ON" : "OFF";
            Serial.printf("GET request /relay -> %s\n", payload);

            res.code = Code::Content;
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

            Serial.printf("PUT request /relay -> %s\n", relay::getState());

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
            "/hello",
            MethodGet,
            handleHello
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
}
