# ESP32 firmware setup

## Set up on a new computer

1. Clone the repository.
2. Install **PlatformIO IDE** in VS Code and accept the workspace extension
   recommendations, including **Microsoft C/C++**.
3. In VS Code, choose **File → Open Folder…** and open the repository's `esp32/`
   directory (the directory containing `platformio.ini`).
4. Open **PlatformIO: New Terminal** and run `pio run -e node1` once. The first
   run downloads the ESP32 platform, Arduino framework, and toolchain. PlatformIO
   then creates local build and IntelliSense metadata for that machine.

Build artifacts and generated VS Code compiler metadata are intentionally
ignored by Git. Each computer generates them locally; do not copy the existing
`.pio/` or generated `.vscode/c_cpp_properties.json` from another computer.

To flash a board after setup, connect it by USB and run:

```sh
pio run -e node1 -t upload
```

Use `node2` or `node3` for the other node identity. All environments compile
the same source for an ESP32 DevKit V1.

This PlatformIO project targets three ESP32 DevKit V1 nodes using one shared
firmware source tree. It starts the I2C bus on the common DevKit V1 pins (SDA
GPIO 21, SCL GPIO 22) and scans for attached devices. The INA219 is not required
to build or flash. The CoAP module is an integration point only; network access
is intentionally not enabled until the Wi-Fi and Pi-only access policy are
known. There is no relay control in this scaffold.

## Install PlatformIO

The easiest route is to install **Visual Studio Code** and its **PlatformIO
IDE** extension. Alternatively, install PlatformIO Core (`pio`) using its
official installer. The first build downloads the ESP32 platform and Arduino
framework, so it needs internet access.

When `esp32/` is opened as the VS Code folder, PlatformIO generates a local
C/C++ configuration with the ESP32 and Arduino include paths. Run a build once
to initialize it. The generated configuration is machine-specific and ignored
by Git, so each computer generates its own.

## Flash and view output

Open the `esp32/` directory as the VS Code folder for PlatformIO IDE support.
From a terminal, either `cd esp32` first or pass `-d esp32` to PlatformIO:

PlatformIO uses `include/` as the project's header directory; its compiler flags
also add that directory so local headers resolve in both builds and IntelliSense.

```sh
pio run -e node1
pio run -e node2
pio run -e node3
pio device list
pio run -e node1 -t upload --upload-port PORT
pio device monitor --port PORT --baud 115200
```

Replace `PORT` with the device shown by `pio device list` (often `/dev/ttyUSB0`
or `/dev/ttyACM0` on Linux, and `COM3` or similar on Windows). Close the serial
monitor before uploading. Some ESP32 boards require holding **BOOT** while the
upload starts; release it once uploading begins. If Linux reports permission
denied for the serial port, the user may need access to the system's serial
device group and a new login session.

The build environments differ only by `NODE_ID` (`node-1`, `node-2`, or
`node-3`). Use the matching environment when flashing each board. This gives
each device a stable identity while keeping behavior and firmware identical.
You can change pin assignments in `include/node_config.h` if the wiring differs.

At startup the serial monitor reports the node ID and any I2C addresses found.
With no sensor attached, “No I2C devices found” is expected.

## Planned modules

- `src/i2c_bus.cpp`: I2C initialization and bus scan; INA219 measurement code
  can be added here when the sensor and its wiring are available.
- `src/coap_server.cpp`: CoAP server integration point. The endpoint contract
  is `/power` (Observe), `/energy`, `/relay` (PUT on/off), and `/config`.
  Wi-Fi and CoAP transport are not enabled yet because credentials and the
  Pi-only network access rules have not been provided.

## Board connection safety

For this first check, connect only the ESP32 by USB. Do not connect a bare
current sensor or relay to any mains conductor. Future current measurements
will use an INA219 on a low-voltage bench supply or metering provided by a
ready-made, certified smart plug. Any switching demo will use a low-voltage
load (or this LED stand-in).

# Finding the ESP32 IP Address (Ubuntu)

### Step 1: Identify the local network

Run:

```bash
ip route
```

Note the local subnet, e.g. `172.20.10.0/28`, and your laptop's IP address (`src`).

### Step 2: Scan for connected devices

Install Nmap if necessary:

```bash
sudo apt install nmap
```

Scan the local network:

```bash
sudo nmap -sn 172.20.10.0/28
```

The output lists discovered devices and their IP addresses. Use the ESP32's IP address for CoAP communication.