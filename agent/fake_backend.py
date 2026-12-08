"""Deterministic backend for local testing without Network or Edge."""
import datetime
import time

from .backend import BackendError


class FakeBackend:
    def __init__(self, config, clock=time.time):
        self.config = config
        self.clock = clock
        now = self.clock()
        self.power = {
            outlet: {"outlet": outlet, "power_w": 1.2, "timestamp": now}
            for outlet in config.allowed_outlets
        }
        self.waste = {
            outlet: {
                "outlet": outlet,
                "waste": True,
                "since": now - config.minimum_standby_seconds - 60,
                "power_w": 1.2,
                "timestamp": now,
                "observed": True,
            }
            for outlet in config.allowed_outlets
        }
        self.presence = {"empty": True, "timestamp": now}
        self.relays = {outlet: "on" for outlet in config.allowed_outlets}
        self.energy = {outlet: 12.5 for outlet in config.allowed_outlets}
        self.commands = []
        self.started = False

    def start(self):
        self.started = True

    def stop(self):
        self.started = False

    def _allowlisted(self, outlet):
        if outlet not in self.config.allowed_outlets:
            raise BackendError(f"outlet is not allow-listed: {outlet}")

    def read_power(self, outlet):
        self._allowlisted(outlet)
        if outlet not in self.power:
            raise BackendError(f"no power reading is available for {outlet}")
        return dict(self.power[outlet])

    def read_waste(self, outlet):
        self._allowlisted(outlet)
        return dict(self.waste.get(
            outlet, {"outlet": outlet, "waste": False, "observed": False}))

    def read_presence(self):
        if self.presence is None:
            raise BackendError("room presence is unavailable; refusing relay action")
        return dict(self.presence)

    def relay_state(self, outlet):
        self._allowlisted(outlet)
        return self.relays.get(outlet)

    def switch_off(self, outlet, request_id, timeout):
        self._allowlisted(outlet)
        command = {
            "outlet": outlet,
            "state": "off",
            "request_id": request_id,
            "timeout": timeout,
        }
        self.commands.append(command)
        self.relays[outlet] = "off"
        self.power[outlet] = {
            "outlet": outlet,
            "power_w": 0.0,
            "timestamp": self.clock(),
        }
        return {"ok": True, "request_id": request_id}

    def today_energy(self):
        now = datetime.datetime.fromtimestamp(
            self.clock(), datetime.timezone.utc)
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        return {
            "date_utc": midnight.date().isoformat(),
            "coverage_start_utc": midnight.isoformat(),
            "coverage_note": "Fake test data; not a measurement.",
            "outlets": [
                {"outlet": outlet, "energy_wh": self.energy[outlet]}
                for outlet in self.config.allowed_outlets
            ],
        }
