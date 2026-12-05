"""Configuration, read from environment variables and an optional .env file.

No network addresses or passwords are written into the code. See .env.example.
"""
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_ENV_FILE = Path(__file__).with_name(".env")
NODE_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,32}")


class ConfigError(ValueError):
    """Raised when the configuration is missing or invalid."""


@dataclass(frozen=True)
class Node:
    node_id: str
    host: str
    port: int = 5683

    def uri(self, resource):
        host = f"[{self.host}]" if ":" in self.host else self.host  # IPv6
        return f"coap://{host}:{self.port}/{resource}"


@dataclass(frozen=True)
class Config:
    mqtt_host: str = ""
    mqtt_port: int = 1883
    mqtt_username: str = ""
    mqtt_password: str = field(default="", repr=False)  # never printed
    mqtt_client_id: str = "network-bridge"
    mqtt_keepalive: int = 30
    topic_prefix: str = "lab/bench"
    status_topic: str = "lab/network/status"
    nodes: tuple = ()
    coap_timeout: float = 5.0
    observe_stale_timeout: float = 30.0
    energy_interval: float = 10.0
    reconnect_min_delay: float = 1.0
    reconnect_max_delay: float = 30.0
    max_power_w: float = 4000.0
    log_level: str = "INFO"


def read_env_file(path):
    """Parse simple KEY=VALUE lines. Blank lines and # comments are ignored."""
    values = {}
    path = Path(path)
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def environment(env_file=DEFAULT_ENV_FILE):
    """Values from the .env file, overridden by real environment variables."""
    return {**read_env_file(env_file), **os.environ}


def parse_port(text):
    try:
        port = int(text)
    except ValueError:
        raise ConfigError(f"invalid port: {text!r}") from None
    if not 1 <= port <= 65535:
        raise ConfigError(f"port out of range: {port}")
    return port


def parse_nodes(text):
    """Parse 'node_01=host:port,node_02=host' into a tuple of Node objects."""
    nodes = []
    for item in filter(None, (part.strip() for part in text.split(","))):
        node_id, sep, address = item.partition("=")
        node_id, address = node_id.strip(), address.strip()
        if not sep or not address or not NODE_ID_PATTERN.fullmatch(node_id):
            raise ConfigError(f"invalid NODES entry: {item!r}")
        port = 5683
        if address.startswith("["):  # [IPv6]:port
            host, _, rest = address[1:].partition("]")
            if rest.startswith(":"):
                port = parse_port(rest[1:])
        elif address.count(":") == 1:
            host, port_text = address.split(":")
            port = parse_port(port_text)
        else:
            host = address
        if not host:
            raise ConfigError(f"missing host in NODES entry: {item!r}")
        if any(n.node_id == node_id for n in nodes):
            raise ConfigError(f"duplicate node id: {node_id}")
        nodes.append(Node(node_id, host, port))
    return tuple(nodes)


def load_config(env=None):
    """Build a Config. Pass a dict as `env` to bypass the real environment."""
    env = environment() if env is None else env
    values = {}

    for name in ("mqtt_host", "mqtt_username", "mqtt_password", "mqtt_client_id",
                 "topic_prefix", "status_topic", "log_level"):
        if env.get(name.upper()):
            values[name] = env[name.upper()]

    if env.get("MQTT_PORT"):
        values["mqtt_port"] = parse_port(env["MQTT_PORT"])

    for name, kind in (("mqtt_keepalive", int), ("coap_timeout", float),
                       ("observe_stale_timeout", float), ("energy_interval", float),
                       ("reconnect_min_delay", float), ("reconnect_max_delay", float),
                       ("max_power_w", float)):
        text = env.get(name.upper())
        if not text:
            continue
        try:
            number = kind(text)
        except ValueError:
            raise ConfigError(f"{name.upper()} must be a number") from None
        if not 0 < number < float("inf"):
            raise ConfigError(f"{name.upper()} must be positive")
        values[name] = number

    values["nodes"] = parse_nodes(env.get("NODES", ""))
    config = Config(**values)

    for topic in (config.topic_prefix, config.status_topic):
        if "+" in topic or "#" in topic or topic.startswith("/") or topic.endswith("/"):
            raise ConfigError(f"invalid MQTT topic setting: {topic!r}")
    if config.reconnect_min_delay > config.reconnect_max_delay:
        raise ConfigError("RECONNECT_MIN_DELAY is larger than RECONNECT_MAX_DELAY")
    return config
