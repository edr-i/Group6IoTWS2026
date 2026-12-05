"""Uplink: forward the Edge component's privacy-filtered data to a cloud broker.

    python -m network.uplink

Reads ONE local topic (UPLINK_SOURCE_TOPIC), stores every message on disk and
sends it to the cloud over TLS. A message is deleted only after the cloud
broker has acknowledged it, so it survives internet outages and restarts.
Delivery is "at least once": the cloud side should ignore repeated "id" values.

The Network component does not apply privacy transforms. Whatever Edge puts on
the source topic leaves the building.
"""
import json
import signal
import sqlite3
import threading
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path

from .config import ConfigError, environment, load_config, parse_port
from .logger import get_logger, setup_logging
from .mqtt_client import MqttClient

log = get_logger("uplink")
MAX_UPLINK_BYTES = 16384


@dataclass(frozen=True)
class UplinkConfig:
    host: str
    port: int
    topic: str
    source_topic: str
    username: str = ""
    password: str = field(default="", repr=False)
    ca_file: str = ""
    client_id: str = "bench-uplink"
    db_path: str = ""
    max_queue: int = 10000


def load_uplink_config(env, raw_prefix):
    for key in ("CLOUD_MQTT_HOST", "CLOUD_TOPIC"):
        if not env.get(key):
            raise ConfigError(f"{key} is not set (see .env.example)")
    source = env.get("UPLINK_SOURCE_TOPIC") or "edge/uplink"
    for topic in (source, env["CLOUD_TOPIC"]):
        if "+" in topic or "#" in topic:
            raise ConfigError(f"wildcards are not allowed in uplink topics: {topic}")
    # Raw per-outlet readings must never be uploaded.
    if source == raw_prefix or source.startswith(raw_prefix + "/"):
        raise ConfigError("UPLINK_SOURCE_TOPIC must not be inside TOPIC_PREFIX (raw data)")
    try:
        max_queue = int(env.get("UPLINK_MAX_QUEUE") or 10000)
    except ValueError:
        raise ConfigError("UPLINK_MAX_QUEUE must be a whole number") from None
    if max_queue < 1:
        raise ConfigError("UPLINK_MAX_QUEUE must be at least 1")
    return UplinkConfig(
        host=env["CLOUD_MQTT_HOST"],
        port=parse_port(env.get("CLOUD_MQTT_PORT") or "8883"),
        topic=env["CLOUD_TOPIC"], source_topic=source,
        username=env.get("CLOUD_MQTT_USERNAME", ""),
        password=env.get("CLOUD_MQTT_PASSWORD", ""),
        ca_file=env.get("CLOUD_CA_FILE", ""),
        client_id=env.get("CLOUD_CLIENT_ID") or "bench-uplink",
        db_path=env.get("UPLINK_DB") or str(Path(__file__).with_name("uplink_queue.db")),
        max_queue=max_queue)


class Store:
    """First-in, first-out queue kept in an SQLite file."""

    def __init__(self, path, max_queue):
        self.max_queue = max_queue
        self._lock = threading.Lock()  # used by two threads
        self._db = sqlite3.connect(path, check_same_thread=False)
        with self._db:
            self._db.execute("CREATE TABLE IF NOT EXISTS queue "
                             "(id INTEGER PRIMARY KEY AUTOINCREMENT, body TEXT NOT NULL)")

    def add(self, body):
        with self._lock, self._db:
            self._db.execute("INSERT INTO queue (body) VALUES (?)", (body,))
            dropped = self._db.execute(
                "DELETE FROM queue WHERE id NOT IN "
                "(SELECT id FROM queue ORDER BY id DESC LIMIT ?)", (self.max_queue,)).rowcount
        if dropped:
            log.error("queue full: dropped %d oldest message(s)", dropped)

    def oldest(self):
        with self._lock:
            return self._db.execute("SELECT id, body FROM queue ORDER BY id LIMIT 1").fetchone()

    def delete(self, row_id):
        with self._lock, self._db:
            self._db.execute("DELETE FROM queue WHERE id = ?", (row_id,))

    def count(self):
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM queue").fetchone()[0]

    def close(self):
        self._db.close()


