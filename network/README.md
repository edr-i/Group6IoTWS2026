# Network component: IoT energy monitoring

Communication layer for the Raspberry Pi 5 gateway. It talks CoAP to the ESP32
nodes and MQTT to the Edge and Agent components.

## Status: what has and has not been verified

| Item | State |
|---|---|
| Validation, bridge logic, relay handling, config, helpers | Unit tested with mock nodes and fake MQTT |
| `--simulate --dry-run` | Run successfully on Linux, Python 3.13 |
| Real `paho-mqtt` with a Mosquitto broker | **Not yet run** (not available where the code was written) |
| Real `aiocoap` client and `simulator.py` | **Not yet run** (same reason) |
| Windows, Raspberry Pi 5, ESP32 hardware | **Not yet tested** |

Do steps 1 to 4 under "Run on a laptop" before relying on the code.

## Architecture

```
 ESP32 nodes            Raspberry Pi 5 (Network component)
 +---------+   CoAP    +-------------+    +-----------+    +-------------+    MQTT
 | /power  |<--------->| coap_client |<-->|  bridge   |<-->| mqtt_client |<-----------> Mosquitto <--> Edge / Agent
 | /energy |   Wi-Fi   +-------------+    | validates |    +-------------+
 | /relay  |                            +-----------+
 +---------+
```

| File | Purpose |
|---|---|
| `bridge.py` | Main program; moves data both ways |
| `coap_client.py` | Real CoAP client and the mock node |
| `mqtt_client.py` | paho-mqtt wrapper, reconnection, dry-run printer |
| `messages.py` | Topics, JSON, validation |
| `config.py`, `logger.py` | Settings and logging |
| `simulator.py` | Fake ESP32 CoAP server |
| `measure.py` | CoAP / MQTT measurements |
| `tests/` | Automated tests |

## Install

Python 3.9 or newer. Run all commands from the folder that **contains** `network/`.

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r network/requirements.txt
cp network/.env.example network/.env
```

Mosquitto: on Debian, Ubuntu or Raspberry Pi OS use
`sudo apt install mosquitto mosquitto-clients`. On Windows use the installer
from mosquitto.org.

## Configuration

Edit `network/.env`. Real environment variables override it.

- **Broker:** `MQTT_HOST`, `MQTT_PORT`, `MQTT_USERNAME`, `MQTT_PASSWORD`.
- **ESP32 addresses:** `NODES=node_01=<ip>:5683,node_02=<ip>:5683`. Find each IP
  in the ESP32 serial monitor or your router, and reserve it in the router (DHCP
  reservation) so it does not change.
- **Topics:** `TOPIC_PREFIX` (default `lab/bench`) and `STATUS_TOPIC`.
- **Timing:** `ENERGY_INTERVAL`, `COAP_TIMEOUT`, `OBSERVE_STALE_TIMEOUT` (must be
  clearly longer than the node's notification interval), `RECONNECT_*`.

## Run on a laptop

```bash
# 1. All tests. With aiocoap installed, the real CoAP test must no longer be skipped.
python -m unittest discover -s network/tests -t . -v

# 2. No broker, no libraries needed: prints the messages
python -m network.bridge --simulate --dry-run --duration 10

# 3. Mock nodes with a real Mosquitto broker
python -m network.bridge --simulate
mosquitto_sub -h localhost -t 'lab/#' -v                       # second terminal
mosquitto_pub -h localhost -t lab/bench/node_01/relay/set -q 1 \
  -m '{"state":"off","request_id":"test-1"}'                    # third terminal

# 4. Full chain: real CoAP against the fake ESP32
python -m network.simulator        # terminal A
python -m network.bridge           # terminal B
```

In Windows PowerShell, put the `mosquitto_pub` command on one line; quoting of
JSON differs between versions, so `-f command.json` is the safest option.

For step 4, stop and restart the simulator to check that the bridge reports the
node `offline` and then recovers.

## Run on Raspberry Pi 5

1. Install Mosquitto and Python packages as above (Raspberry Pi OS needs the venv).
2. Copy the project, create `network/.env` with the real ESP32 addresses.
3. `chmod 600 network/.env`
4. `python -m network.bridge`

To start at boot, create `/etc/systemd/system/network-bridge.service`, replacing
`<user>` and `<project>`:

```ini
[Unit]
Description=IoT network bridge
After=network-online.target mosquitto.service
Wants=network-online.target

