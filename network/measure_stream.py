"""Compare CoAP Observe and MQTT on the SAME stream of messages.

The sender plays the role of a node: for every sample it notifies CoAP
observers of /power and publishes the identical payload over MQTT.

    python -m network.measure_stream send    --bind <sender IP> --port 5690
    python -m network.measure_stream receive --host <sender IP> --port 5690

Start the sender first, then the receiver within --start-delay seconds.
Both read the broker settings from .env.

Results: delivered messages per protocol, and the arrival time difference
(MQTT minus CoAP) measured on the receiver's clock only. The one-way delays
use both clocks and are meaningful only if sender and receiver are the same
computer or are tightly synchronised.
"""
import argparse
import asyncio
import csv
import statistics
import time
import uuid
from dataclasses import replace
from pathlib import Path

from . import messages
from .coap_client import JSON_CONTENT_FORMAT, CoapError, CoapNodeClient, create_context
from .config import Node, load_config
from .logger import setup_logging
from .measure import mqtt_publish_size, percentile
from .mqtt_client import MqttClient


def stream_topic(config):
    return f"{config.topic_prefix}/measure/stream"


def compare(total, coap, mqtt):
    """coap and mqtt map seq -> (arrival time, send time)."""
    result = {"sent": total, "coap_received": len(coap), "mqtt_received": len(mqtt)}
    both = sorted(set(coap) & set(mqtt))
    series = {"mqtt_minus_coap_ms": [(mqtt[s][0] - coap[s][0]) * 1000 for s in both],
              "coap_oneway_ms": [(a - sent) * 1000 for a, sent in coap.values()],
              "mqtt_oneway_ms": [(a - sent) * 1000 for a, sent in mqtt.values()]}
    for name, values in series.items():
        if values:
            result[f"{name}_median"] = statistics.median(values)
            result[f"{name}_p95"] = percentile(values, 95)
    return result


def connect(config, role):
    ident = f"stream-{role}-{uuid.uuid4().hex[:6]}"
    return MqttClient(replace(config, mqtt_client_id=ident,
                              status_topic=f"{config.topic_prefix}/measure/{ident}"))


async def send(config, args):
    import aiocoap
    import aiocoap.resource as resource
    current = {"payload": b"{}"}

    class Stream(resource.ObservableResource):
        async def render_get(self, request):
            message = aiocoap.Message(code=aiocoap.CONTENT, payload=current["payload"])
            message.opt.content_format = JSON_CONTENT_FORMAT
            return message

    stream = Stream()
    site = resource.Site()
    site.add_resource(["power"], stream)
    context = await aiocoap.Context.create_server_context(site, bind=(args.bind, args.port))
    mqtt = connect(config, "send")
    mqtt.start()
    try:
        if not await asyncio.to_thread(mqtt.connected.wait, 10):
            raise ValueError("could not connect to the MQTT broker")
        print(f"start the receiver now; sending in {args.start_delay} s")
        await asyncio.sleep(args.start_delay)
        run = uuid.uuid4().hex[:8]
        for seq in range(args.count):
            data = {"run": run, "seq": seq, "total": args.count, "power_w": 1.5,
                    "sent": time.time()}
            current["payload"] = messages.encode(data)
            # Alternate which protocol goes first, to avoid a fixed advantage.
            if seq % 2:
                stream.updated_state()
                await asyncio.sleep(0)
                mqtt.publish(stream_topic(config), data, qos=args.qos)
            else:
                mqtt.publish(stream_topic(config), data, qos=args.qos)
                stream.updated_state()
            await asyncio.sleep(args.interval)
        size = len(current["payload"])
        print(f"sent {args.count}; last payload {size} bytes; computed MQTT PUBLISH "
              f"{mqtt_publish_size(stream_topic(config), size, args.qos)} bytes")
        await asyncio.sleep(3)
    finally:
        mqtt.stop()
        await context.shutdown()


async def receive(config, args):
    coap, mqtt, state = {}, {}, {"run": None, "total": 0}

    def record(store, payload):
        arrived = time.time()
        data = messages.decode_object(payload)
        if "seq" not in data:
            return
        if state["run"] is None:
            state.update(run=data["run"], total=data["total"])
        if data["run"] == state["run"]:
            store.setdefault(data["seq"], (arrived, data["sent"]))

    client = connect(config, "receive")
    client.subscribe(stream_topic(config), lambda t, p, r: None if r else record(mqtt, p))
    client.start()
    context = await create_context()
    node = CoapNodeClient(context, Node("sender", args.host, args.port),
                          config.coap_timeout, args.idle_timeout)
    try:
        if not await asyncio.to_thread(client.connected.wait, 10):
            raise ValueError("could not connect to the MQTT broker")
        try:
            async for payload in node.observe_power():
                record(coap, payload)
                if state["total"] and state["total"] - 1 in coap:
                    break
        except CoapError as error:
            print(f"CoAP stream ended: {error}")
        await asyncio.sleep(2)  # let late MQTT messages arrive
    finally:
        client.stop()
        await context.shutdown()
    if not state["total"]:
        raise ValueError("no samples received")
    folder = Path(args.output_dir)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"stream_{state['run']}.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["seq", "coap_arrival", "mqtt_arrival", "sent"])
        for seq in range(state["total"]):
            c, m = coap.get(seq), mqtt.get(seq)
            writer.writerow([seq, c and c[0], m and m[0], (c or m or (None, None))[1]])
    for key, value in compare(state["total"], coap, mqtt).items():
        print(f"{key:28} {value:.2f}" if isinstance(value, float) else f"{key:28} {value}")
    print(f"raw data: {path}")


def main():
    parser = argparse.ArgumentParser(description="CoAP Observe vs MQTT, same stream")
    roles = parser.add_subparsers(dest="role", required=True)
    sender = roles.add_parser("send")
    sender.add_argument("--bind", required=True)
    sender.add_argument("--count", type=int, default=200)
    sender.add_argument("--interval", type=float, default=0.5)
    sender.add_argument("--start-delay", type=float, default=15)
    sender.add_argument("--qos", type=int, choices=[0, 1, 2], default=0)
    receiver = roles.add_parser("receive")
    receiver.add_argument("--host", required=True)
    receiver.add_argument("--idle-timeout", type=float, default=30)
    receiver.add_argument("--output-dir", default="results")
    for sub in (sender, receiver):
        sub.add_argument("--port", type=int, default=5690)
    args = parser.parse_args()
    try:
        config = load_config()
        setup_logging("WARNING")
        asyncio.run((send if args.role == "send" else receive)(config, args))
    except KeyboardInterrupt:
        pass
    except (ValueError, ImportError, OSError) as error:
        raise SystemExit(f"error: {error}")


if __name__ == "__main__":
    main()
