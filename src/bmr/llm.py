"""The only place that runs `claude -p`. Adapted from AiJobRadar's scoring/claude_cli.py."""

import json
import math
import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

Runner = Callable[..., subprocess.CompletedProcess[str]]

# Variables `claude` has no use for. ANTHROPIC_API_KEY would also switch it to API billing.
ENV_DENYLIST = frozenset(
    {"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "GH_TOKEN", "GITHUB_TOKEN"}
)


@dataclass(frozen=True)
class LLMResult:
    data: BaseModel | None
    cost_usd: float
    error: str | None


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Pydantic schema with $refs inlined, every field required, no extra keys."""
    raw = model.model_json_schema()
    defs = raw.pop("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return walk(defs[node["$ref"].split("/")[-1]])
            out = {k: walk(v) for k, v in node.items() if k not in ("title", "default")}
            if out.get("type") == "object" and "properties" in out:
                out["required"] = list(out["properties"])
                out["additionalProperties"] = False
            return out
        if isinstance(node, list):
            return [walk(x) for x in node]
        return node

    return walk(raw)


def build_command(*, model: str, system_prompt: str, schema: dict[str, Any],
                  tools: list[str], budget_usd: float | None = None) -> list[str]:
    cmd = [
        "claude", "-p", "--output-format", "json", "--model", model,
        "--tools", ",".join(tools),
        "--system-prompt", system_prompt,
        "--json-schema", json.dumps(schema),
        "--no-session-persistence", "--strict-mcp-config",
        "--setting-sources", "", "--disable-slash-commands",
    ]
    if tools:
        cmd += ["--allowedTools", ",".join(tools)]
    if budget_usd:
        cmd += ["--max-budget-usd", f"{budget_usd:g}"]
    return cmd


def _cost(value: Any) -> float:
    try:
        number = float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) and number > 0 else 0.0


def _env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k not in ENV_DENYLIST}


def ask(*, system_prompt: str, user_message: str, answer: type[BaseModel], model: str,
        tools: list[str], timeout_s: float, budget_usd: float | None = None,
        runner: Runner = subprocess.run) -> LLMResult:
    cmd = build_command(model=model, system_prompt=system_prompt,
                        schema=strict_schema(answer), tools=tools, budget_usd=budget_usd)
    cost = 0.0
    last_error = "no attempt"
    for _ in range(2):  # one retry on a malformed answer
        try:
            done = runner(cmd, input=user_message, capture_output=True, text=True,
                          encoding="utf-8", timeout=timeout_s, env=_env(), check=False)
        except subprocess.TimeoutExpired:
            return LLMResult(None, cost, f"timeout after {timeout_s:g}s")
        except FileNotFoundError:
            return LLMResult(None, cost, "claude CLI not found")
        try:
            envelope = json.loads(done.stdout)
        except json.JSONDecodeError:
            last_error = f"exit {done.returncode}: output is not JSON"
            continue  # a garbled envelope is often a one-off
        if not isinstance(envelope, dict):
            last_error = "output is not a JSON object"
            continue
        cost += _cost(envelope.get("total_cost_usd"))
        if envelope.get("is_error"):
            reason = str(envelope.get("terminal_reason") or envelope.get("subtype") or "error")
            return LLMResult(None, cost, f"claude error: {reason}"[:200])
        try:
            return LLMResult(answer.model_validate(envelope.get("structured_output")), cost, None)
        except ValidationError as exc:
            last_error = "invalid output: " + "; ".join(
                f"{'.'.join(map(str, e['loc']))}: {e['type']}" for e in exc.errors()
            )[:300]
    return LLMResult(None, cost, last_error)