[Service]
User=<user>
WorkingDirectory=<project>
ExecStart=<project>/.venv/bin/python -m network.bridge
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

Then `sudo systemctl enable --now network-bridge`; logs: `journalctl -u network-bridge -f`.

## MQTT interface (for Edge and Agent)

| Topic | Direction | QoS | Retained | Example |
|---|---|---|---|---|
| `lab/bench/node_01/power` | out | 0 | no | `{"node_id":"node_01","power_w":15.4,"timestamp":1796472000}` |
| `lab/bench/node_01/energy` | out | 1 | no | `{"node_id":"node_01","energy_wh":12.5,"timestamp":"..."}` |
| `lab/bench/node_01/status` | out | 1 | yes | `{"node_id":"node_01","status":"online","timestamp":"..."}` |
| `lab/bench/node_01/relay/set` | **in** | 1 | **never** | `{"state":"off","request_id":"abc"}` |
| `lab/bench/node_01/relay/state` | out | 1 | yes | `{"node_id":"node_01","state":"off","timestamp":"..."}` |
| `lab/bench/node_01/relay/result` | out | 1 | no | `{"node_id":"node_01","request_id":"abc","ok":true,"error":null,"timestamp":"..."}` |
| `lab/network/status` | out | 1 | yes | `{"status":"online"}` |

Rules:

- `state` must be exactly `"on"` or `"off"`. `request_id` is optional (max 64 characters).
- `relay/state` is published only after the node confirms. It is the last
  confirmed value; it is not read back if someone changes the relay locally.
- Failed commands are **not** retried. Check `relay/result`. A timeout does not
  prove the relay did not switch. QoS 1 can deliver a command twice, which is
  harmless for on/off.
- If `lab/network/status` is `offline`, treat all other retained values as stale.
- Live data is dropped, not buffered, while the broker is unreachable.
- `timestamp` is Unix time in UTC, in **seconds** (`TIMESTAMP_IN_MS` in `messages.py`
  switches to milliseconds). If the node sends none, the gateway adds its own
  time of arrival; a node value is passed on unchanged.

## CoAP interface (agree this with the Node developer)

`/relay` follows the ESP32 firmware (plain text). `/power` and `/energy` are not in
the firmware yet, so their JSON format is still a proposal:

| Resource | Method | Payload (JSON) |
|---|---|---|
| `/power` | GET, Observe | `{"node_id":"node_01","power_w":15.4}` |
| `/energy` | GET | `{"node_id":"node_01","energy_wh":12.5}` |
| `/relay` | PUT request | text `ON` or `OFF` |
| `/relay` | PUT response (2.04) | empty |
| `/relay` | GET (used to confirm) | text `ON` or `OFF` |

`node_id` and `timestamp` (Unix time in UTC, a number) are optional. If `node_id` is sent, it must
match the name in `NODES`. JSON payload limit: 1024 bytes. Send power in watts
(the INA219 library returns milliwatts). Power must be between 0 and
`MAX_POWER_W`. The node should send notifications more often than
`OBSERVE_STALE_TIMEOUT`, even if the value is unchanged.

## Security

**Implemented:** MQTT username/password (optional), secrets kept in `.env`
(listed in `network/.gitignore`), input validation, relay value whitelist,
rejection of retained commands.

**Not implemented:** TLS for MQTT, DTLS or OSCORE for CoAP. CoAP traffic is
unencrypted and unauthenticated: anyone on the Wi-Fi can read it or switch a
relay directly on the ESP32. MQTT passwords travel in clear text without TLS.

How to secure it:

1. Use a dedicated WPA2/WPA3 lab network or VLAN; do not forward ports to the internet.
2. Require MQTT passwords. Create them with
   `sudo mosquitto_passwd -c /etc/mosquitto/passwd network`, then configure:
   ```
   listener 1883
   allow_anonymous false
   password_file /etc/mosquitto/passwd
   ```
   If all clients run on the Pi, use `listener 1883 localhost`.
