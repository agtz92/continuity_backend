"""Personal read-only API keys (`cty_…`) for the MCP connector.

For clients that only take a static Bearer key (Meta Muse custom connectors,
scripts). Covers: creation/listing/revocation, auth on `/mcp/`, and that the
key is read-only whatever the plan (studio included).
"""

from __future__ import annotations

import json
from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.test import Client
from django.utils import timezone

from core.models import McpPersonalToken, OAuthConnectionEvent
from core.schema import schema
from core.services import mcp_tokens as svc


@pytest.fixture
def http():
    return Client()


def _rpc(http, token, method, params=None):
    body = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        body["params"] = params
    return http.post(
        "/mcp/",
        data=json.dumps(body),
        content_type="application/json",
        HTTP_AUTHORIZATION=f"Bearer {token}",
    )


def _tool_names(resp) -> set[str]:
    return {t["name"] for t in resp.json()["result"]["tools"]}


def _call(http, token, name, args=None):
    resp = _rpc(http, token, "tools/call", {"name": name, "arguments": args or {}})
    result = resp.json()["result"]
    return json.loads(result["content"][0]["text"]), result["isError"]


# ---- service ----


@pytest.mark.django_db
def test_create_stores_only_hash(user_a):
    raw, row = svc.create_token(user_a, "Muse", 90)
    assert raw.startswith("cty_")
    assert row.prefix == raw[:10]
    assert raw not in row.token_hash
    assert row.scope == "read"
    assert row.expires_at > timezone.now() + timedelta(days=89)
    assert OAuthConnectionEvent.objects.filter(
        user_id=user_a, event="authorized", client_id=f"pat:{row.pk}"
    ).exists()


@pytest.mark.django_db
def test_create_validates(user_a):
    with pytest.raises(svc.TokenError):
        svc.create_token(user_a, "   ", 90)
    with pytest.raises(svc.TokenError):
        svc.create_token(user_a, "x" * 81, 90)
    with pytest.raises(svc.TokenError):
        svc.create_token(user_a, "Muse", 7)


@pytest.mark.django_db
def test_active_token_cap(user_a):
    for i in range(svc.MAX_ACTIVE_TOKENS):
        svc.create_token(user_a, f"k{i}", 30)
    with pytest.raises(svc.TokenError):
        svc.create_token(user_a, "one too many", 30)


@pytest.mark.django_db
def test_list_excludes_revoked_and_expired(user_a, user_b):
    _, live = svc.create_token(user_a, "live", 30)
    _, gone = svc.create_token(user_a, "gone", 30)
    svc.revoke_token(user_a, gone.pk)
    _, old = svc.create_token(user_a, "old", 30)
    McpPersonalToken.objects.filter(pk=old.pk).update(
        expires_at=timezone.now() - timedelta(seconds=1)
    )
    svc.create_token(user_b, "other user", 30)
    assert [t.pk for t in svc.list_tokens(user_a)] == [live.pk]


@pytest.mark.django_db
def test_revoke_is_user_scoped(user_a, user_b):
    _, row = svc.create_token(user_b, "b", 30)
    assert svc.revoke_token(user_a, row.pk) is False
    assert svc.revoke_token(user_b, row.pk) is True
    assert svc.revoke_token(user_b, row.pk) is False  # already revoked


@pytest.mark.django_db
def test_resolve_updates_last_used(user_a):
    raw, row = svc.create_token(user_a, "Muse", None)
    assert row.expires_at is None
    assert svc.resolve(raw) == (user_a, "read")
    row.refresh_from_db()
    assert row.last_used_at is not None
    assert svc.resolve("cty_not-a-real-token") is None
    assert svc.resolve("not-even-prefixed") is None


# ---- /mcp/ transport ----


@pytest.mark.django_db
def test_key_authenticates_mcp(http, user_a, make_profile):
    make_profile(user_a, plan="free")
    raw, _ = svc.create_token(user_a, "Muse", 30)
    resp = _rpc(http, raw, "initialize", {"protocolVersion": "2025-06-18"})
    assert resp.status_code == 200
    assert resp.json()["result"]["serverInfo"]["name"] == "Continuity"


