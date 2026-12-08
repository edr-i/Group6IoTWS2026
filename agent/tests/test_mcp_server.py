import json
import os
import sys
import unittest
from pathlib import Path

from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client


ROOT = Path(__file__).resolve().parents[2]


class FakeBackendMcpTests(unittest.IsolatedAsyncioTestCase):
    async def test_stdio_server_serves_tools_without_network_or_edge(self):
        env = os.environ.copy()
        env["AGENT_ALLOWED_OUTLETS"] = "node_01"
        parameters = StdioServerParameters(
            command=sys.executable,
            args=["-m", "agent.mcp_server", "--fake-backend"],
            env=env,
            cwd=str(ROOT),
        )

        async with Client(stdio_client(parameters)) as client:
            listed = await client.list_tools()
            names = {tool.name for tool in listed.tools}
            self.assertIn("read_power", names)
            self.assertIn("switch_off", names)

            result = await client.call_tool(
                "read_power", {"outlet": "node_01"})
            self.assertFalse(result.is_error)
            self.assertEqual(json.loads(result.content[0].text)["power_w"], 1.2)


if __name__ == "__main__":
    unittest.main()
