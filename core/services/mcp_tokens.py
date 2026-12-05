"""Personal API keys for the MCP connector (``cty_…``).

For MCP clients that only accept a static Bearer key (Meta Muse custom
connectors, Muse Code, scripts) instead of the OAuth flow Claude uses. The raw
token is returned once by ``create_token``; only its sha256 is stored.

Two scopes:

- ``read`` (default): ``core.mcp.policy`` exposes only non-mutating tools,
  whatever the plan.
- ``write``: Studio/Admin only, 30/90/365 days (never "no expiry"). Creates and edits
  but never deletes nor kills/archives a project (there is no trash yet). The
  plan is re-checked on every request by the policy layer, so a downgrade
  turns a write key into a read-and-priority key without touching the row.
"""

from __future__ import annotations

import datetime as dt
import secrets
import uuid

from django.utils import timezone

from core.mcp.oauth.tokens import hash_token
from core.models import McpPersonalToken, OAuthConnectionEvent

TOKEN_PREFIX = "cty_"
SCOPE_READ = "read"
SCOPE_WRITE = "write"
SCOPES = (SCOPE_READ, SCOPE_WRITE)
WRITE_PLANS = frozenset({"studio", "admin"})
ALLOWED_WRITE_EXPIRY_DAYS = (30, 90, 365)  # same as read; never "no expiry"
MAX_ACTIVE_TOKENS = 10
ALLOWED_EXPIRY_DAYS = (30, 90, 365)
NAME_MAX = 80
# Write `last_used_at` at most this often: a Muse turn fires many calls.
_LAST_USED_RESOLUTION = dt.timedelta(minutes=5)


class TokenError(ValueError):
    """Invalid request to create a token (bad name/expiry, too many tokens)."""


def is_personal_token(raw: str) -> bool:
    return raw.startswith(TOKEN_PREFIX)


def _audit(user_id: uuid.UUID, row: McpPersonalToken, event: str) -> None:
    try:
        OAuthConnectionEvent.objects.create(
            user_id=user_id,
            client_id=f"pat:{row.pk}",
            client_name=f"API key · {row.name}"[:255],
            event=event,
        )
    except Exception:  # noqa: BLE001 — audit must never break the flow
        pass


def _active_qs(user_id: uuid.UUID):
    now = timezone.now()
    return McpPersonalToken.objects.filter(
        user_id=user_id, revoked_at__isnull=True
    ).exclude(expires_at__lte=now)


def create_token(
    user_id: uuid.UUID,
    name: str,
    expires_in_days: int | None = 90,
    *,
    scope: str = SCOPE_READ,
    plan: str | None = None,
) -> tuple[str, McpPersonalToken]:
    """Create a token. Returns ``(raw_token, row)``; show raw once.

    ``plan`` is the caller's current plan (server-resolved); it is required
    to mint a ``write`` key.
    """
    name = (name or "").strip()
    if not name:
        raise TokenError("Name is required")
    if len(name) > NAME_MAX:
        raise TokenError(f"Name must be at most {NAME_MAX} characters")
    if scope not in SCOPES:
        raise TokenError("Invalid scope")
    if scope == SCOPE_WRITE:
        if plan not in WRITE_PLANS:
            raise TokenError("Keys that can make changes require the Studio plan")
        if expires_in_days not in ALLOWED_WRITE_EXPIRY_DAYS:
            raise TokenError("Invalid expiry")
    elif expires_in_days is not None and expires_in_days not in ALLOWED_EXPIRY_DAYS:
        raise TokenError("Invalid expiry")
    if _active_qs(user_id).count() >= MAX_ACTIVE_TOKENS:
        raise TokenError(f"You can have at most {MAX_ACTIVE_TOKENS} active keys")

    raw = TOKEN_PREFIX + secrets.token_urlsafe(32)
    expires_at = (
        timezone.now() + dt.timedelta(days=expires_in_days)
        if expires_in_days is not None
        else None
    )
    row = McpPersonalToken.objects.create(
        user_id=user_id,
        name=name,
        prefix=raw[:10],
        token_hash=hash_token(raw),
        scope=scope,
        expires_at=expires_at,
    )
    _audit(user_id, row, OAuthConnectionEvent.Event.AUTHORIZED)
    return raw, row


def list_tokens(user_id: uuid.UUID) -> list[McpPersonalToken]:
    """Active (not revoked, not expired) tokens, newest first."""
    return list(_active_qs(user_id))


def revoke_token(user_id: uuid.UUID, token_id: int) -> bool:
    """Revoke one of the user's tokens. Takes effect on the next request."""
    row = McpPersonalToken.objects.filter(
        pk=token_id, user_id=user_id, revoked_at__isnull=True
    ).first()
    if row is None:
        return False
    row.revoked_at = timezone.now()
    row.save(update_fields=["revoked_at"])
    _audit(user_id, row, OAuthConnectionEvent.Event.REVOKED)
    return True


def resolve(raw: str) -> tuple[uuid.UUID, str] | None:
    """Map a raw ``cty_`` token to ``(user_id, scope)``, or None if invalid."""
    row = resolve_row(raw)
    return (row.user_id, row.scope) if row is not None else None


def resolve_row(raw: str) -> McpPersonalToken | None:
    """The live token row for a raw ``cty_`` token, or None if invalid."""
    if not is_personal_token(raw):
        return None
    row = McpPersonalToken.objects.filter(
        token_hash=hash_token(raw), revoked_at__isnull=True
    ).first()
    if row is None:
        return None
    now = timezone.now()
    if row.expires_at is not None and row.expires_at <= now:
        return None
    if row.last_used_at is None or now - row.last_used_at > _LAST_USED_RESOLUTION:
        McpPersonalToken.objects.filter(pk=row.pk).update(last_used_at=now)
    return row
