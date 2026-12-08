"""MQTT connection used by the MCP server."""
import logging
import threading

from .state import AgentStateError

log = logging.getLogger(__name__)


class MqttGateway:
    def __init__(self, config, state, client_factory=None):
        self.config = config
        self.state = state
        self.connected = threading.Event()
        if client_factory is None:
            import paho.mqtt.client as mqtt
            client_factory = lambda client_id: mqtt.Client(
                mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
        self.client = client_factory("group6-agent-mcp")
        if config.mqtt_username:
            self.client.username_pw_set(
                config.mqtt_username,
                config.mqtt_password or None)
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message
        self.client.reconnect_delay_set(min_delay=1, max_delay=30)

    def start(self):
        self.client.connect_async(
            self.config.mqtt_host,
            self.config.mqtt_port,
            keepalive=self.config.mqtt_keepalive)
        self.client.loop_start()

    def stop(self):
        self.client.disconnect()
        self.client.loop_stop()
        self.connected.clear()

    def publish_json(self, topic, data, qos=1, retain=False):
        if not self.connected.is_set():
            raise AgentStateError("MQTT broker is not connected")
        import json
        result = self.client.publish(
            topic, json.dumps(data, separators=(",", ":"), allow_nan=False),
            qos=qos, retain=retain)
        if result.rc != 0:
            raise AgentStateError(f"MQTT publish failed with code {result.rc}")

    def wait_for_relay_result(self, request_id, timeout):
        return self.state.wait_for_relay_result(request_id, timeout)

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if reason_code.is_failure:
            log.error("MQTT broker refused the agent connection: %s", reason_code)
            return
        prefix = self.config.topic_prefix
        client.subscribe([
            (f"{prefix}/+/power", 0),
            (f"{prefix}/+/energy", 1),
            (f"{prefix}/+/relay/state", 1),
            (f"{prefix}/+/relay/result", 1),
            ("edge/waste/+", 1),
            ("edge/energy/+", 1),
            ("edge/presence", 1),
        ])
        self.connected.set()
        log.info("connected to MQTT broker %s:%s",
                 self.config.mqtt_host,
                 self.config.mqtt_port)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties=None):
        self.connected.clear()
        log.warning("disconnected from MQTT broker: %s", reason_code)

    def _on_message(self, client, userdata, message):
        try:
            self.state.ingest(message.topic, message.payload)
        except (ValueError, UnicodeError) as error:
            log.warning("ignored invalid MQTT message on %s: %s",
                        message.topic, error)
