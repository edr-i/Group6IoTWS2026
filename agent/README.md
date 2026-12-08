# Group 6 MCP server and agent

The agent reads Network and Edge data over MQTT through an MCP server. The
LangGraph host uses the MCP tool schemas and pauses for human approval before
calling `switch_off`. The MCP server is stdio-only; do not expose it on an
unauthenticated network.

## Install

From the repository root:

```bash
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# Linux / Raspberry Pi OS: source .venv/bin/activate
python -m pip install -r network/requirements.txt -r agent/requirements.txt
```

Copy `network/.env.example` to `network/.env` and set the real broker and node
configuration. Add or adjust:

```dotenv
AGENT_ALLOWED_OUTLETS=node_01,node_02,node_03
AGENT_STANDBY_MIN_W=0.2
AGENT_STANDBY_MAX_W=2.0
AGENT_MINIMUM_STANDBY_SECONDS=7200
AGENT_POWER_MAX_AGE_SECONDS=30
AGENT_PRESENCE_MAX_AGE_SECONDS=30
AGENT_RELAY_RESULT_TIMEOUT_SECONDS=10
AGENT_ELECTRICITY_PRICE_EUR_PER_KWH=0.24
EDGE_DB_PATH=edge.db
AGENT_MAX_STEPS=8
LLM_BASE_URL=http://127.0.0.1:8080/v1
LLM_MODEL=LFM2.5-1.2B-Instruct
LLM_API_KEY=none
```

`AGENT_ALLOWED_OUTLETS` must be explicit and, when `NODES` is configured, must
be a subset of it. Keep credentials out of Git and restrict permissions on
`network/.env`.

## Run

Start the Network bridge, Edge processor, and broker as described in their
READMEs. Start the agent host from the repository root:

```bash
python -m agent.cli "What can we switch off tonight?"
```

For an isolated manual test with no MQTT broker, Network, Edge, or hardware,
use the in-memory backend:

```bash
python -m agent.cli --fake-backend "Read power for node_01."
python -m agent.cli --fake-backend "Switch off node_01."
```

The fake backend supplies deterministic, eligible test data and records the
requested action only in memory. The second command should ask for approval;
rejecting it leaves the fake relay unchanged, while approving it changes only
the fake relay state. It cannot reach a real actuator.

Run the scripted service and graph tests with:

```bash
python -m unittest discover -s agent/tests -v
```

The default model endpoint is the local llama.cpp OpenAI-compatible API. A
different OpenAI-compatible endpoint can be configured through `LLM_BASE_URL`,
`LLM_MODEL`, and `LLM_API_KEY`. The host asks for approve/edit/reject before a
relay command; a rejected action is not sent to MQTT. `switch_off` also checks
the allow-list, current power freshness and standby band, the Edge waste flag,
the required two-hour standby duration, and a fresh `edge/presence` state that
confirms the room is empty. The Network bridge's `relay/result` must confirm the
command before the host reports success.

Scheduling is intentionally not exposed yet: the repository has no scheduler
or agreed `edge/schedule` payload/consumer. It can be added after the Agent,
Edge, and Network roles agree on execution ownership and message schema.

## MQTT and Edge interfaces

- Readings and relay commands use the Network contract:
  `{TOPIC_PREFIX}/<outlet>/power`, `.../relay/set`,
  `.../relay/state`, and `.../relay/result` (default prefix: `lab/bench`).
- The current Edge code publishes `edge/waste/<outlet>` and
  `edge/energy/<outlet>`.
- The Agent expects `edge/presence` as JSON
  `{"empty": true, "timestamp": 1796472000}`. Edge must refresh the timestamp
  regularly; absent, stale, or occupied state blocks relay commands.
- Today's energy resource reads `energy(node, start_hour, energy_wh)` from the
  Edge SQLite database. It reports its first recorded period and does not infer
  missing periods.

The Edge implementation currently has a TODO for publishing room presence.
Until that contract is implemented, `switch_off` fails closed.
