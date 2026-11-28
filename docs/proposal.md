# Proposal

## Hardware List

| Component | Qty. | Purpose |
|---|---:|---|
| ESP32 DevKit V1 | 3 | Controller and CoAP server per node |
| INA219 current/voltage sensor (I²C) | 3 | Measures current and voltage |
| 5 V relay module | 3 | Switches low-voltage DC loads |
| 5 V / 12 V DC load | 3 | Test load (e.g. fan or lamp) |
| PIR motion sensor HC-SR501 | 1 | Room occupancy detection |
| Plug-in power meter | 1 | Reference measurement (borrowed) |
| Raspberry Pi 5 (16 GB) | 1 | Central coordinator and edge processing |
| microSD card (32 GB) | 1 | Raspberry Pi storage |
| USB-C power supply (27 W) | 1 | Raspberry Pi power supply |
| Breadboard, jumper wires, USB cables | As needed | Prototyping and connections |

## Architecture

Each of the three nodes consists of an ESP32 connected to an INA219 current/voltage sensor via I²C and a 5 V relay module via GPIO. The ESP32 measures the power consumption of a connected 5 V or 12 V DC load, accumulates energy consumption and controls the load through the relay. Each ESP32 runs a CoAP server exposing `/power` (observable), `/energy`, `/relay` (PUT on/off) and `/config` endpoints, which are accessed by the Raspberry Pi over Wi-Fi.