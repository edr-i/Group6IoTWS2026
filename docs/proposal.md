# Proposal

- Edri: Edge
- Ghada: Agent
- Anatolii: Network
- Moritz: Node

## Scenario

The benches in Gußhaus’ electrical engineering labs might be empty at night, but not entirely off: chargers, measuring instruments and soldering tools sit in standby. Drawing around 20W for 14 hours at night, one bench wastes around 100 kWh a year, which equates to around 24 euros. Multiply it by hundreds of students and it’s clear why a system that measures the power of every outlet and proposes to switch devices off if no one is in the room would be helpful.

## Architecture

<img src="images/architecture.png" alt="Architecture Overview" width="500"/>

The system has three parts: sensor nodes on the bench, a Raspberry Pi 5 that acts as gateway and edge, and a cloud MQTT broker outside the building.

Each of the three nodes is an ESP32 connected to an INA219 current/voltage sensor via I²C and a 5 V relay module via GPIO. It measures the power of a 5 V or 12 V DC load, accumulates its energy and switches the load through the relay. Each ESP32 runs a CoAP server with the resources `/power` (observable), `/energy`, `/relay` (PUT on/off) and `/config`, which only the Raspberry Pi accesses over Wi-Fi.

The Raspberry Pi observes `/power` on every node with CoAP Observe and forwards the real-time readings to a local MQTT broker (Mosquitto), where they become available to the edge and agent components as MQTT topics. In the other direction, it translates relay commands published on MQTT into CoAP PUT requests to the nodes. The Pi is therefore the single point where the two protocols meet: CoAP towards the constrained devices, MQTT for everything that consumes the data.

The edge component subscribes to these readings and integrates them into energy per outlet per hour. A standby-waste rule flags an outlet on `edge/waste/<outlet>` when it has drawn power in its standby band (scaled to our low-voltage loads, e.g. 0.2–2 W) for more than two hours while the PIR sensor reports an empty room (`edge/presence`), and a nightly summary reports energy, standby hours and waste per outlet.

The agent builds on these topics. An MCP server on the Pi exposes `read_power`, `read_waste`, `estimate_savings`, `switch_off` and `schedule`, plus the outlet list and today's energy figures as a resource. The allow-list of outlets and the rule that only standby outlets in an empty room may be switched are enforced in the server, not in the prompt, and kWh and euros are computed by `estimate_savings`, not by the model. A LangGraph agent (MCP client) answers "what can we switch off tonight?" with a proposal citing kWh and euros. A person approves, edits or rejects every `switch_off` and `schedule` before it runs, which is then published on `<outlet>/relay/set` or `edge/schedule`. A step limit bounds the loop, a kill switch outside the agent (a systemd stop) halts it, and tests use a scripted model. We compare a local LFM2.5-1.2B (llama.cpp on the Pi) with a cloud model in tokens per second, latency per diagnosis and the share of malformed or wrong tool calls over at least 20 runs, and measure the kWh saved over one week of proposals.

Data leaves the building only after the edge's privacy transforms: the Pi sends energy per bench per 15 minutes instead of per outlet per second, suppresses presence information with small counts and publishes a Laplace-noised daily profile. This uplink goes to the cloud MQTT broker over TLS and is stored and forwarded while the internet connection is unavailable.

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