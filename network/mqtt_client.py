"""Small wrapper around paho-mqtt with automatic reconnection."""
import threading

from . import messages
from .logger import get_logger

log = get_logger("mqtt")


def _paho_factory(client_id):
    import paho.mqtt.client as mqtt
    return mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)


class MqttClient:
    """Callbacks from paho run in paho's own network thread."""

    def __init__(self, config, client_factory=_paho_factory):
        if not config.mqtt_host:
            raise ValueError("MQTT_HOST is not set (see .env.example)")
        self.config = config
        self.connected = threading.Event()
        self._subscriptions = {}  # topic -> handler(topic, payload, retained)
        self._retained = {}       # topic -> payload, sent again after reconnect
        self._lock = threading.RLock()

        self.client = client_factory(config.mqtt_client_id)
        if config.mqtt_username:
            self.client.username_pw_set(config.mqtt_username,
                                        config.mqtt_password or None)
        # The broker publishes this "last will" if we disappear unexpectedly.
        self.client.will_set(config.status_topic,
                             messages.encode({"status": "offline"}),
                             qos=1, retain=True)
        self.client.reconnect_delay_set(
            min_delay=max(1, int(config.reconnect_min_delay)),
            max_delay=max(1, int(config.reconnect_max_delay)))
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message

    def subscribe(self, topic, handler):
        """Register a handler for one exact topic (no wildcards)."""
        with self._lock:
            self._subscriptions[topic] = handler
        if self.connected.is_set():
            self.client.subscribe(topic, qos=1)

    def start(self):
        """Connect in the background. paho keeps retrying if the broker is down."""
        log.info("connecting to broker %s:%s", self.config.mqtt_host,
                 self.config.mqtt_port)
        self.client.connect_async(self.config.mqtt_host, self.config.mqtt_port,
                                  keepalive=self.config.mqtt_keepalive)
        self.client.loop_start()

    def publish(self, topic, data, qos=0, retain=False):
        """Publish a dict as JSON. Returns True if paho accepted the message.

        While offline, normal messages are dropped (old live readings are of
        little use). For retained messages the latest value is remembered and
        sent after reconnecting.
        """
        payload = messages.encode(data)
        # The lock stops a reconnect from re-sending an older retained value
        # after this newer one.
        with self._lock:
            if retain:
                self._retained[topic] = (payload, qos)
            if not self.connected.is_set():
                log.debug("not connected, not sending to %s", topic)
                return False
            result = self.client.publish(topic, payload, qos=qos, retain=retain)
        if result.rc != 0:
            log.warning("publish to %s failed (rc=%s)", topic, result.rc)
            return False
        return True

    def stop(self):
        if self.connected.is_set():
            info = self.client.publish(self.config.status_topic,
                                       messages.encode({"status": "offline"}),
                                       qos=1, retain=True)
            try:
                info.wait_for_publish(timeout=2)
            except (RuntimeError, ValueError) as error:
                log.warning("could not send offline status: %s", error)
        self.client.disconnect()
        self.client.loop_stop()
        self.connected.clear()

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if reason_code.is_failure:
            log.error("broker refused the connection: %s", reason_code)
            return
        log.info("connected to broker")
        with self._lock:
            # Subscriptions are lost on reconnect (clean session), so renew them.
            for topic in self._subscriptions:
                client.subscribe(topic, qos=1)
            for topic, (payload, qos) in self._retained.items():
                client.publish(topic, payload, qos=qos, retain=True)
            client.publish(self.config.status_topic,
                           messages.encode({"status": "online"}), qos=1, retain=True)
            self.connected.set()

    def _on_disconnect(self, client, userdata, flags, reason_code, properties=None):
        self.connected.clear()
        log.warning("disconnected from broker: %s", reason_code)

    def _on_message(self, client, userdata, message):
        with self._lock:
            handler = self._subscriptions.get(message.topic)
        if handler is None:
            return
        try:
            handler(message.topic, message.payload, message.retain)
        except Exception:  # a bad message must never stop the network thread
            log.exception("error while handling message on %s", message.topic)


class ConsolePublisher:
    """Stand-in used by --dry-run: prints messages instead of sending them."""

    def subscribe(self, topic, handler):
        pass

    def start(self):
        log.info("dry run: no broker is used and no commands can be received")

    def publish(self, topic, data, qos=0, retain=False):
        print(f"{topic} {messages.encode(data).decode()}", flush=True)
        return True

    def stop(self):
        pass
