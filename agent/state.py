"""Validated, thread-safe cache for messages shared by Network and Edge."""
import json
import math
import threading
import time

from network import messages

from .backend import BackendError


class AgentStateError(BackendError):
    """Raised when required, validated system state is unavailable."""


class AgentState:
    def __init__(self, config, network_config, clock=time.time):
        self.config = config
        self.network_config = network_config
        self.clock = clock
        self._condition = threading.Condition()
        self._power = {}
        self._waste = {}
        self._presence = None
        self._energy = {}
        self._relay_state = {}
        self._relay_results = {}

    def ingest(self, topic, payload):
        """Validate and cache a message; unrelated topics are ignored."""
        prefix = self.network_config.topic_prefix + "/"
        if topic.startswith(prefix):
            self._ingest_network(topic[len(prefix):], payload)
        elif topic.startswith("edge/"):
            self._ingest_edge(topic, payload)

    def _allowed(self, outlet):
        if outlet not in self.config.allowed_outlets:
            raise AgentStateError(f"outlet is not allow-listed: {outlet}")

    def _ingest_network(self, relative_topic, payload):
        parts = relative_topic.split("/")
        if not parts or parts[0] not in self.config.allowed_outlets:
            return
        outlet = parts[0]
        if len(parts) == 2 and parts[1] == "power":
            data = messages.parse_power(
                payload, outlet, self.network_config.max_power_w)
            with self._condition:
                self._power[outlet] = data
                self._condition.notify_all()
            return

        if len(parts) == 3 and parts[1:] == ["relay", "state"]:
            data = messages.decode_object(payload)
            if data.get("node_id", outlet) != outlet:
                raise AgentStateError("relay state node_id does not match its topic")
            state = data.get("state")
            if state not in messages.RELAY_STATES:
                raise AgentStateError("relay state must be on or off")
            with self._condition:
                self._relay_state[outlet] = state
            return

        if len(parts) == 3 and parts[1:] == ["relay", "result"]:
            data = messages.decode_object(payload)
            request_id = data.get("request_id")
            if not isinstance(request_id, str) or not request_id:
                return
            if not isinstance(data.get("ok"), bool):
                raise AgentStateError("relay result ok must be boolean")
            with self._condition:
                self._relay_results[request_id] = data
                self._condition.notify_all()

    def _ingest_edge(self, topic, payload):
        parts = topic.split("/")
        if len(parts) == 3 and parts[1] == "waste":
            outlet = parts[2]
            if outlet not in self.config.allowed_outlets:
                return
            data = messages.decode_object(payload)
            if data.get("node", outlet) != outlet:
                raise AgentStateError("waste node does not match its topic")
            if not isinstance(data.get("waste"), bool):
                raise AgentStateError("waste must be boolean")
            power = data.get("power_w")
            if (isinstance(power, bool) or not isinstance(power, (int, float))
                    or not math.isfinite(power)
                    or not 0 <= power <= self.network_config.max_power_w):
                raise AgentStateError("waste power_w is invalid")
            since = data.get("since")
            timestamp = data.get("ts")
            for name, value in (("since", since), ("ts", timestamp)):
                if (isinstance(value, bool) or not isinstance(value, (int, float))
                        or not math.isfinite(value) or value <= 0):
                    raise AgentStateError(f"waste {name} is invalid")
            with self._condition:
                self._waste[outlet] = {
                    "outlet": outlet,
                    "waste": data["waste"],
                    "since": float(since),
                    "power_w": float(power),
                    "timestamp": float(timestamp),
                }
                self._condition.notify_all()
            return

        if topic == "edge/presence":
            data = messages.decode_object(payload)
            empty = data.get("empty")
            timestamp = data.get("timestamp")
            if not isinstance(empty, bool):
                raise AgentStateError("presence empty must be boolean")
            if (isinstance(timestamp, bool) or not isinstance(timestamp, (int, float))
                    or not math.isfinite(timestamp) or timestamp <= 0):
                raise AgentStateError("presence timestamp must be a Unix timestamp")
            with self._condition:
                self._presence = {"empty": empty, "timestamp": float(timestamp)}
                self._condition.notify_all()
            return

        if len(parts) == 3 and parts[1] == "energy":
            outlet = parts[2]
            if outlet not in self.config.allowed_outlets:
                return
            data = messages.decode_object(payload)
            if data.get("node") != outlet:
                raise AgentStateError("energy node does not match its topic")
            start = data.get("start_hour")
            energy = data.get("energy_wh")
            for name, value in (("start_hour", start), ("energy_wh", energy)):
                if (isinstance(value, bool) or not isinstance(value, (int, float))
                        or not math.isfinite(value) or value < 0):
                    raise AgentStateError(f"energy {name} is invalid")
            with self._condition:
                self._energy[outlet] = {
                    "outlet": outlet,
                    "start_hour": float(start),
                    "energy_wh": float(energy),
                }

    def power(self, outlet):
        self._allowed(outlet)
        with self._condition:
            data = self._power.get(outlet)
        if data is None:
            raise AgentStateError(f"no power reading is available for {outlet}")
        age = self.clock() - data["timestamp"]
        if age < -300:
            raise AgentStateError(f"power timestamp for {outlet} is in the future")
        if age > self.config.power_max_age_seconds:
            raise AgentStateError(f"power reading for {outlet} is stale")
        return {**data, "age_seconds": max(0.0, age)}

    def waste(self, outlet):
        self._allowed(outlet)
        with self._condition:
            data = self._waste.get(outlet)
        if data is None:
            return {"outlet": outlet, "waste": False, "observed": False}
        return {**data, "observed": True}

    def presence(self):
        with self._condition:
            data = self._presence
        if data is None:
            raise AgentStateError("room presence is unavailable; refusing relay action")
        return data

    def relay_state(self, outlet):
        self._allowed(outlet)
        with self._condition:
            return self._relay_state.get(outlet)

    def wait_for_relay_result(self, request_id, timeout):
        deadline = time.monotonic() + timeout
        with self._condition:
            while request_id not in self._relay_results:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AgentStateError(
                        f"timed out waiting for relay confirmation ({request_id})")
                self._condition.wait(remaining)
            return self._relay_results.pop(request_id)

    def today_energy(self, db_path):
        """Return today's recorded energy totals from the Edge SQLite database."""
        import datetime
        import sqlite3
        from pathlib import Path

        path = Path(db_path)
        if not path.is_file():
            raise AgentStateError(f"edge energy database not found: {path}")
        now = datetime.datetime.fromtimestamp(
            self.clock(), datetime.timezone.utc)
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        uri = path.resolve().as_uri() + "?mode=ro"
        try:
            db = sqlite3.connect(uri, uri=True)
            try:
                rows = db.execute(
                    "SELECT node, start_hour, energy_wh FROM energy "
                    "WHERE start_hour >= ? ORDER BY start_hour",
                    (int(midnight.timestamp()),)).fetchall()
            finally:
                db.close()
        except sqlite3.Error as error:
            raise AgentStateError(f"could not read edge energy database: {error}") from error

        totals = {outlet: 0.0 for outlet in self.config.allowed_outlets}
        first_record = None
        for outlet, start, energy_wh in rows:
            if outlet not in totals:
                continue
            if (isinstance(start, bool) or not isinstance(start, (int, float))
                    or isinstance(energy_wh, bool)
                    or not isinstance(energy_wh, (int, float))
                    or not math.isfinite(start) or not math.isfinite(energy_wh)
                    or energy_wh < 0):
                raise AgentStateError("edge energy database contains invalid values")
            totals[outlet] += energy_wh
            first_record = start if first_record is None else min(first_record, start)

        return {
            "date_utc": midnight.date().isoformat(),
            "coverage_start_utc": (
                datetime.datetime.fromtimestamp(first_record, datetime.timezone.utc)
                .isoformat() if first_record is not None else None),
            "coverage_note": (
                "Totals include recorded rows from the first period today; "
                "missing periods are not inferred."
            ),
            "outlets": [
                {"outlet": outlet, "energy_wh": round(totals[outlet], 4)}
                for outlet in self.config.allowed_outlets
            ],
        }
