#include <Arduino.h>

#include "coap_server.h"
#include "i2c_bus.h"
#include "node_config.h"

void setup()
{
  Serial.begin(node_config::kSerialBaud);
  delay(300);
  Serial.printf("\nESP32 node scaffold: %s\n", node_config::kNodeId);
  Serial.println("No relay or mains wiring is used.");

  i2c_bus::begin();
  i2c_bus::scan();
  coap_server::begin();
}

void loop() { coap_server::poll(); }
