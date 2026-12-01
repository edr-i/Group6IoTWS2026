#include "i2c_bus.h"

#include <Arduino.h>
#include <Wire.h>

#include "node_config.h"

namespace i2c_bus
{

  void begin()
  {
    Wire.begin(node_config::kI2cSdaPin, node_config::kI2cSclPin);
    Serial.printf("I2C started (SDA=%d, SCL=%d)\n", node_config::kI2cSdaPin,
                  node_config::kI2cSclPin);
  }

  // A scanner is useful while the INA219 is not available. It only probes the
  // low-voltage I2C bus; it does not drive any output pins.
  void scan()
  {
    unsigned int found = 0;
    for (uint8_t address = 1; address < 127; ++address)
    {
      Wire.beginTransmission(address);
      if (Wire.endTransmission() == 0)
      {
        Serial.printf("I2C device at 0x%02X\n", address);
        ++found;
      }
    }
    if (found == 0)
    {
      Serial.println("No I2C devices found (expected until a sensor is connected)");
    }
  }

} // namespace i2c_bus
