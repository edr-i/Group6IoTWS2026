"""A fake ESP32: a real CoAP server with /power (observable), /energy, /relay.

Lets you test the real CoAP client over the network without hardware.
    python -m network.simulator
Address and port come from SIM_BIND_HOST and SIM_BIND_PORT.
"""
import asyncio

from . import messages
from .coap_client import JSON_CONTENT_FORMAT, MockNodeClient
from .config import ConfigError, environment, parse_port
from .logger import get_logger, setup_logging

log = get_logger("simulator")


async def start_server(node, host, port):
    """Start the server and return (context, background_task)."""
    import aiocoap
    import aiocoap.resource as resource

    def reply(payload, code=aiocoap.CONTENT):
        message = aiocoap.Message(code=code, payload=payload)
        message.opt.content_format = JSON_CONTENT_FORMAT
        return message

    class Power(resource.ObservableResource):
        async def render_get(self, request):
            return reply(node.read_power())

    class Energy(resource.Resource):
        async def render_get(self, request):
            return reply(await node.get_energy())

    class Relay(resource.Resource):
        async def render_get(self, request):
            return aiocoap.Message(code=aiocoap.CONTENT,
                                   payload=node.relay.upper().encode())

        async def render_put(self, request):
            try:
                state = messages.parse_relay_text(request.payload)
            except messages.ValidationError:
                return aiocoap.Message(code=aiocoap.BAD_REQUEST)
            log.info("relay -> %s", state)
            await node.put_relay(state)
            return aiocoap.Message(code=aiocoap.CHANGED)

    power = Power()
    site = resource.Site()
    site.add_resource(["power"], power)
    site.add_resource(["energy"], Energy())
    site.add_resource(["relay"], Relay())
    context = await aiocoap.Context.create_server_context(site, bind=(host, port))

    async def notify():
        while True:
            await asyncio.sleep(node.interval)
            power.updated_state()  # sends a notification to all observers

    return context, asyncio.create_task(notify())


async def main():
    env = environment()
    host = env.get("SIM_BIND_HOST")
    if not host:
        raise ConfigError("SIM_BIND_HOST is not set (see .env.example)")
    port = parse_port(env.get("SIM_BIND_PORT") or "5683")
    node = MockNodeClient(env.get("SIM_NODE_ID") or "node_01")
    context, task = await start_server(node, host, port)
    log.info("fake node %s listening on %s:%s", node.node_id, host, port)
    try:
        await asyncio.Event().wait()
    finally:
        task.cancel()
        await context.shutdown()


if __name__ == "__main__":
    setup_logging()
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except (ValueError, ImportError, OSError) as error:
        hint = " (run: pip install -r network/requirements.txt)" if isinstance(error, ImportError) else ""
        raise SystemExit(f"error: {error}{hint}")
