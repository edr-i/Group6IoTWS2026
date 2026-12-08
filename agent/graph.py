"""LangGraph host for MCP tools with an interrupt before every relay action."""
import json
from typing import Annotated, TypedDict

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages


SYSTEM_PROMPT = """You are the Group 6 energy assistant for a low-voltage lab bench.
Use MCP tools for every measurement and calculate savings only with estimate_savings.
Do not invent readings or claim that a relay changed unless switch_off confirms it.
Never infer that the room is empty from a user's wording; use the available data.
Every switch_off request is paused for explicit human approval by the host.
Scheduling is currently unavailable. Give concise, evidence-based proposals."""

ACTUATOR_TOOLS = {"switch_off"}


class AgentState(TypedDict):
    messages: Annotated[list, add_messages]
    steps: int
    pending_action: dict | None
    approved_action: dict | None


def _mcp_result_text(result):
    if result.structured_content is not None:
        return json.dumps(result.structured_content, separators=(",", ":"))
    return "\n".join(
        item.text for item in result.content if getattr(item, "text", None))


async def build_graph(model, mcp_client, max_steps=8):
    """Build a bounded graph around a connected MCP client."""
    listed = await mcp_client.list_tools()
    tools = {tool.name: tool for tool in listed.tools}
    tool_specs = [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.input_schema,
            },
        }
        for tool in listed.tools
    ]
    bound_model = model.bind_tools(tool_specs, parallel_tool_calls=False)

    async def assistant_node(state):
        steps = state.get("steps", 0)
        if steps >= max_steps:
            return {
                "messages": [AIMessage(content=(
                    f"Stopped after the configured limit of {max_steps} model steps."
                ))],
                "steps": steps,
            }
        response = await bound_model.ainvoke(
            [{"role": "system", "content": SYSTEM_PROMPT}, *state["messages"]])
        return {"messages": [response], "steps": steps + 1}

    def route(state):
        message = state["messages"][-1]
        return "tools" if getattr(message, "tool_calls", None) else END

    def route_start(state):
        return "tools" if state.get("approved_action") else "assistant"

    async def tool_node(state):
        message = state["messages"][-1]
        calls = getattr(message, "tool_calls", [])
        if len(calls) != 1:
            return {
                "messages": [
                    ToolMessage(
                        content="For safety, request one tool call at a time.",
                        tool_call_id=call.get("id", "invalid"),
                        status="error",
                    )
                    for call in calls
                ]
            }

        call = calls[0]
        name = call["name"]
        arguments = call.get("args") or {}
        if not isinstance(arguments, dict):
            return {
                "messages": [
                    ToolMessage(
                        content="Tool arguments must be a JSON object.",
                        tool_call_id=call.get("id", "invalid"),
                        status="error",
                    )
                ]
            }
        if name not in tools:
            result_text = f"Unknown MCP tool: {name}"
            is_error = True
        else:
            if name in ACTUATOR_TOOLS:
                approval = state.get("approved_action")
                if (not approval or approval.get("tool_call_id") != call.get("id")
                        or approval.get("tool") != name):
                    return {
                        "pending_action": {
                            "action": "approval_required",
                            "tool": name,
                            "arguments": arguments,
                            "tool_call_id": call.get("id"),
                        }
                    }
                arguments = approval["arguments"]
                result_text = None
                is_error = False
            else:
                result_text = None
                is_error = False

            if result_text is None:
                result = await mcp_client.call_tool(name, arguments)
                result_text = _mcp_result_text(result)
                is_error = result.is_error

        return {
            "messages": [
                ToolMessage(
                    content=result_text,
                    tool_call_id=call.get("id", "missing-id"),
                    status="error" if is_error else "success",
                )
            ]
        }

    def route_after_tools(state):
        return END if state.get("pending_action") else "assistant"

    builder = StateGraph(AgentState)
    builder.add_node("assistant", assistant_node)
    builder.add_node("tools", tool_node)
    builder.add_conditional_edges(
        START, route_start, {"assistant": "assistant", "tools": "tools"})
    builder.add_conditional_edges("assistant", route, {"tools": "tools", END: END})
    builder.add_conditional_edges(
        "tools", route_after_tools, {"assistant": "assistant", END: END})
    return builder.compile()


async def ask(graph, question, *, approval_handler):
    """Run one user turn, pausing to ask before any state-changing tool."""
    state = {"messages": [HumanMessage(content=question)], "steps": 0}
    result = await graph.ainvoke(state)
    while result.get("pending_action"):
        request = result["pending_action"]
        decision = await approval_handler(request)
        messages = result["messages"]
        steps = result["steps"]
        if isinstance(decision, dict) and decision.get("decision") in ("approve", "edit"):
            arguments = (decision.get("arguments", request["arguments"])
                         if decision["decision"] == "edit"
                         else request["arguments"])
            if not isinstance(arguments, dict):
                decision = {"decision": "reject"}
        if isinstance(decision, dict) and decision.get("decision") in ("approve", "edit"):
            result = await graph.ainvoke({
                "messages": messages,
                "steps": steps,
                "approved_action": {
                    "tool": request["tool"],
                    "tool_call_id": request["tool_call_id"],
                    "arguments": arguments,
                },
            })
        else:
            messages = [
                *messages,
                ToolMessage(
                    content="The user rejected this action; nothing was changed.",
                    tool_call_id=request["tool_call_id"],
                    status="error",
                ),
            ]
            result = await graph.ainvoke({"messages": messages, "steps": steps})
    return result["messages"][-1]
