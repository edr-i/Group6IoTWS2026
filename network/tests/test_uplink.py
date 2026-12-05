"""Tests for the uplink queue and the stream comparison, with a fake cloud."""
import json
import logging
import os
import tempfile
import unittest
from types import SimpleNamespace

from network.config import ConfigError
from network.measure_stream import compare
from network.uplink import Store, Uplink, load_uplink_config


def setUpModule():
    logging.disable(logging.CRITICAL)


def tearDownModule():
    logging.disable(logging.NOTSET)


class Info:
    rc = 0
    acked = False

    def is_published(self):
        return self.acked


class Cloud:
    online = False

    def __init__(self):
        self.sent = []

    def is_connected(self):
        return self.online

    def publish(self, topic, body, qos):
        self.sent.append((topic, json.loads(body), qos, Info()))
        return self.sent[-1][3]


ENV = {"CLOUD_MQTT_HOST": "cloud.test", "CLOUD_TOPIC": "group6/bench"}


class UplinkTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = os.path.join(self.folder.name, "q.db")
        self.config = load_uplink_config(ENV, "lab/bench")
        self.cloud = Cloud()

    def make(self, limit=100):
        store = Store(self.path, limit)
        self.addCleanup(store.close)
        return Uplink(self.config, store, self.cloud)

    def test_kept_while_offline_and_after_restart(self):
        first = self.make()
        first.receive("edge/uplink", b'{"wh":1}', False)
        self.assertFalse(first.step())
        self.assertEqual(self.make().store.count(), 1)

    def test_deleted_only_after_ack_and_in_order(self):
        uplink = self.make()
        for number in (1, 2):
            uplink.receive("edge/uplink", b'{"wh":%d}' % number, False)
        self.cloud.online = True
        uplink.step()
        uplink.step()
        self.assertEqual((len(self.cloud.sent), uplink.store.count()), (1, 2))
        self.cloud.sent[0][3].acked = True
        uplink.step()
        uplink.step()
        self.assertEqual(uplink.store.count(), 1)
        self.assertEqual([m[1]["data"]["wh"] for m in self.cloud.sent], [1, 2])
        self.assertEqual(self.cloud.sent[0][2], 1)

    def test_bad_and_retained_messages_ignored(self):
        uplink = self.make()
        for payload in (b"x", b"[1]", b'{"a":NaN}', b"\xff", b"{" * 20000):
            uplink.receive("edge/uplink", payload, False)
        uplink.receive("edge/uplink", b"{}", True)
        self.assertEqual(uplink.store.count(), 0)

    def test_queue_limit_drops_oldest(self):
        uplink = self.make(limit=2)
        for number in (1, 2, 3):
            uplink.receive("edge/uplink", b'{"n":%d}' % number, False)
        self.assertEqual(uplink.store.count(), 2)
        self.assertEqual(json.loads(uplink.store.oldest()[1])["data"]["n"], 2)

    def test_config_protects_raw_data_and_password(self):
        for source in ("lab/bench/node_01/power", "lab/bench", "#", "edge/+"):
            with self.subTest(source=source), self.assertRaises(ConfigError):
                load_uplink_config({**ENV, "UPLINK_SOURCE_TOPIC": source}, "lab/bench")
        config = load_uplink_config({**ENV, "CLOUD_MQTT_PASSWORD": "example-only"}, "lab/bench")
        self.assertEqual(config.port, 8883)
        self.assertNotIn("example-only", repr(config))


class CompareTests(unittest.TestCase):
    def test_counts_and_difference(self):
        result = compare(3, {0: (10.001, 10.0), 1: (11.001, 11.0)}, {0: (10.004, 10.0)})
        self.assertEqual((result["coap_received"], result["mqtt_received"]), (2, 1))
        self.assertAlmostEqual(result["mqtt_minus_coap_ms_median"], 3.0, places=3)


if __name__ == "__main__":
    unittest.main()
