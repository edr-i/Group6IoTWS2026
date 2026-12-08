"""The bridge between the nodes (CoAP) and Edge/Agent (MQTT).

Run from the folder that contains "network":
    python -m network.bridge                        real CoAP nodes
    python -m network.bridge --simulate             mock nodes, real broker
    python -m network.bridge --simulate --dry-run   no broker, print messages
"""
import argparse
import asyncio
import signal
from dataclasses import replace

from . import messages
from .coap_client import CoapError, CoapNodeClient, MockNodeClient, create_context
from .config import ConfigError, Node, load_config
from .logger import get_logger, setup_logging
from .mqtt_client import ConsolePublisher, MqttClient

log = get_logger("bridge")
COMMAND_QUEUE_SIZE = 5


class Bridge:
    def __init__(self, config, mqtt, node_clients):
        """node_clients is a dict: node_id -> CoapNodeClient or MockNodeClient."""
        self.config = config
        self.mqtt = mqtt
        self.nodes = node_clients
        self._queues = {}
        self._online = {}
        self._loop = None

    def _topic(self, node_id, suffix):
        return messages.topic(self.config.topic_prefix, node_id, suffix)

    async def run(self):
        """Run until cancelled."""
        self._loop = asyncio.get_running_loop()
        tasks = []
        for node_id in self.nodes:
            self._queues[node_id] = asyncio.Queue(maxsize=COMMAND_QUEUE_SIZE)
            self.mqtt.subscribe(self._topic(node_id, "relay/set"),
                                self._command_handler(node_id))
        try:
            self.mqtt.start()
            for node_id in self.nodes:
                tasks += [asyncio.create_task(self._power_loop(node_id)),
                          asyncio.create_task(self._energy_loop(node_id)),
                          asyncio.create_task(self._relay_loop(node_id))]
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            for node_id in self.nodes:
                self._set_online(node_id, False)
            self.mqtt.stop()

    def _set_online(self, node_id, online):
        if self._online.get(node_id) == online:
            return
        self._online[node_id] = online
        self.mqtt.publish(self._topic(node_id, "status"),
                          {"node_id": node_id,
                           "status": "online" if online else "offline",
                           "timestamp": messages.now_unix()},
                          qos=1, retain=True)

    async def _power_loop(self, node_id):
        """Observe /power forever, re-registering with increasing delays."""
        delay = self.config.reconnect_min_delay
        while True:
            try:
                async for payload in self.nodes[node_id].observe_power():
                    if self.handle_power(node_id, payload):
                        delay = self.config.reconnect_min_delay
                log.warning("%s: observation ended", node_id)
            except CoapError as error:
                log.warning("%s: %s", node_id, error)
            except Exception:
                log.exception("%s: unexpected error while observing", node_id)
            self._set_online(node_id, False)
            log.info("%s: trying again in %.1f s", node_id, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, self.config.reconnect_max_delay)

    def handle_power(self, node_id, payload):
        try:
            data = messages.parse_power(payload, node_id, self.config.max_power_w)
        except messages.ValidationError as error:
            log.warning("%s: invalid power data: %s", node_id, error)
            return False
        self._set_online(node_id, True)
        self.mqtt.publish(self._topic(node_id, "power"), data, qos=0)
        return True

    async def _energy_loop(self, node_id):
        while True:
            await self.poll_energy(node_id)
            await asyncio.sleep(self.config.energy_interval)

    async def poll_energy(self, node_id):
        try:
            payload = await self.nodes[node_id].get_energy()
            data = messages.parse_energy(payload, node_id)
        except (CoapError, messages.ValidationError) as error:
            log.warning("%s: energy not available: %s", node_id, error)
            return False
        except Exception:
            log.exception("%s: unexpected error while reading energy", node_id)
            return False
        self.mqtt.publish(self._topic(node_id, "energy"), data, qos=1)
        return True

    def _command_handler(self, node_id):
        def handler(topic, payload, retained):
            # Called from the MQTT thread: hand over to the asyncio loop safely.
            self._loop.call_soon_threadsafe(self.queue_command, node_id,
                                            payload, retained)
        return handler

    def queue_command(self, node_id, payload, retained=False):
        """Validate a relay command and queue it. Returns True if accepted."""
        if retained:
            # A stored old command must never switch a relay after a restart.
            log.warning("%s: retained relay command ignored", node_id)
            return False
        try:
            command = messages.parse_relay_command(payload, node_id)
        except messages.ValidationError as error:
            log.warning("%s: relay command rejected: %s", node_id, error)
            self._publish_result(node_id, None, False, str(error))
            return False
        try:
            self._queues[node_id].put_nowait(command)
        except asyncio.QueueFull:
            self._publish_result(node_id, command[1], False, "too many pending commands")
            return False
        return True

    async def _relay_loop(self, node_id):
        while True:
            state, request_id = await self._queues[node_id].get()
            await self.send_relay(node_id, state, request_id)

    async def send_relay(self, node_id, state, request_id=None):
        """Send one command. It is not retried: the sender decides what to do."""
        try:
            reply = await self.nodes[node_id].put_relay(state)
            confirmed = messages.parse_relay_state(reply, node_id)
        except (CoapError, messages.ValidationError) as error:
            log.error("%s: relay command failed: %s", node_id, error)
            self._publish_result(node_id, request_id, False, str(error))
            return False
        except Exception:
            log.exception("%s: unexpected relay error", node_id)
            self._publish_result(node_id, request_id, False, "internal error")
            return False
        # Publish what the node reports, not what was requested.
        self.mqtt.publish(self._topic(node_id, "relay/state"),
                          {"node_id": node_id, "state": confirmed,
                           "timestamp": messages.now_unix()}, qos=1, retain=True)
        ok = confirmed == state
        self._publish_result(node_id, request_id, ok,
                             None if ok else "node reported a different state")
        return ok

    def _publish_result(self, node_id, request_id, ok, error):
        self.mqtt.publish(self._topic(node_id, "relay/result"),
                          {"node_id": node_id, "request_id": request_id, "ok": ok,
                           "error": error, "timestamp": messages.now_unix()}, qos=1)


