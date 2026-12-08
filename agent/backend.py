"""Backend contract shared by the agent service and test implementations."""
from typing import Protocol


class BackendError(ValueError):
    """Raised when a backend cannot provide data or complete an action."""


class AgentBackend(Protocol):
    def start(self):
        ...

    def stop(self):
        ...

    def read_power(self, outlet):
        ...

    def read_waste(self, outlet):
        ...

    def read_presence(self):
        ...

    def relay_state(self, outlet):
        ...

    def switch_off(self, outlet, request_id, timeout):
        ...

    def today_energy(self):
        ...
