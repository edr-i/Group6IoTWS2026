import json
import unittest

from agent.config import AgentConfig, AgentConfigError, load_agent_config
from agent.fake_backend import FakeBackend
from agent.service import AgentError, AgentService


class AgentServiceTests(unittest.TestCase):
    def setUp(self):
        self.now = 1_796_472_000.0
        self.config = AgentConfig(allowed_outlets=("node_01", "node_02"))
        self.backend = FakeBackend(self.config, clock=lambda: self.now)
        self.service = AgentService(
            self.config, self.backend, clock=lambda: self.now)

    def test_agent_config_loads_without_network_or_edge_settings(self):
        config = load_agent_config({"AGENT_ALLOWED_OUTLETS": "node_01"})
        self.assertEqual(config.allowed_outlets, ("node_01",))

    def test_agent_config_requires_and_validates_allowlist(self):
        with self.assertRaises(AgentConfigError):
            load_agent_config({})
        with self.assertRaises(AgentConfigError):
            load_agent_config({"AGENT_ALLOWED_OUTLETS": "node_01,node_01"})

    def test_read_power_and_estimate_use_fake_measurement(self):
        reading = self.service.read_power("node_01")
        self.assertEqual(reading["power_w"], 1.2)
        result = self.service.estimate_savings("node_01", 4)
        self.assertEqual(result["estimated_energy_kwh"], 0.0048)
        self.assertAlmostEqual(result["estimated_savings_eur"], 0.0012)

    def test_read_power_rejects_stale_measurement(self):
        self.backend.power["node_01"]["timestamp"] = self.now - 31
        with self.assertRaisesRegex(AgentError, "stale"):
            self.service.read_power("node_01")

    def test_switch_off_fails_closed_for_outlet_not_allowed(self):
        with self.assertRaisesRegex(AgentError, "not allow-listed"):
            self.service.switch_off("node_03")
        self.assertEqual(self.backend.commands, [])

    def test_switch_off_rejects_missing_waste_flag(self):
        self.backend.waste["node_01"]["waste"] = False
        with self.assertRaisesRegex(AgentError, "not flagged"):
            self.service.switch_off("node_01")
        self.assertEqual(self.backend.commands, [])

    def test_switch_off_rejects_short_standby(self):
        self.backend.waste["node_01"]["since"] = self.now - 10
        with self.assertRaisesRegex(AgentError, "required duration"):
            self.service.switch_off("node_01")
        self.assertEqual(self.backend.commands, [])

    def test_switch_off_rejects_occupied_or_stale_presence(self):
        self.backend.presence = {"empty": False, "timestamp": self.now}
        with self.assertRaisesRegex(AgentError, "not confirmed empty"):
            self.service.switch_off("node_01")
        self.backend.presence = {"empty": True, "timestamp": self.now - 31}
        with self.assertRaisesRegex(AgentError, "presence.*stale"):
            self.service.switch_off("node_01")
        self.assertEqual(self.backend.commands, [])

    def test_switch_off_records_confirmed_fake_action(self):
        result = self.service.switch_off("node_01")
        self.assertTrue(result["confirmed"])
        self.assertEqual(self.backend.relays["node_01"], "off")
        self.assertEqual(len(self.backend.commands), 1)

    def test_energy_resource_marks_data_as_fake(self):
        result = json.loads(self.service.today_energy_resource())
        self.assertIn("Fake test data", result["coverage_note"])


if __name__ == "__main__":
    unittest.main()