async def run_bridge(config, simulate=False, dry_run=False, duration=None):
    context = None
    if simulate:
        nodes = config.nodes or (Node("node_01", "simulated"),)
        clients = {n.node_id: MockNodeClient(n.node_id) for n in nodes}
    else:
        if not config.nodes:
            raise ConfigError("NODES is not set (see .env.example)")
    mqtt = ConsolePublisher() if dry_run else MqttClient(config)
    if not simulate:
        context = await create_context()
        clients = {n.node_id: CoapNodeClient(context, n, config.coap_timeout,
                                             config.observe_stale_timeout)
                   for n in config.nodes}

    task = asyncio.create_task(Bridge(config, mqtt, clients).run())
    try:
        # SIGTERM is what "systemctl stop" sends on Linux.
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)
    except NotImplementedError:  # Windows
        pass
    try:
        done, _ = await asyncio.wait({task}, timeout=duration)
        if done and not task.cancelled():
            task.result()  # re-raise unexpected errors
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        if context is not None:
            await context.shutdown()


def main(argv=None):
    parser = argparse.ArgumentParser(description="CoAP to MQTT bridge")
    parser.add_argument("--simulate", action="store_true", help="use mock nodes")
    parser.add_argument("--dry-run", action="store_true",
                        help="print MQTT messages instead of using a broker")
    parser.add_argument("--duration", type=float, help="stop after N seconds")
    parser.add_argument("--energy-interval", type=float, help="override ENERGY_INTERVAL")
    args = parser.parse_args(argv)
    try:
        config = load_config()
        if args.energy_interval and args.energy_interval > 0:
            config = replace(config, energy_interval=args.energy_interval)
        setup_logging(config.log_level)
        asyncio.run(run_bridge(config, args.simulate, args.dry_run, args.duration))
    except KeyboardInterrupt:
        pass
    except (ValueError, ImportError) as error:
        hint = " (run: pip install -r network/requirements.txt)" if isinstance(error, ImportError) else ""
        raise SystemExit(f"error: {error}{hint}")


if __name__ == "__main__":
    main()
