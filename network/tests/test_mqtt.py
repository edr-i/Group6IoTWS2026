"""Tests for the MQTT wrapper. They use a fake paho client: no broker needed."""
import json
import unittest
from types import SimpleNamespace

from network.config import ConfigError, load_config
from network.measure import mqtt_publish_size, summarize
from network.mqtt_client import MqttClient


class FakeResult:
    rc = 0

    def wait_for_publish(self, timeout=None):
        pass


class FakePaho:
    def __init__(self, client_id):
        self.published, self.subscribed, self.calls = [], [], []
        self.auth = self.will = None

    def username_pw_set(self, user, password):
        self.auth = (user, password)

    def will_set(self, topic, payload, qos, retain):
        self.will = (topic, json.loads(payload), qos, retain)

    def reconnect_delay_set(self, min_delay, max_delay):
        self.delays = (min_delay, max_delay)

    def connect_async(self, host, port, keepalive):
        self.calls.append(("connect_async", host, port))

    def loop_start(self):
        self.calls.append("loop_start")

    def loop_stop(self):
        self.calls.append("loop_stop")

    def disconnect(self):
        self.calls.append("disconnect")

    def subscribe(self, topic, qos):
        self.subscribed.append(topic)

    def publish(self, topic, payload, qos=0, retain=False):
        self.published.append((topic, json.loads(payload), qos, retain))
        return FakeResult()


OK = SimpleNamespace(is_failure=False)
REFUSED = SimpleNamespace(is_failure=True)


def make_client(**extra):
    config = load_config({"MQTT_HOST": "broker.test", "MQTT_PORT": "1999", **extra})
    return MqttClient(config, client_factory=FakePaho)


def connect(client, reason=OK):
    client._on_connect(client.client, None, None, reason)


class MqttClientTests(unittest.TestCase):
    def test_start_uses_configured_address(self):
        client = make_client()
        client.start()
        self.assertIn(("connect_async", "broker.test", 1999), client.client.calls)
        self.assertIn("loop_start", client.client.calls)

    def test_credentials_and_last_will(self):
        client = make_client(MQTT_USERNAME="u", MQTT_PASSWORD="example-only")
        self.assertEqual(client.client.auth, ("u", "example-only"))
        self.assertEqual(client.client.will[1], {"status": "offline"})
        self.assertNotIn("example-only", repr(client.config))

    def test_host_is_required(self):
        with self.assertRaises(ValueError):
            MqttClient(load_config({}), client_factory=FakePaho)

    def test_offline_messages_dropped_but_retained_ones_resent(self):
        client = make_client()
        self.assertFalse(client.publish("a/live", {"v": 1}))
        self.assertFalse(client.publish("a/state", {"v": 1}, qos=1, retain=True))
        self.assertFalse(client.publish("a/state", {"v": 2}, qos=1, retain=True))
        connect(client)
        sent = [(t, d) for t, d, *_ in client.client.published]
        self.assertEqual(sent, [("a/state", {"v": 2}),
                                ("lab/network/status", {"status": "online"})])

    def test_resubscribes_after_reconnect(self):
        client = make_client()
        client.subscribe("a/set", lambda *args: None)
        connect(client)
        client._on_disconnect(client.client, None, None, "lost")
        self.assertFalse(client.connected.is_set())
        connect(client)
        self.assertEqual(client.client.subscribed, ["a/set", "a/set"])

    def test_refused_connection(self):
        client = make_client()
        with self.assertLogs("network.mqtt", "ERROR"):
            connect(client, REFUSED)
        self.assertFalse(client.connected.is_set())

    def test_handler_errors_are_contained(self):
        client = make_client()
        client.subscribe("a/set", lambda *args: 1 / 0)
        message = SimpleNamespace(topic="a/set", payload=b"{}", retain=False)
        with self.assertLogs("network.mqtt", "ERROR"):
            client._on_message(client.client, None, message)

    def test_stop_announces_offline(self):
        client = make_client()
        connect(client)
        client.stop()
        self.assertEqual(client.client.published[-1][1], {"status": "offline"})
        self.assertIn("loop_stop", client.client.calls)


class ConfigTests(unittest.TestCase):
    def test_nodes(self):
        nodes = load_config({"NODES": "a=host1, b=host2:6000,c=[::1]:7000"}).nodes
        self.assertEqual([(n.host, n.port) for n in nodes],
                         [("host1", 5683), ("host2", 6000), ("::1", 7000)])
        self.assertEqual(nodes[2].uri("power"), "coap://[::1]:7000/power")

    def test_invalid_settings(self):
        for env in ({"NODES": "bad"}, {"NODES": "a=h:0"}, {"NODES": "a/#=h"},
                    {"NODES": "a=h,a=i"}, {"MQTT_PORT": "x"},
                    {"COAP_TIMEOUT": "-1"}, {"TOPIC_PREFIX": "lab/#"}):
            with self.subTest(env=env), self.assertRaises(ConfigError):
                load_config(env)


class MeasureHelperTests(unittest.TestCase):
    def test_publish_size(self):
        self.assertEqual(mqtt_publish_size("a/b", 10, 0), 17)
        self.assertEqual(mqtt_publish_size("a/b", 10, 1), 19)
        self.assertEqual(mqtt_publish_size("a/b", 200, 0), 208)

    def test_summary_counts_failures(self):
        rows = [{"ok": True, "rtt_ms": 2.0, "payload_bytes": 10},
                {"ok": False, "rtt_ms": None, "payload_bytes": None}]
        result = summarize(rows)
        self.assertEqual((result["delivered"], result["failed_percent"]), (1, 50.0))


if __name__ == "__main__":
    unittest.main()
