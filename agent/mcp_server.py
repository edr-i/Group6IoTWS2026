"""MCP stdio server exposing Group 6 energy data and approved actions."""
import argparse
import logging
import sys

from .config import load_agent_config
from .service import AgentError, AgentService


def create_server(service):
    """Create the MCP server; MCP is imported lazily for offline unit tests."""
    from mcp.server import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError

    server = MCPServer(
        "group6-energy-agent",
        version="0.1.0",
        instructions=(
            "Group 6 energy monitoring. Read current measurements before "
            "recommending an action. switch_off is restricted by outlet "
            "allow-list, fresh power, standby duration, room presence, and "
            "the network's relay confirmation. The agent host must ask the "
            "user before every switch_off. Scheduling is not enabled yet."
        ),
    )

    def run_tool(function, *args, **kwargs):
        try:
            return function(*args, **kwargs)
        except AgentError as error:
            raise ToolError(str(error)) from error

    @server.tool()
    def list_outlets() -> list[str]:
        """List the configured outlets the agent is permitted to inspect."""
        return service.list_outlets()

    @server.tool()
    def read_power(outlet: str) -> dict:
        """Read a fresh power measurement in watts for one allow-listed outlet."""
        return run_tool(service.read_power, outlet)

    @server.tool()
    def read_waste(outlet: str) -> dict:
        """Read Edge's standby-waste flag for one allow-listed outlet."""
        return run_tool(service.read_waste, outlet)

    @server.tool()
    def estimate_savings(outlet: str, duration_hours: float = 14.0) -> dict:
        """Estimate energy and euro savings from the latest measured power."""
        return run_tool(service.estimate_savings, outlet, duration_hours)

    @server.tool()
    def switch_off(outlet: str) -> dict:
        """Switch off an eligible outlet after the host obtains human approval."""
        return run_tool(service.switch_off, outlet)

    @server.resource(
        "group6://outlets",
        mime_type="application/json",
        description="The configured Group 6 outlet allow-list.",
    )
    def outlets_resource() -> str:
        return service.outlets_resource()

    @server.resource(
        "group6://energy/today",
        mime_type="application/json",
        description="Recorded energy totals for today from Edge's SQLite database.",
    )
    def today_energy_resource() -> str:
        return run_tool(service.today_energy_resource)

    return server


def main(argv=None):
    parser = argparse.ArgumentParser(description="Group 6 energy MCP server")
    parser.add_argument(
        "--fake-backend",
        action="store_true",
        help="use deterministic in-memory data instead of Network and Edge",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stderr,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    config = load_agent_config()
    if args.fake_backend:
        from .fake_backend import FakeBackend

        backend = FakeBackend(config)
    else:
        from .network_backend import create_network_backend

        backend = create_network_backend(config)
    service = AgentService(config, backend)
    service.start()
    try:
        create_server(service).run(transport="stdio")
    finally:
        service.stop()


if __name__ == "__main__":
    main()