def wrap(payload):
    """Check an Edge message and add a unique id. Raises ValueError."""
    if len(payload) > MAX_UPLINK_BYTES:
        raise ValueError("payload too large")

    def refuse(constant):
        raise ValueError(f"{constant} is not valid JSON")

    data = json.loads(payload.decode("utf-8"), parse_constant=refuse)
    if not isinstance(data, dict):
        raise ValueError("payload must be a JSON object")
    return json.dumps({"id": uuid.uuid4().hex, "data": data}, separators=(",", ":"))


class Uplink:
    def __init__(self, config, store, cloud):
        """cloud is a paho client (or a fake one in tests)."""
        self.config, self.store, self.cloud = config, store, cloud
        self._pending = None  # (row id, publish info) waiting for the broker's ACK

    def receive(self, topic, payload, retained):
        if retained:  # would be uploaded again after every reconnect
            log.warning("retained message ignored; Edge must publish without retain")
            return
        try:
            body = wrap(payload)
        except (ValueError, RecursionError) as error:
            log.warning("message rejected: %s", error)
            return
        self.store.add(body)

    def step(self):
        """Do one unit of work. Returns True if something changed."""
        if self._pending:
            row_id, info = self._pending
            try:
                done = info.is_published()
            except (RuntimeError, ValueError) as error:
                log.warning("upload failed, will retry: %s", error)
                self._pending = None
                return False
            if not done:  # paho resends it itself after a reconnect
                return False
            self.store.delete(row_id)
            self._pending = None
            return True
        if not self.cloud.is_connected():
            return False
        row = self.store.oldest()
        if row is None:
            return False
        info = self.cloud.publish(self.config.topic, row[1], qos=1)
        if info.rc != 0:
            log.warning("upload not accepted (rc=%s), will retry", info.rc)
            return False
        self._pending = (row[0], info)
        return True


def create_cloud_client(config):
    import paho.mqtt.client as mqtt
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=config.client_id)
    # TLS with certificate and host name checks. There is no switch to disable it.
    client.tls_set(ca_certs=config.ca_file or None)
    if config.username:
        client.username_pw_set(config.username, config.password or None)
    client.reconnect_delay_set(min_delay=1, max_delay=60)
    client.on_connect = lambda c, u, f, reason, p=None: log.info("cloud: %s", reason)
    client.on_disconnect = lambda c, u, f, reason, p=None: log.warning(
        "cloud disconnected: %s", reason)
    return client


def create_local_client(client_id):
    import paho.mqtt.client as mqtt
    # A persistent session lets Mosquitto hold QoS 1 messages while we are down.
    return mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id,
                       clean_session=False)


def main():
    stop = threading.Event()
    try:
        config = load_config()
        setup_logging(config.log_level)
        up = load_uplink_config(environment(), config.topic_prefix)
        local_config = replace(config, mqtt_client_id="network-uplink",
                               status_topic="lab/network/uplink/status")
        local = MqttClient(local_config, client_factory=create_local_client)
        cloud = create_cloud_client(up)
    except (ValueError, ImportError, OSError) as error:
        raise SystemExit(f"error: {error}")
    store = Store(up.db_path, up.max_queue)
    uplink = Uplink(up, store, cloud)
    signal.signal(signal.SIGTERM, lambda *args: stop.set())
    local.subscribe(up.source_topic, uplink.receive)
    cloud.connect_async(up.host, up.port, keepalive=60)
    cloud.loop_start()
    local.start()
    log.info("forwarding %s, %d message(s) waiting", up.source_topic, store.count())
    try:
        while not stop.is_set():
            if not uplink.step():
                stop.wait(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        local.stop()
        cloud.disconnect()
        cloud.loop_stop()
        store.close()


if __name__ == "__main__":
    main()
