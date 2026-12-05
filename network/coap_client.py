"""CoAP access to one node, plus a mock node for simulation mode.

Both classes offer the same three methods, so the bridge can use either:
    observe_power()   async generator of raw payloads from /power
    get_energy()      raw payload from /energy
    put_relay(state)  raw payload confirming the new relay state

aiocoap is imported only when a real CoAP node is used, so simulation mode
and most tests work without it.
"""
import asyncio
import random

from . import messages
from .logger import get_logger

log = get_logger("coap")
JSON_CONTENT_FORMAT = 50


class CoapError(Exception):
    """Any failure while talking to a node."""


async def create_context():
    """Create the aiocoap client context (one is enough for all nodes)."""
    import aiocoap
    return await aiocoap.Context.create_client_context()


class CoapNodeClient:
    def __init__(self, context, node, timeout=5.0, stale_timeout=30.0):
        self.context = context
        self.node = node
        self.timeout = timeout
        self.stale_timeout = stale_timeout

    async def _request(self, code_name, resource, payload=b""):
        import aiocoap
        message = aiocoap.Message(code=getattr(aiocoap, code_name),
                                  uri=self.node.uri(resource), payload=payload)
        try:
            response = await asyncio.wait_for(
                self.context.request(message).response, self.timeout)
        except asyncio.TimeoutError:
            raise CoapError(f"{code_name} /{resource}: timeout") from None
        except Exception as error:  # network and protocol errors from aiocoap
            raise CoapError(f"{code_name} /{resource}: {error!r}") from error
        self._check(response, resource)
        return response.payload

    @staticmethod
    def _check(response, resource):
        if not response.code.is_successful():
            raise CoapError(f"/{resource} answered {response.code}")

    async def get_energy(self):
        return await self._request("GET", "energy")

    async def get_power(self):
        return await self._request("GET", "power")

    async def put_relay(self, state):
        if state not in messages.RELAY_STATES:
            raise ValueError(f"relay state not allowed: {state!r}")
        # The firmware takes plain text and answers without a payload, so read
        # the state back to confirm what the relay is really set to.
        await self._request("PUT", "relay", state.upper().encode())
        reply = await self._request("GET", "relay")
        try:
            confirmed = messages.parse_relay_text(reply)
        except messages.ValidationError as error:
            raise CoapError(f"GET /relay: {error}") from None
        return messages.encode({"node_id": self.node.node_id, "state": confirmed})

    async def observe_power(self):
        """Yield /power payloads. Raises CoapError when the observation is lost.

        The caller (the bridge) is responsible for registering again.
        """
        import aiocoap
        message = aiocoap.Message(code=aiocoap.GET, uri=self.node.uri("power"),
                                  observe=0)
        request = self.context.request(message)
        try:
            first = await asyncio.wait_for(request.response, self.timeout)
            self._check(first, "power")
            yield first.payload
            if first.opt.observe is None:
                raise CoapError("node did not accept Observe on /power")
            updates = request.observation.__aiter__()
            while True:
                # Silence usually means the node rebooted or left the Wi-Fi.
                response = await asyncio.wait_for(updates.__anext__(),
                                                  self.stale_timeout)
                self._check(response, "power")
                yield response.payload
        except CoapError:
            raise
        except asyncio.TimeoutError:
            raise CoapError("no data from /power within the time limit") from None
        except StopAsyncIteration:
            raise CoapError("observation ended") from None
        except Exception as error:
            raise CoapError(f"observation failed: {error!r}") from error
        finally:
            if request.observation is not None:
                request.observation.cancel()


class MockNodeClient:
    """Pretends to be a node. Used by --simulate; no network traffic at all."""

    def __init__(self, node_id, interval=1.0, rng=None):
        self.node_id = node_id
        self.interval = interval
        self.rng = rng or random.Random()
        self.relay = "on"
        self.energy_wh = 0.0

    def read_power(self):
        power = round(self.rng.uniform(10, 20), 2) if self.relay == "on" else 0.0
        self.energy_wh += power * self.interval / 3600
        return messages.encode({"node_id": self.node_id, "power_w": power})

    async def get_power(self):
        return self.read_power()

    async def observe_power(self):
        while True:
            yield self.read_power()
            await asyncio.sleep(self.interval)

    async def get_energy(self):
        return messages.encode({"node_id": self.node_id,
                                "energy_wh": round(self.energy_wh, 6)})

    async def put_relay(self, state):
        if state not in messages.RELAY_STATES:
            raise ValueError(f"relay state not allowed: {state!r}")
        self.relay = state
        return messages.encode({"node_id": self.node_id, "state": state})
