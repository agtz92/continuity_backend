"""Write-scope personal API keys (`cty_…`, Studio/Admin).

They create and edit through `/mcp/` but never delete nor kill/archive a
project (no trash yet). The plan is re-checked on each request, so a
downgrade narrows the key without touching it.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from django.core.cache import cache
from django.test import Client, override_settings

from core.models import Project
from core.schema import schema
from core.services import mcp_tokens as svc

from .test_personal_tokens import _call, _rpc, _tool_names


@pytest.fixture
def http():
    return Client()


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()
    yield
    cache.clear()


def _write_key(user, plan="studio", days=30):
    return svc.create_token(user, "Muse", days, scope="write", plan=plan)


# ---- service ----


@pytest.mark.django_db
def test_write_key_needs_studio(user_a):
    with pytest.raises(svc.TokenError):
        _write_key(user_a, plan="pro")
    with pytest.raises(svc.TokenError):
        _write_key(user_a, plan=None)
    raw, row = _write_key(user_a, plan="admin")
    assert row.scope == "write"


@pytest.mark.django_db
def test_write_key_is_short_lived(user_a):
    for days in (90, 365, None):
        with pytest.raises(svc.TokenError):
            _write_key(user_a, days=days)
    _write_key(user_a, days=7)
    _write_key(user_a, days=30)


@pytest.mark.django_db
def test_unknown_scope_rejected(user_a):
    with pytest.raises(svc.TokenError):
        svc.create_token(user_a, "Muse", 30, scope="full", plan="studio")


# ---- transport ----


@pytest.mark.django_db
def test_write_key_lists_writes_but_no_deletes(http, user_a, make_profile):
    make_profile(user_a, plan="studio")
    raw, _ = _write_key(user_a)
    names = _tool_names(_rpc(http, raw, "tools/list"))
    assert {"list_projects", "create_project", "update_task", "create_task"} <= names
    assert not {n for n in names if n.startswith("delete_")}


@pytest.mark.django_db
def test_write_key_creates_and_edits(http, user_a, make_profile):
    make_profile(user_a, plan="studio")
    raw, _ = _write_key(user_a)
    result, is_error = _call(http, raw, "create_project", {"name": "From Muse"})
    assert is_error is False, result
    pid = result["id"]
    result, is_error = _call(http, raw, "create_task", {"project_id": pid, "title": "First"})
    assert is_error is False, result
    result, is_error = _call(http, raw, "update_project", {"id": pid, "status": "paused", "paused_context": "Waiting on DRR", "paused_next_action": "Call DRR"})
    assert is_error is False, result
    assert Project.objects.get(pk=pid).status == "paused"


@pytest.mark.django_db
def test_write_key_cannot_delete_or_kill(http, user_a, make_profile, make_project):
    make_profile(user_a, plan="studio")
    p = make_project(user_a, name="Alpha")
    raw, _ = _write_key(user_a)

    result, is_error = _call(http, raw, "delete_project", {"id": str(p.id)})
    assert is_error is True
    assert "delete" in result["error"].lower()

    for status in ("killed", "archived"):
        result, is_error = _call(http, raw, "update_project", {"id": str(p.id), "status": status})
        assert is_error is True
        assert "kill or archive" in result["error"]
    result, is_error = _call(http, raw, "create_project", {"name": "Dead", "status": "killed"})
    assert is_error is True
    assert Project.objects.filter(user_id=user_a, name="Dead").count() == 0
    assert Project.objects.get(pk=p.pk).status != "killed"


@pytest.mark.django_db
def test_downgraded_write_key_follows_plan(http, user_a, make_profile, make_project):
    make_profile(user_a, plan="pro")  # was studio when the key was minted
    p = make_project(user_a, name="Alpha")
    raw, _ = _write_key(user_a)
    names = _tool_names(_rpc(http, raw, "tools/list"))
    assert "create_project" not in names
    assert "set_project_priority" in names  # what pro gets over the connector
    result, is_error = _call(http, raw, "create_project", {"name": "Nope"})
    assert is_error is True
    _, is_error = _call(http, raw, "list_projects")
    assert is_error is False
    assert p.pk


@pytest.mark.django_db
@override_settings(MCP_KEY_WRITE_RATE="2/h")
def test_write_key_rate_limited(http, user_a, make_profile):
    make_profile(user_a, plan="studio")
    raw, _ = _write_key(user_a)
    for i in range(2):
        _, is_error = _call(http, raw, "create_idea", {"title": f"i{i}"})
        assert is_error is False
    result, is_error = _call(http, raw, "create_idea", {"title": "too many"})
    assert is_error is True
    assert "Too many changes" in result["error"]
    # Reads are not throttled by the write limit.
    _, is_error = _call(http, raw, "list_projects")
    assert is_error is False


# ---- GraphQL ----

CREATE_W = """mutation($n: String!, $d: Int, $s: String){
  createMcpToken(name: $n, expiresInDays: $d, scope: $s) { token key { scope expiresAt } }
}"""


@pytest.mark.django_db
def test_graphql_write_key_on_studio(user_a, make_profile):
    make_profile(user_a, plan="studio")
    ctx = SimpleNamespace(user_id=user_a)
    res = schema.execute_sync(
        CREATE_W, variable_values={"n": "Muse", "d": 30, "s": "write"}, context_value=ctx
    )
    assert res.errors is None, res.errors
    assert res.data["createMcpToken"]["key"]["scope"] == "write"


@pytest.mark.django_db
def test_graphql_write_key_refused_on_pro(user_a, make_profile):
    make_profile(user_a, plan="pro")
    ctx = SimpleNamespace(user_id=user_a)
    res = schema.execute_sync(
        CREATE_W, variable_values={"n": "Muse", "d": 30, "s": "write"}, context_value=ctx
    )
    assert res.errors
    assert res.errors[0].extensions["code"] == "BAD_USER_INPUT"
    assert json.dumps(res.errors[0].message)
