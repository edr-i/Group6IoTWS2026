#include "coap_server.h"

#include <Arduino.h>

namespace coap_server {

void begin() {
  Serial.println("CoAP server not configured yet (Wi-Fi/access policy pending)");
}

void poll() {
  // The chosen CoAP implementation will be serviced here from loop().
}

} // namespace coap_server

