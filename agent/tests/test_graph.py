import unittest
from types import SimpleNamespace

from langchain_core.messages import AIMessage

from agent.config import AgentConfig
from agent.fake_backend import FakeBackend
from agent.graph import ask, build_graph
from agent.service import AgentService


class ScriptedModel:
    def __init__(self, responses):
        self.responses = list(responses)

    def bind_tools(self, tools, **kwargs):
        self.tools = tools
        self.bind_options = kwargs
        return self

    async def ainvoke(self, messages):
        if not self.responses:
            raise AssertionError("scripted model has no remaining response")
        return self.responses.pop(0)


class FakeMcpClient:
    def __init__(self, service):
        self.service = service
        self.calls = []
        self.tools = [
            SimpleNamespace(
                name="read_power",
                description="Read outlet power.",
                input_schema={"type": "object", "properties": {
                    "outlet": {"type": "string"}}},
            ),
            SimpleNamespace(
                name="switch_off",
                description="Switch an eligible outlet off.",
                input_schema={"type": "object", "properties": {
                    "outlet": {"type": "string"}}},
            ),
        ]

    async def list_tools(self):
        return SimpleNamespace(tools=self.tools)

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        try:
            result = getattr(self.service, name)(**arguments)
            return SimpleNamespace(
                structured_content=result, content=[], is_error=False)
        except Exception as error:
            return SimpleNamespace(
                structured_content=None,
                content=[SimpleNamespace(text=str(error))],
                is_error=True,
            )


def tool_call(name, arguments, call_id="call-1"):
    return AIMessage(
        content="",
        tool_calls=[{"name": name, "args": arguments, "id": call_id}],
    )


class AgentFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = 1_796_472_000.0
        self.config = AgentConfig(allowed_outlets=("node_01", "node_02"))
        self.backend = FakeBackend(self.config, clock=lambda: self.now)
        self.service = AgentService(
            self.config, self.backend, clock=lambda: self.now)

    async def test_read_tool_round_trip(self):
        client = FakeMcpClient(self.service)
        model = ScriptedModel([
            tool_call("read_power", {"outlet": "node_01"}),
            AIMessage(content="Power is 1.2 watts."),
        ])
        graph = await build_graph(model, client)
        answer = await ask(
            graph, "Read power.", approval_handler=self.fail_if_approval)
        self.assertEqual(answer.content, "Power is 1.2 watts.")
        self.assertEqual(client.calls, [
            ("read_power", {"outlet": "node_01"})])

    async def test_actuator_waits_for_approval_then_reaches_fake_backend(self):
        client = FakeMcpClient(self.service)
        model = ScriptedModel([
            tool_call("switch_off", {"outlet": "node_01"}),
            AIMessage(content="The fake relay is confirmed off."),
        ])
        graph = await build_graph(model, client)
        approvals = []

        async def approve(request):
            approvals.append(request)
            self.assertEqual(client.calls, [])
            return {"decision": "approve"}

        answer = await ask(
            graph, "Switch off node_01.", approval_handler=approve)
        self.assertIn("confirmed off", answer.content)
        self.assertEqual(len(approvals), 1)
        self.assertEqual(len(self.backend.commands), 1)
        self.assertEqual(client.calls[0][0], "switch_off")

    async def test_rejection_never_calls_mcp_tool_or_backend(self):
        client = FakeMcpClient(self.service)
        model = ScriptedModel([
            tool_call("switch_off", {"outlet": "node_01"}),
            AIMessage(content="No action was taken."),
        ])
        graph = await build_graph(model, client)

        async def reject(_request):
            return {"decision": "reject"}

        answer = await ask(
            graph, "Switch it off.", approval_handler=reject)
        self.assertEqual(answer.content, "No action was taken.")
        self.assertEqual(client.calls, [])
        self.assertEqual(self.backend.commands, [])

    async def test_edited_approval_uses_edited_outlet(self):
        client = FakeMcpClient(self.service)
        model = ScriptedModel([
            tool_call("switch_off", {"outlet": "node_01"}),
            AIMessage(content="The edited fake relay is off."),
        ])
        graph = await build_graph(model, client)

        async def edit(_request):
            return {"decision": "edit", "arguments": {"outlet": "node_02"}}

        await ask(graph, "Switch it off.", approval_handler=edit)
        self.assertEqual(
            client.calls, [("switch_off", {"outlet": "node_02"})])
        self.assertEqual(self.backend.commands[0]["outlet"], "node_02")

    async def test_parallel_tool_calls_are_rejected(self):
        client = FakeMcpClient(self.service)
        model = ScriptedModel([
            AIMessage(content="", tool_calls=[
                {"name": "read_power", "args": {"outlet": "node_01"},
                 "id": "call-1"},
                {"name": "read_power", "args": {"outlet": "node_02"},
                 "id": "call-2"},
            ]),
            AIMessage(content="I will request one tool at a time."),
        ])
        graph = await build_graph(model, client)
        answer = await ask(
            graph, "Read both.", approval_handler=self.fail_if_approval)
        self.assertEqual(answer.content, "I will request one tool at a time.")
        self.assertEqual(client.calls, [])

    async def test_invalid_tool_arguments_are_not_dispatched(self):
        client = FakeMcpClient(self.service)
        model = ScriptedModel([
            tool_call("read_power", ["node_01"]),
            AIMessage(content="The tool arguments were invalid."),
        ])
        graph = await build_graph(model, client)
        await ask(graph, "Read power.", approval_handler=self.fail_if_approval)
        self.assertEqual(client.calls, [])

    async def fail_if_approval(self, request):
        self.fail(f"unexpected approval prompt: {request}")


if __name__ == "__main__":
    unittest.main()
