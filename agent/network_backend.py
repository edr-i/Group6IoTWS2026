"""Adapter between the independent agent service and Network/Edge interfaces."""
import time

from .backend import BackendError
from .mqtt import MqttGateway
from .state import AgentState, AgentStateError


class NetworkBackend:
    def __init__(self, config, network_config, clock=time.time):
        self.config = config
        self.network_config = network_config
        configured = {node.node_id for node in network_config.nodes}
        if configured and not set(config.allowed_outlets) <= configured:
            raise BackendError(
                "AGENT_ALLOWED_OUTLETS must be a subset of configured NODES")
        self.state = AgentState(config, network_config, clock=clock)
        self.mqtt = MqttGateway(network_config, self.state)

    def start(self):
        self.mqtt.start()

    def stop(self):
        self.mqtt.stop()

    def read_power(self, outlet):
        return self.state.power(outlet)

    def read_waste(self, outlet):
        return self.state.waste(outlet)

    def read_presence(self):
        return self.state.presence()

    def relay_state(self, outlet):
        return self.state.relay_state(outlet)

    def switch_off(self, outlet, request_id, timeout):
        topic = (
            f"{self.network_config.topic_prefix}/{outlet}/relay/set")
        try:
            self.mqtt.publish_json(
                topic, {"state": "off", "request_id": request_id},
                qos=1, retain=False)
            return self.mqtt.wait_for_relay_result(request_id, timeout)
        except AgentStateError as error:
            raise BackendError(str(error)) from error

    def today_energy(self):
        try:
            return self.state.today_energy(self.config.edge_db_path)
        except AgentStateError as error:
            raise BackendError(str(error)) from error


def create_network_backend(config):
    from network.config import ConfigError, environment, load_config

    try:
        network_config = load_config(environment())
    except ConfigError as error:
        raise BackendError(str(error)) from error
    return NetworkBackend(config, network_config)