3. Add a broker ACL so that only the Agent user may publish to `.../relay/set`.
4. Future work: MQTT over TLS (broker certificate, `tls_set()` in `mqtt_client.py`)
   and OSCORE or DTLS for CoAP (check support on the ESP32 side first).

## Measurements

```bash
python -m network.measure coap --node node_01 --count 500
python -m network.measure mqtt --count 500 --qos 0
python -m network.measure mqtt --count 500 --qos 1
```

Each run writes a CSV to `results/` and prints delivered count, failure
percentage and round-trip times. No results are included; collect your own.

**Fair comparison.** CoAP measures gateway to node and back; MQTT measures
publisher to broker to subscriber. To compare protocols over the same Wi-Fi link,
run `simulator.py` on a second computer (set its `SIM_BIND_HOST` to that
computer's IP), run the broker on that same computer, and run `measure.py` on the
first. MQTT then crosses the link twice (out and back), as does CoAP (request and
response). The software at the far end still differs; state this in the report.
Use similar payloads, the same interval and several repetitions. Half the round
trip is only an estimate of one-way latency.

**Overhead.** `payload_bytes` is application data only. The printed MQTT figure is
computed for one MQTT 3.1.1 PUBLISH packet (assuming that protocol version, which
is paho's default). For real on-wire totals, including UDP/TCP, IP headers, ACKs
and retransmissions, capture with Wireshark or
`sudo tcpdump -i <interface> -w run.pcap 'udp port 5683 or tcp port 1883'`.
A capture on `localhost` needs the loopback interface.

**Delivery and loss.** `failed_percent` counts operations not completed within
`COAP_TIMEOUT`. It is **not** packet loss: CoAP confirmable messages and TCP both
retransmit. Estimate loss from retransmissions in the packet capture. To create
controlled loss on Linux: `sudo tc qdisc add dev <interface> root netem loss 5%`
(remove with `sudo tc qdisc del dev <interface> root`). Observe notifications may
be skipped by design, so do not count them as loss without checking.

## Uplink to the cloud

`python -m network.uplink` (a second process next to the bridge; on the Pi, copy
the systemd unit and change `ExecStart`). Set the `CLOUD_*` values in `.env`.

**Agree with Edge:** publish one JSON object per message to `edge/uplink` with
QoS 1 and **without** retain, containing only privacy-filtered data. The cloud
receives `{"id":"<unique>","data":{...}}`.

- TLS with certificate checking is always on (not yet tried against a real broker).
- Messages wait in `uplink_queue.db` until the cloud broker acknowledges them.
  Delivery is at least once; ignore repeated ids. When the queue is full the
  oldest messages are dropped and an error is logged.
- Topics inside `TOPIC_PREFIX` are refused as a source. Network cannot verify
  that Edge's content is really anonymised.
- While the uplink is stopped, Mosquitto holds messages only if the uplink has
  connected once before, within the broker's queue limits.
- A broker may acknowledge a publish that its access rules discard: check on the
  cloud side that data arrives.

## Observe against MQTT on the same stream

```bash
python -m network.measure_stream send    --bind <sender IP> --port 5690
python -m network.measure_stream receive --host <sender IP> --port 5690
```

Run the sender on one computer and the receiver on another (both using the same
broker in `.env`). It reports delivered counts and the arrival difference MQTT
minus CoAP. One-way delays are valid only with a shared or synchronised clock.
For bytes on the wire, capture UDP port 5690 and TCP port 1883. The sender is a
computer imitating a node; a measurement on the ESP32 itself needs firmware that
sends both.

## What needs real hardware

| Test | Needs |
|---|---|
| ESP32 payloads match the CoAP interface | ESP32 |
| Observe over Wi-Fi, node reboot, weak signal, recovery | ESP32 |
| Physical relay switching and failure behaviour | ESP32 + relay (low-voltage test load first) |
| Accuracy of power and energy values | ESP32 + sensor + reference meter (Node component) |
| systemd autostart, long-running stability, Pi performance | Raspberry Pi 5 |
| Final latency, overhead and delivery results | Raspberry Pi 5 + ESP32 |
