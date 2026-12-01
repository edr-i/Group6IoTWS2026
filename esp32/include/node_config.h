#pragma once

#include <stdint.h>

#ifndef NODE_ID
#define NODE_ID "node-1"
#endif

namespace node_config {
inline constexpr char kNodeId[] = NODE_ID;

// Standard ESP32 DevKit V1 I2C pins. Override these if the board variant or
// wiring uses different pins.
inline constexpr int kI2cSdaPin = 21;
inline constexpr int kI2cSclPin = 22;
inline constexpr uint32_t kSerialBaud = 115200;
} // namespace node_config

