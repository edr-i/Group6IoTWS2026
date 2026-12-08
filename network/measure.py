"""Collect real CoAP and MQTT measurements. See README, "Measurements".

    python -m network.measure coap --node node_01 --count 200
    python -m network.measure mqtt --count 200 --qos 0

Both tests measure a ROUND TRIP timed by one clock, so no clock sync is needed:
    CoAP: GET /power request -> node -> response
    MQTT: publish -> broker -> back to our own subscription
"""
import argparse
import asyncio
import csv
import math
import queue
import statistics
import time
import uuid
from dataclasses import replace
from pathlib import Path

from . import messages
from .coap_client import CoapError, CoapNodeClient, create_context
from .config import load_config
from .logger import setup_logging
from .mqtt_client import MqttClient


def percentile(values, percent):
    """Nearest-rank percentile of a non-empty list."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(percent / 100 * len(ordered)) - 1)]


def summarize(rows):
    """rows: list of dicts with keys ok, rtt_ms, payload_bytes."""
    good = [r for r in rows if r["ok"]]
    result = {"sent": len(rows), "delivered": len(good),
              "failed_percent": 100 * (len(rows) - len(good)) / len(rows) if rows else None}
    if good:
        times = [r["rtt_ms"] for r in good]
        result.update(rtt_min_ms=min(times), rtt_median_ms=statistics.median(times),
                      rtt_p95_ms=percentile(times, 95), rtt_max_ms=max(times),
                      mean_payload_bytes=statistics.mean(r["payload_bytes"] for r in good))
    return result


def mqtt_publish_size(topic, payload_length, qos):
    """Size of an MQTT 3.1.1 PUBLISH packet (without TCP/IP headers and ACKs)."""
    remaining = 2 + len(topic.encode()) + (2 if qos else 0) + payload_length
    length_bytes, value = 1, remaining
    while value > 127:
        value //= 128
        length_bytes += 1
    return 1 + length_bytes + remaining


def row(seq, ok, rtt_ms=None, payload_bytes=None):
    return {"seq": seq, "ok": ok, "rtt_ms": rtt_ms, "payload_bytes": payload_bytes}


async def measure_coap(config, node_id, count, interval):
    node = next((n for n in config.nodes if n.node_id == node_id), None)
    if node is None:
        raise ValueError(f"node {node_id} is not listed in NODES")
    context = await create_context()
    client = CoapNodeClient(context, node, config.coap_timeout)
    rows = []
    try:
        for seq in range(count):
            start = time.perf_counter()
            try:
                payload = await client.get_power()
                rows.append(row(seq, True, (time.perf_counter() - start) * 1000, len(payload)))
            except CoapError as error:
                print(f"{seq}: {error}")
                rows.append(row(seq, False))
            await asyncio.sleep(interval)
    finally:
        await context.shutdown()
    return rows


def measure_mqtt(config, count, interval, qos):
    run_id = uuid.uuid4().hex[:8]
    topic = f"{config.topic_prefix}/measure/{run_id}"
    # Separate client id and status topic, so a running bridge is not disturbed.
    config = replace(config, mqtt_client_id=f"measure-{run_id}",
                     status_topic=f"{topic}/status")
    received = queue.Queue()
    client = MqttClient(config)

    def on_echo(_topic, payload, _retained):
        arrived = time.perf_counter()
        received.put((messages.decode_object(payload)["seq"], arrived, len(payload)))

    client.subscribe(topic, on_echo)
    client.start()
    rows = []
    try:
        if not client.connected.wait(10):
            raise ValueError("could not connect to the MQTT broker")
        time.sleep(1)  # give the broker time to register the subscription
        for seq in range(count):
            data = {"seq": seq, "node_id": "node_01", "power_w": 15.4,
                    "timestamp": messages.now_unix()}
            start = time.perf_counter()
            result = row(seq, False)
            if client.publish(topic, data, qos=qos):
                deadline = start + config.coap_timeout  # same limit as CoAP
                while (left := deadline - time.perf_counter()) > 0:
                    try:
                        got, arrived, size = received.get(timeout=left)
                    except queue.Empty:
                        break
                    if got == seq:  # ignore late or duplicate echoes
                        result = row(seq, True, (arrived - start) * 1000, size)
                        break
            rows.append(result)
            time.sleep(interval)
    finally:
        client.stop()
    if good := [r for r in rows if r["ok"]]:
        size = mqtt_publish_size(topic, good[0]["payload_bytes"], qos)
        print(f"computed MQTT PUBLISH size for the first echo: {size} bytes")
    return rows


def main():
    parser = argparse.ArgumentParser(description="CoAP / MQTT measurements")
    parser.add_argument("protocol", choices=["coap", "mqtt"])
    parser.add_argument("--node", default="node_01")
    parser.add_argument("--count", type=int, default=100)
    parser.add_argument("--interval", type=float, default=0.2, help="pause in seconds")
    parser.add_argument("--qos", type=int, choices=[0, 1, 2], default=0)
    parser.add_argument("--output-dir", default="results")
    args = parser.parse_args()
    if args.count < 1 or args.interval < 0:
        parser.error("--count must be at least 1 and --interval not negative")
    try:
        config = load_config()
        setup_logging("WARNING")
        if args.protocol == "coap":
            rows = asyncio.run(measure_coap(config, args.node, args.count, args.interval))
        else:
            rows = measure_mqtt(config, args.count, args.interval, args.qos)
    except (ValueError, ImportError) as error:
        hint = " (run: pip install -r network/requirements.txt)" if isinstance(error, ImportError) else ""
        raise SystemExit(f"error: {error}{hint}")

    folder = Path(args.output_dir)
    folder.mkdir(parents=True, exist_ok=True)
    suffix = f"_qos{args.qos}" if args.protocol == "mqtt" else ""
    path = folder / f"{args.protocol}{suffix}_{time.strftime('%Y%m%d_%H%M%S')}.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["seq", "ok", "rtt_ms", "payload_bytes"])
        writer.writeheader()
        writer.writerows(rows)
    for key, value in summarize(rows).items():
        print(f"{key:20} {value:.2f}" if isinstance(value, float) else f"{key:20} {value}")
    print(f"raw data: {path}")


if __name__ == "__main__":
    main()
