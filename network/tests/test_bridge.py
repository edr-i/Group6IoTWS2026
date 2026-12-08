"""Tests for validation and the bridge, using mock nodes.

The last class talks real CoAP to simulator.py and is skipped without aiocoap.
"""
import asyncio
import importlib.util
import json
import logging
import socket
import time
import unittest

from network import messages
from network.bridge import Bridge
from network.coap_client import (CoapError, CoapNodeClient, MockNodeClient,
                                 create_context)
from network.config import Node, load_config
from network.simulator import start_server

def setUpModule():
    logging.disable(logging.CRITICAL)  # keep expected warnings out of the output


def tearDownModule():
    logging.disable(logging.NOTSET)


class FakeMqtt:
    def __init__(self):
        self.sent, self.handlers, self.stopped = [], {}, False

    def subscribe(self, topic, handler):
        self.handlers[topic] = handler

    def start(self):
        pass

    def stop(self):
        self.stopped = True

    def publish(self, topic, data, qos=0, retain=False):
        self.sent.append((topic, data, retain))
        return True

    def on(self, topic):
        return [data for t, data, _ in self.sent if t == topic]


class FailingNode(MockNodeClient):
    attempts = 0

    async def observe_power(self):
        self.attempts += 1
        if self.attempts < 3:
            raise CoapError("unreachable")
        yield self.read_power()
        await asyncio.sleep(60)

    async def put_relay(self, state):
        raise CoapError("timeout")


async def wait_until(condition, timeout=3.0):
    async def poll():
        while not condition():
            await asyncio.sleep(0.01)
    await asyncio.wait_for(poll(), timeout)


def settings():
    return load_config({"RECONNECT_MIN_DELAY": "0.01", "RECONNECT_MAX_DELAY": "0.02",
                        "ENERGY_INTERVAL": "0.05"})


BASE = "lab/bench/node_01"


class ValidationTests(unittest.TestCase):
    def test_valid_power_keeps_timestamp(self):
        raw = b'{"node_id":"node_01","power_w":15.4,"timestamp":1796472000}'
        self.assertEqual(messages.parse_power(raw, "node_01", 4000), json.loads(raw))

    def test_missing_timestamp_is_added_as_unix_number(self):
        stamp = messages.parse_power(b'{"power_w":1}', "node_01", 4000)["timestamp"]
        self.assertIsInstance(stamp, int)
        self.assertLess(abs(stamp - time.time()), 5)

    def test_bad_power(self):
        for raw in (b"", b"abc", b"\xff", b"[1]", b"{}", b'{"power_w":"5"}',
                    b'{"power_w":true}', b'{"power_w":-1}', b'{"power_w":NaN}',
                    b'{"power_w":1e999}', b'{"power_w":5000}',
                    b'{"power_w":1,"node_id":"other"}',
                    b'{"power_w":1,"timestamp":"2026-12-05T12:00:00"}',
                    b'{"power_w":1,"timestamp":0}', b'{"power_w":1,"timestamp":true}', b"x" * 2000):
            with self.subTest(raw=raw[:40]), self.assertRaises(messages.ValidationError):
                messages.parse_power(raw, "node_01", 4000)

    def test_relay_commands(self):
        self.assertEqual(messages.parse_relay_command(
            b'{"state":"off","request_id":"7"}', "node_01"), ("off", "7"))
        for raw in (b'{"state":"toggle"}', b'{"state":1}', b'{"state":"ON"}',
                    b'{"state":"on","x":1}', b'{"state":"on","request_id":5}', b'"on"'):
            with self.subTest(raw=raw), self.assertRaises(messages.ValidationError):
                messages.parse_relay_command(raw, "node_01")


class FirmwareRelayTests(unittest.IsolatedAsyncioTestCase):
    """Plain-text /relay as in the ESP32 firmware; the network call is faked."""

    def client(self, answer):
        calls = []

        async def request(code, resource, payload=b""):
            calls.append((code, resource, payload))
            return answer if code == "GET" else b""

        client = CoapNodeClient(None, Node("node_01", "unused"))
        client._request = request
        return client, calls

    async def test_sends_text_and_reads_state_back(self):
        client, calls = self.client(b"OFF")
        reply = await client.put_relay("off")
        self.assertEqual(calls, [("PUT", "relay", b"OFF"), ("GET", "relay", b"")])
        self.assertEqual(messages.parse_relay_state(reply, "node_01"), "off")

    async def test_unexpected_reply_is_an_error(self):
        client, _ = self.client(b"maybe")
        with self.assertRaises(CoapError):
            await client.put_relay("on")


