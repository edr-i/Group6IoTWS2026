"""MQTT topic names, JSON helpers and validation of incoming data."""
import json
import math
import time

MAX_PAYLOAD_BYTES = 1024
RELAY_STATES = ("on", "off")
MAX_REQUEST_ID_LENGTH = 64
# Timestamps are Unix time in UTC. Set to True for milliseconds instead of seconds.
TIMESTAMP_IN_MS = False


class ValidationError(ValueError):
    """Raised for any message that must not be forwarded."""


def topic(prefix, node_id, suffix):
    return f"{prefix}/{node_id}/{suffix}"


def now_unix():
    """Current time as a Unix timestamp (UTC), e.g. 1796472000 (seconds)."""
    return int(time.time() * 1000) if TIMESTAMP_IN_MS else int(time.time())


def encode(data):
    return json.dumps(data, separators=(",", ":"), allow_nan=False).encode()


def decode_object(payload):
    """Turn bytes into a dict, rejecting oversized or malformed input."""
    if len(payload) > MAX_PAYLOAD_BYTES:
        raise ValidationError("payload too large")
    try:
        data = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise ValidationError("payload is not valid UTF-8 JSON") from None
    if not isinstance(data, dict):
        raise ValidationError("payload must be a JSON object")
    return data


def _check_node_id(data, node_id):
    if "node_id" in data and data["node_id"] != node_id:
        raise ValidationError(f"node_id does not match {node_id}")


def _number(data, key, maximum):
    value = data.get(key)
    # bool is a subclass of int in Python, so exclude it explicitly
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValidationError(f"{key} must be a number")
    if not 0 <= value <= maximum or not math.isfinite(value):
        raise ValidationError(f"{key} out of range")
    return value


def _timestamp(data):
    """Keep the node's timestamp if present; otherwise use the gateway clock."""
    value = data.get("timestamp")
    if value is None:
        return now_unix()
    # Passed on unchanged, so the node must use the same unit as TIMESTAMP_IN_MS.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValidationError("timestamp must be a Unix number")
    if not math.isfinite(value) or value <= 0:
        raise ValidationError("timestamp out of range")
    return value


def _measurement(payload, node_id, key, maximum):
    data = decode_object(payload)
    _check_node_id(data, node_id)
    return {"node_id": node_id, key: _number(data, key, maximum),
            "timestamp": _timestamp(data)}


def parse_power(payload, node_id, max_power_w):
    return _measurement(payload, node_id, "power_w", max_power_w)


def parse_energy(payload, node_id):
    return _measurement(payload, node_id, "energy_wh", 1e12)


def parse_relay_state(payload, node_id):
    """Validate a relay command, or the node's confirmation of one."""
    data = decode_object(payload)
    _check_node_id(data, node_id)
    state = data.get("state")
    if state not in RELAY_STATES:
        raise ValidationError('state must be "on" or "off"')
    return state


def parse_relay_text(payload):
    """The ESP32 /relay resource uses plain text: b"ON" or b"OFF"."""
    for state in RELAY_STATES:
        if payload == state.upper().encode():
            return state
    raise ValidationError('relay payload must be "ON" or "OFF"')


def parse_relay_command(payload, node_id):
    """Return (state, request_id). request_id is optional."""
    state = parse_relay_state(payload, node_id)
    data = decode_object(payload)
    unknown = set(data) - {"state", "node_id", "request_id"}
    if unknown:
        raise ValidationError(f"unknown fields: {sorted(unknown)}")
    request_id = data.get("request_id")
    if request_id is not None and (
            not isinstance(request_id, str) or len(request_id) > MAX_REQUEST_ID_LENGTH):
        raise ValidationError("request_id must be a short string")
    return state, request_id
