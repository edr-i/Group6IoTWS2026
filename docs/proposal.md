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

## Agent

An MCP server on the Raspberry Pi exposes read_power, read_waste, estimate_savings, switch_off and schedule over the team's MQTT topics. The allow-list of outlets and the rule "only outlets in standby while the room is empty" are enforced in the server, not in the prompt. kWh and euros are computed by estimate_savings, not by the model. The outlet list and today's energy figures are exposed as a resource.

A LangGraph agent (MCP client) answers "what can we switch off tonight?" with a proposal citing kWh and euros. A person approves, edits or rejects every switch_off and schedule (interrupt) before anything runs. A step limit bounds the loop, and a kill switch that is not a tool (a systemd stop) halts the agent. Tests use a scripted model.

Interfaces: reads <outlet>/power, <outlet>/relay, edge/waste/<outlet>, edge/presence; publishes <outlet>/relay/set and edge/schedule.

Measurements: for the local LFM2.5-1.2B (llama.cpp on the Pi) and a cloud model, tokens per second, latency per diagnosis, and the share of malformed or wrong tool calls over at least 20 runs; plus kWh saved over one week of proposals