class BridgeTests(unittest.IsolatedAsyncioTestCase):
    async def start(self, node):
        self.mqtt = FakeMqtt()
        self.bridge = Bridge(settings(), self.mqtt, {"node_01": node})
        self.task = asyncio.create_task(self.bridge.run())
        await asyncio.sleep(0)

    async def asyncTearDown(self):
        if hasattr(self, "task"):
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    def command(self, payload, retained=False):
        topic = f"{BASE}/relay/set"
        self.mqtt.handlers[topic](topic, payload, retained)

    async def test_publishes_power_energy_and_status(self):
        await self.start(MockNodeClient("node_01", interval=0.01))
        await wait_until(lambda: self.mqtt.on(f"{BASE}/power")
                         and self.mqtt.on(f"{BASE}/energy"))
        self.assertEqual(self.mqtt.on(f"{BASE}/status")[0]["status"], "online")

    async def test_relay_command_reaches_node(self):
        node = MockNodeClient("node_01", interval=0.01)
        await self.start(node)
        self.command(b'{"state":"off","request_id":"r1"}')
        await wait_until(lambda: self.mqtt.on(f"{BASE}/relay/result"))
        self.assertEqual(node.relay, "off")
        self.assertEqual(self.mqtt.on(f"{BASE}/relay/state")[0]["state"], "off")
        result = self.mqtt.on(f"{BASE}/relay/result")[0]
        self.assertEqual((result["ok"], result["request_id"]), (True, "r1"))

    async def test_invalid_and_retained_commands_do_nothing(self):
        node = MockNodeClient("node_01", interval=0.01)
        await self.start(node)
        self.command(b'{"state":"off"}', retained=True)
        self.command(b'{"state":"explode"}')
        await wait_until(lambda: self.mqtt.on(f"{BASE}/relay/result"))
        self.assertEqual(node.relay, "on")
        self.assertEqual(len(self.mqtt.on(f"{BASE}/relay/result")), 1)
        self.assertFalse(self.mqtt.on(f"{BASE}/relay/state"))

    async def test_reconnects_and_reports_failed_relay(self):
        node = FailingNode("node_01")
        await self.start(node)
        await wait_until(lambda: self.mqtt.on(f"{BASE}/power"))
        self.assertEqual(node.attempts, 3)
        self.command(b'{"state":"off"}')
        await wait_until(lambda: self.mqtt.on(f"{BASE}/relay/result"))
        self.assertFalse(self.mqtt.on(f"{BASE}/relay/result")[0]["ok"])
        self.assertFalse(self.mqtt.on(f"{BASE}/relay/state"))

    async def test_shutdown_marks_node_offline(self):
        await self.start(MockNodeClient("node_01", interval=0.01))
        await wait_until(lambda: self.mqtt.on(f"{BASE}/power"))
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
        self.assertEqual(self.mqtt.on(f"{BASE}/status")[-1]["status"], "offline")
        self.assertTrue(self.mqtt.stopped)


@unittest.skipUnless(importlib.util.find_spec("aiocoap"), "aiocoap is not installed")
class RealCoapTests(unittest.IsolatedAsyncioTestCase):
    async def test_client_against_simulator(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.bind(("localhost", 0))
            host, port = probe.getsockname()
        server, notifier = await start_server(
            MockNodeClient("node_01", interval=0.2), host, port)
        context = await create_context()
        try:
            client = CoapNodeClient(context, Node("node_01", host, port), 3, 3)
            updates = client.observe_power()
            for _ in range(3):
                messages.parse_power(await updates.__anext__(), "node_01", 4000)
            await updates.aclose()
            messages.parse_energy(await client.get_energy(), "node_01")
            reply = await client.put_relay("off")
            self.assertEqual(messages.parse_relay_state(reply, "node_01"), "off")
        finally:
            notifier.cancel()
            await context.shutdown()
            await server.shutdown()


if __name__ == "__main__":
    unittest.main()
