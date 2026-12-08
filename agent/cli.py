"""Interactive command-line host for the Group 6 LangGraph agent."""
import argparse
import asyncio
import json
import logging
import sys

from .config import load_agent_config
from .graph import ask, build_graph


async def approval_prompt(request):
    print("\nAction requires your approval:")
    print(f"  {request['tool']}({json.dumps(request['arguments'])})")
    choice = input("Approve, edit, or reject? [a/e/r]: ").strip().lower()
    if choice == "a":
        return {"decision": "approve"}
    if choice == "e":
        text = input("Enter replacement arguments as JSON: ").strip()
        try:
            arguments = json.loads(text)
        except json.JSONDecodeError:
            print("Invalid JSON; action rejected.")
            return {"decision": "reject"}
        if not isinstance(arguments, dict):
            print("Arguments must be a JSON object; action rejected.")
            return {"decision": "reject"}
        print(f"Edited action: {request['tool']}({json.dumps(arguments)})")
        confirm = input("Approve this edited action? [y/N]: ").strip().lower()
        return ({"decision": "edit", "arguments": arguments}
                if confirm == "y" else {"decision": "reject"})
    return {"decision": "reject"}


async def run(question, model_override=None, fake_backend=False):
    from mcp import Client, StdioServerParameters
    from mcp.client.stdio import stdio_client

    config = load_agent_config()
    if model_override is None:
        from langchain_openai import ChatOpenAI
        model = ChatOpenAI(
            base_url=config.llm_base_url,
            api_key=config.llm_api_key,
            model=config.llm_model,
            temperature=0,
        )
    else:
        model = model_override

    server_args = ["-m", "agent.mcp_server"]
    if fake_backend:
        server_args.append("--fake-backend")
    parameters = StdioServerParameters(command=sys.executable, args=server_args)
    async with Client(stdio_client(parameters)) as mcp_client:
        graph = await build_graph(model, mcp_client, config.max_agent_steps)
        response = await ask(
            graph,
            question,
            approval_handler=approval_prompt,
        )
        print(response.content)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Group 6 energy assistant")
    parser.add_argument(
        "--fake-backend",
        action="store_true",
        help="test the full agent flow without MQTT, Network, or Edge",
    )
    parser.add_argument("question", nargs="*", help="question for the agent")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, stream=sys.stderr)
    question = " ".join(args.question).strip()
    if not question:
        question = input("Ask the Group 6 energy assistant: ").strip()
    if not question:
        raise SystemExit("A question is required.")
    try:
        asyncio.run(run(question, fake_backend=args.fake_backend))
    except KeyboardInterrupt:
        pass
    except Exception as error:
        raise SystemExit(f"agent error: {error}") from error


if __name__ == "__main__":
    main()
