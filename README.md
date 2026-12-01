# IoT WS2026 - Group 6
## Members
- Edri Kopliku (@edr-i)
- Ghada Ahmed
- Razdobreev Anatolii
- Moritz Taferner


## proposal

- Edri: Edge
- Ghada: Agent
- Anatolii: Network
- Moritz: Node

## ESP32 firmware

The ESP32 PlatformIO project lives in [esp32/](esp32/). It has three build
environments (`node1`, `node2`, `node3`) that share the same firmware source and
set a per-node ID. The current hardware list names three ESP32 DevKit V1 boards,
so the shared board target is appropriate if all three are that model. The
firmware starts and scans I2C; sensor measurement and the CoAP server remain to
be implemented. See [ESP32 setup](esp32/README.md) for build and flashing
instructions.

Hardware list - Moritz

Scenario - Edri

Architecture - together
