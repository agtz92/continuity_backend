"""Plan/capability policy for the MCP connector.

Single source of truth for what the **connector** exposes (`tools/list`) and
allows (`tools/call`), per plan. Deliberately independent from the in-app
assistant gating (`plan_required` + `tools.call()` in
`core/assistant/tools/__init__.py`) so the two channels can have different
policies without coupling.

Scope:

- ``free`` / ``basic`` / ``pro`` : read-only **+** adjust priority
  (`set_project_priority`).
- ``studio`` / ``admin`` : full create / modify / delete.

Credential scope narrows that further: personal ``read`` keys see only reads,
``write`` keys everything but deletes and kill/archive.

Pro reads but does not write here, matching its in-app assistant: its chat
is the deterministic read-only catalogue (`core/assistant/canned.py`).
Note Pro keeps `set_project_priority` even though it is a mutating tool —
free already has it, and a paid plan must never be able to do *less* than
a cheaper one.

Free keeps the connector even though it has no in-app assistant at all.
Not a contradiction: the connector spends the user's own Claude
subscription reading their own data, while the assistant spends ours.

Enforcement is server-side and never trusts the model:

- ``mcp_tools_for(plan)``  → filters what is advertised in ``tools/list``.
- ``mcp_call(plan, ...)``  → re-checks the policy before running the handler.
  This is the real guarantee: even a tool the model was never shown is
  rejected here. ``plan`` and ``user_id`` always come from the server (token
  + ``AccountProfile``), never from tool ``args``.
"""

from __future__ import annotations

import uuid
from typing import Any

from core.assistant.tools import Tool, all_tools, get_tool

# Per-plan capabilities EXPOSED BY THE CONNECTOR. `allow_extra` lists
# individual mutating tools allowed despite `writes=False` — this is how the
# basic/free tier gets the narrow priority tool without unlocking other writes.
MCP_TOOL_POLICY: dict[str, dict[str, Any]] = {
    "free":   {"reads": True, "writes": False, "allow_extra": {"set_project_priority"}},
    "basic":  {"reads": True, "writes": False, "allow_extra": {"set_project_priority"}},
    "pro":    {"reads": True, "writes": False, "allow_extra": {"set_project_priority"}},
    "studio": {"reads": True, "writes": True, "allow_extra": set()},
    "admin":  {"reads": True, "writes": True, "allow_extra": set()},
}

# Unknown / missing plans fall back to the most restrictive tier.
_DEFAULT_PLAN = "free"


def _policy_for(plan: str) -> dict[str, Any]:
    return MCP_TOOL_POLICY.get(plan, MCP_TOOL_POLICY[_DEFAULT_PLAN])


SCOPE_FULL = "full"
SCOPE_READ = "read"  # personal API keys (`cty_…`): reads only, whatever the plan
# Write personal keys (Studio/Admin): create and edit, never delete nor
# kill/archive a project — there is no trash to undo it yet. The plan policy
# still applies on top, so a downgraded user's write key acts like their plan.
SCOPE_WRITE = "write"
_WRITE_KEY_BLOCKED_STATUSES = frozenset({"killed", "archived"})
_WRITE_KEY_STATUS_TOOLS = frozenset({"create_project", "update_project"})


def _destructive(tool: Tool) -> bool:
    return tool.name.startswith("delete_")


def mcp_tool_allowed(plan: str, tool: Tool, scope: str = SCOPE_FULL) -> bool:
    """Whether `tool` is exposed to `plan` over the connector.

    ``scope`` narrows, never widens: a ``read`` credential gets only
    non-mutating tools (not even `set_project_priority`), and still only the
    reads its plan allows. Unknown scopes are treated as ``read``.
    """
    if scope == SCOPE_WRITE:
        if _destructive(tool):
            return False
    elif scope != SCOPE_FULL and tool.mutates:
        return False
    pol = _policy_for(plan)
    if tool.name in pol.get("allow_extra", set()):
        return True
    if tool.mutates:
        return bool(pol.get("writes"))
    return bool(pol.get("reads"))


def mcp_tools_for(plan: str, scope: str = SCOPE_FULL) -> list[Tool]:
    """Tools the connector advertises in ``tools/list`` for this plan."""
    return [t for t in all_tools() if mcp_tool_allowed(plan, t, scope)]


def mcp_allows(plan: str, name: str, scope: str = SCOPE_FULL) -> bool:
    """Whether a tool name may be invoked by `plan` over the connector."""
    t = get_tool(name)
    return t is not None and mcp_tool_allowed(plan, t, scope)


def mcp_call(
    plan: str,
    name: str,
    user_id: uuid.UUID,
    args: dict | None,
    scope: str = SCOPE_FULL,
) -> dict:
    """Connector dispatch: policy gate (per plan) then run the handler.

    The enforcement point for ``tools/call``. ``plan`` and ``user_id`` are
    server-supplied; anything in ``args`` (including a forged ``user_id``) is
    ignored for scoping — the handler always scopes by the ``user_id``
    argument, not by ``args``.
    """
    t = get_tool(name)
    if t is None:
        return {"error": f"Unknown tool: {name}"}
    if not mcp_tool_allowed(plan, t, scope):
        if scope == SCOPE_WRITE and _destructive(t):
            return {
                "error": (
                    f"Tool '{name}' deletes data, which API keys can't do. "
                    "Delete it in the Continuity app."
                )
            }
        if scope not in (SCOPE_FULL, SCOPE_WRITE) and t.mutates:
            return {
                "error": (
                    f"Tool '{name}' changes data; this API key is read-only. "
                    "Use the OAuth connection to make changes."
                )
            }
        return {
            "error": (
                f"Tool '{name}' is not available on the '{plan}' plan "
                f"via the connector."
            )
        }
    args = args or {}
    if (
        scope == SCOPE_WRITE
        and name in _WRITE_KEY_STATUS_TOOLS
        and args.get("status") in _WRITE_KEY_BLOCKED_STATUSES
    ):
        return {
            "error": (
                "API keys can't kill or archive a project. Do it in the "
                "Continuity app; pausing works here."
            )
        }
    return t.handler(user_id, args)