@pytest.mark.django_db
def test_studio_key_lists_only_reads(http, user_a, make_profile):
    make_profile(user_a, plan="studio")
    raw, _ = svc.create_token(user_a, "Muse", 30)
    names = _tool_names(_rpc(http, raw, "tools/list"))
    assert "list_projects" in names
    assert "get_dashboard_summary" in names
    assert "create_project" not in names
    assert "delete_project" not in names
    assert "set_project_priority" not in names  # narrow write, still a write


@pytest.mark.django_db
def test_key_cannot_call_writes_even_on_studio(http, user_a, make_profile, make_project):
    make_profile(user_a, plan="studio")
    p = make_project(user_a, name="Alpha")
    raw, _ = svc.create_token(user_a, "Muse", 30)

    result, is_error = _call(http, raw, "delete_project", {"id": str(p.id)})
    assert is_error is True
    assert "read-only" in result["error"]

    result, is_error = _call(http, raw, "set_project_priority", {"id": str(p.id), "priority": "HIGH"})
    assert is_error is True

    result, is_error = _call(http, raw, "list_projects")
    assert is_error is False
    assert "Alpha" in json.dumps(result)


@pytest.mark.django_db
def test_key_only_sees_own_data(http, user_a, user_b, make_profile, make_project):
    make_profile(user_a, plan="free")
    make_profile(user_b, plan="free")
    make_project(user_b, name="Secret of B")
    raw, _ = svc.create_token(user_a, "Muse", 30)
    result, is_error = _call(http, raw, "list_projects")
    assert is_error is False
    assert "Secret of B" not in json.dumps(result)


@pytest.mark.django_db
def test_revoked_or_expired_key_is_401(http, user_a, make_profile):
    make_profile(user_a, plan="free")
    raw, row = svc.create_token(user_a, "Muse", 30)
    svc.revoke_token(user_a, row.pk)
    assert _rpc(http, raw, "tools/list").status_code == 401

    raw2, row2 = svc.create_token(user_a, "Muse 2", 30)
    McpPersonalToken.objects.filter(pk=row2.pk).update(
        expires_at=timezone.now() - timedelta(seconds=1)
    )
    assert _rpc(http, raw2, "tools/list").status_code == 401


@pytest.mark.django_db
def test_unknown_key_is_401(http):
    resp = _rpc(http, "cty_definitely-not-valid", "tools/list")
    assert resp.status_code == 401
    assert "resource_metadata" in resp["WWW-Authenticate"]


# ---- GraphQL ----


CREATE_M = """mutation($n: String!, $d: Int){
  createMcpToken(name: $n, expiresInDays: $d) { token key { id name prefix scope expiresAt } }
}"""
LIST_Q = "query { mcpTokens { id name prefix scope lastUsedAt } }"
REVOKE_M = "mutation($id: ID!){ revokeMcpToken(id: $id) }"


@pytest.mark.django_db
def test_graphql_create_list_revoke(user_a):
    ctx = SimpleNamespace(user_id=user_a)

    res = schema.execute_sync(CREATE_M, variable_values={"n": "Muse", "d": 90}, context_value=ctx)
    assert res.errors is None, res.errors
    created = res.data["createMcpToken"]
    assert created["token"].startswith("cty_")
    assert created["key"]["scope"] == "read"

    res = schema.execute_sync(LIST_Q, context_value=ctx)
    assert res.errors is None, res.errors
    keys = res.data["mcpTokens"]
    assert len(keys) == 1
    assert "token" not in keys[0]  # never re-exposed
    assert keys[0]["prefix"] == created["token"][:10]

    res = schema.execute_sync(REVOKE_M, variable_values={"id": keys[0]["id"]}, context_value=ctx)
    assert res.data["revokeMcpToken"] is True
    res = schema.execute_sync(LIST_Q, context_value=ctx)
    assert res.data["mcpTokens"] == []


@pytest.mark.django_db
def test_graphql_bad_expiry_is_user_error(user_a):
    ctx = SimpleNamespace(user_id=user_a)
    res = schema.execute_sync(CREATE_M, variable_values={"n": "Muse", "d": 5}, context_value=ctx)
    assert res.errors
    assert res.errors[0].extensions["code"] == "BAD_USER_INPUT"
