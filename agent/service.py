"""Business rules exposed to the MCP server."""
import json
import math
import time
import uuid

from .backend import AgentBackend, BackendError


class AgentError(ValueError):
    """Raised when a requested agent operation is unsafe or unavailable."""


class AgentService:
    def __init__(self, config, backend: AgentBackend, clock=None):
        self.config = config
        self.backend = backend
        self.clock = clock or time.time

    def start(self):
        self.backend.start()

    def stop(self):
        self.backend.stop()

    def list_outlets(self):
        return list(self.config.allowed_outlets)

    def _allowlisted(self, outlet):
        if outlet not in self.config.allowed_outlets:
            raise AgentError(f"outlet is not allow-listed: {outlet}")

    def _read_power(self, outlet):
        self._allowlisted(outlet)
        try:
            reading = self.backend.read_power(outlet)
        except BackendError as error:
            raise AgentError(str(error)) from error
        if not isinstance(reading, dict):
            raise AgentError("backend returned an invalid power reading")
        watts = reading.get("power_w")
        timestamp = reading.get("timestamp")
        if (isinstance(watts, bool) or not isinstance(watts, (int, float))
                or not math.isfinite(watts)
                or not 0 <= watts <= self.config.max_power_w):
            raise AgentError("backend returned an invalid power reading")
        if (isinstance(timestamp, bool)
                or not isinstance(timestamp, (int, float))
                or not math.isfinite(timestamp) or timestamp <= 0):
            raise AgentError("backend returned an invalid power timestamp")
        age = self.clock() - timestamp
        if age < -300:
            raise AgentError(f"power timestamp for {outlet} is in the future")
        if age > self.config.power_max_age_seconds:
            raise AgentError(f"power reading for {outlet} is stale")
        return {**reading, "age_seconds": max(0.0, age)}

    def read_power(self, outlet):
        return self._read_power(outlet)

    def read_waste(self, outlet):
        self._allowlisted(outlet)
        try:
            waste = self.backend.read_waste(outlet)
        except BackendError as error:
            raise AgentError(str(error)) from error
        if (not isinstance(waste, dict)
                or not isinstance(waste.get("waste"), bool)):
            raise AgentError("backend returned an invalid standby-waste state")
        return waste

    def _require_empty_room(self):
        try:
            presence = self.backend.read_presence()
        except BackendError as error:
            raise AgentError(str(error)) from error
        if not isinstance(presence, dict) or not isinstance(
                presence.get("empty"), bool):
            raise AgentError("backend returned invalid room-presence state")
        timestamp = presence.get("timestamp")
        if (isinstance(timestamp, bool)
                or not isinstance(timestamp, (int, float))
                or not math.isfinite(timestamp) or timestamp <= 0):
            raise AgentError("backend returned an invalid presence timestamp")
        age = self.clock() - timestamp
        if age < -300:
            raise AgentError("room-presence timestamp is in the future")
        if age > self.config.presence_max_age_seconds:
            raise AgentError("room-presence reading is stale; refusing relay action")
        if not presence["empty"]:
            raise AgentError("room is not confirmed empty; refusing relay action")
        return presence

    def estimate_savings(self, outlet, duration_hours=14.0):
        reading = self._read_power(outlet)
        if (isinstance(duration_hours, bool)
                or not isinstance(duration_hours, (int, float))
                or not math.isfinite(duration_hours)
                or not 0 < duration_hours <= 24):
            raise AgentError("duration_hours must be greater than 0 and at most 24")
        energy_kwh = reading["power_w"] * float(duration_hours) / 1000
        return {
            "outlet": outlet,
            "power_w": reading["power_w"],
            "duration_hours": float(duration_hours),
            "estimated_energy_kwh": round(energy_kwh, 6),
            "estimated_savings_eur": round(
                energy_kwh * self.config.electricity_price_eur_per_kwh, 4),
            "electricity_price_eur_per_kwh":
                self.config.electricity_price_eur_per_kwh,
            "assumption": "Power remains constant for the requested duration.",
        }

    def switch_off(self, outlet):
        reading = self._read_power(outlet)
        waste = self.read_waste(outlet)
        if not waste["waste"]:
            raise AgentError(f"{outlet} is not flagged as standby waste")
        if not (self.config.standby_min_w <= reading["power_w"]
                <= self.config.standby_max_w):
            raise AgentError(
                f"{outlet} is outside the configured standby power band")
        since = waste.get("since")
        if (isinstance(since, bool) or not isinstance(since, (int, float))
                or not math.isfinite(since) or since <= 0):
            raise AgentError("backend returned an invalid standby start time")
        if self.clock() - since < self.config.minimum_standby_seconds:
            raise AgentError(
                f"{outlet} has not been in standby for the required duration")
        self._require_empty_room()
        try:
            if self.backend.relay_state(outlet) == "off":
                return {"outlet": outlet, "state": "off",
                        "message": "relay is already confirmed off"}
        except BackendError as error:
            raise AgentError(str(error)) from error

        request_id = uuid.uuid4().hex
        try:
            result = self.backend.switch_off(
                outlet, request_id, self.config.relay_result_timeout_seconds)
        except BackendError as error:
            raise AgentError(str(error)) from error
        if not isinstance(result, dict):
            raise AgentError("backend returned an invalid relay result")
        if not result.get("ok"):
            raise AgentError(
                result.get("error") or f"network did not confirm switch-off for {outlet}")
        return {"outlet": outlet, "state": "off",
                "request_id": request_id, "confirmed": True}

    def outlets_resource(self):
        return json.dumps({"outlets": self.list_outlets()}, separators=(",", ":"))

    def today_energy_resource(self):
        try:
            return json.dumps(self.backend.today_energy(),
                              separators=(",", ":"))
        except BackendError as error:
            raise AgentError(str(error)) from error
