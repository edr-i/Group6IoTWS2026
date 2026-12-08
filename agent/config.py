"""Configuration for the Group 6 agent."""
import math
import os
from dataclasses import dataclass, field
from pathlib import Path


class AgentConfigError(ValueError):
    """Raised when the agent configuration is missing or invalid."""


@dataclass(frozen=True)
class AgentConfig:
    allowed_outlets: tuple[str, ...]
    standby_min_w: float = 0.2
    standby_max_w: float = 2.0
    minimum_standby_seconds: int = 7200
    max_power_w: float = 4000.0
    power_max_age_seconds: float = 30.0
    presence_max_age_seconds: float = 30.0
    relay_result_timeout_seconds: float = 10.0
    electricity_price_eur_per_kwh: float = 0.24
    edge_db_path: Path = Path("edge.db")
    max_agent_steps: int = 8
    llm_base_url: str = "http://127.0.0.1:8080/v1"
    llm_model: str = "LFM2.5-1.2B-Instruct"
    llm_api_key: str = field(default="none", repr=False)


def _positive_number(env, name, default, kind=float):
    text = env.get(name)
    if text is None or text == "":
        return default
    try:
        value = kind(text)
    except (TypeError, ValueError):
        raise AgentConfigError(f"{name} must be a number") from None
    if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
        raise AgentConfigError(f"{name} must be positive")
    return value


def _environment():
    """Read agent settings from network/.env and then the process environment."""
    env_file = Path(__file__).resolve().parent.parent / "network" / ".env"
    values = {}
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            name, value = line.split("=", 1)
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            values[name.strip()] = value
    return {**values, **os.environ}


def load_agent_config(env=None):
    """Load agent policy and model settings without importing Network or Edge."""
    env = _environment() if env is None else dict(env)

    raw_allowlist = env.get("AGENT_ALLOWED_OUTLETS", "")
    outlets = tuple(item.strip() for item in raw_allowlist.split(",")
                    if item.strip())
    if not outlets:
        raise AgentConfigError("AGENT_ALLOWED_OUTLETS must list at least one outlet")
    invalid = [outlet for outlet in outlets
               if not outlet or any(ch not in
                                    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
                                    for ch in outlet)
               or len(outlet) > 32]
    if invalid:
        raise AgentConfigError(f"invalid outlet id: {invalid[0]!r}")
    if len(set(outlets)) != len(outlets):
        raise AgentConfigError("AGENT_ALLOWED_OUTLETS contains duplicates")

    standby_min = _positive_number(env, "AGENT_STANDBY_MIN_W", 0.2)
    standby_max = _positive_number(env, "AGENT_STANDBY_MAX_W", 2.0)
    if standby_min >= standby_max:
        raise AgentConfigError("AGENT_STANDBY_MIN_W must be less than AGENT_STANDBY_MAX_W")

    return AgentConfig(
        allowed_outlets=outlets,
        standby_min_w=standby_min,
        standby_max_w=standby_max,
        minimum_standby_seconds=int(_positive_number(
            env, "AGENT_MINIMUM_STANDBY_SECONDS", 7200, int)),
        max_power_w=_positive_number(env, "MAX_POWER_W", 4000.0),
        power_max_age_seconds=_positive_number(
            env, "AGENT_POWER_MAX_AGE_SECONDS", 30.0),
        presence_max_age_seconds=_positive_number(
            env, "AGENT_PRESENCE_MAX_AGE_SECONDS", 30.0),
        relay_result_timeout_seconds=_positive_number(
            env, "AGENT_RELAY_RESULT_TIMEOUT_SECONDS", 10.0),
        electricity_price_eur_per_kwh=_positive_number(
            env, "AGENT_ELECTRICITY_PRICE_EUR_PER_KWH", 0.24),
        edge_db_path=Path(env.get("EDGE_DB_PATH", "edge.db")),
        max_agent_steps=int(_positive_number(env, "AGENT_MAX_STEPS", 8, int)),
        llm_base_url=env.get("LLM_BASE_URL", "http://127.0.0.1:8080/v1"),
        llm_model=env.get("LLM_MODEL", "LFM2.5-1.2B-Instruct"),
        llm_api_key=env.get("LLM_API_KEY", "none"),
    )
