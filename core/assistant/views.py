"""HTTP entrypoints for the assistant.

Routes (mounted under `/api/assistant/`):

- POST `/chat/`           — JSON in, Server-Sent-Events out. `llm` tier only.
- GET  `/actions/`        — the deterministic catalogue. `canned` tier only.
- POST `/actions/<id>/`   — run one catalogue action. `canned` tier only.
- POST `/parse-capture/`  — una línea de ⌘K → borrador estructurado (no escribe).
- POST `/cancel/`         — set a cache flag the streaming view checks.
- GET  `/conversations/`  — list the user's conversations.
- GET  `/conversations/<id>/messages/` — full history for one conversation.
- GET  `/usage/`          — usage snapshot **plus `assistant_mode`**, which is
  what web and mobile read to decide which of the three assistants to paint.

Which plan gets which assistant lives in `tiers.py`, never inline here.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from typing import Any, Iterable

from django.conf import settings
from django.core.cache import cache
from django.http import HttpRequest, JsonResponse, StreamingHttpResponse
from django.utils import timezone
from django.views import View
from django.views.decorators.csrf import csrf_exempt
from django.utils.decorators import method_decorator

from core.auth import authenticate_request
from core.notifications.models import NotificationSettings
from core.services import interactions

from . import anthropic_client, canned, capture, prompts, quotas, tiers
from .anthropic_client import AssistantConfigError
from .consent import ai_withdrawn
from .models import Conversation, Message, MessageRole

logger = logging.getLogger(__name__)


def _auth(request: HttpRequest, *, method: str = "POST"):
    """Run JWT + rate-limit pipeline, scoped to the assistant groups."""
    return authenticate_request(
        request,
        ip_group="assistant:ip",
        ip_rate=settings.ASSISTANT_RATE_LIMIT_IP,
        user_group="assistant:user",
        user_rate=settings.ASSISTANT_RATE_LIMIT_USER,
        method=method,
    )


def _burst_limited(request: HttpRequest) -> bool:
    """Second rate-limit pass for short bursts (e.g. 5/10s)."""
    from django_ratelimit.core import is_ratelimited

    return is_ratelimited(
        request=request,
        group="assistant:burst",
        key=lambda _g, r: f"u:{getattr(r, 'user_id', '')}",
        rate=settings.ASSISTANT_RATE_LIMIT_BURST,
        method="POST",
        increment=True,
    )


def _cancel_key(conv_id: uuid.UUID) -> str:
    return f"assistant:cancel:{conv_id}"


def _format_sse(kind: str, payload: Any) -> bytes:
    """One SSE frame: `event: <kind>\\ndata: <json>\\n\\n`."""
    body = json.dumps(payload, separators=(",", ":"))
    return f"event: {kind}\ndata: {body}\n\n".encode("utf-8")


def _json_error(message: str, status: int = 400, **extra) -> JsonResponse:
    return JsonResponse({"error": message, **extra}, status=status)


def _plan_required(message: str, needs: str) -> JsonResponse:
    """403 that tells the client which plan unlocks what it just asked for.

    Same contract every assistant endpoint uses, so the clients have one
    branch for "you can't do this yet" instead of one per route.
    """
    return _json_error(message, status=403, code="plan_required", plan_required=needs)


_AI_OFF = {
    "en": "You turned off sharing with Anthropic, so Loop can't answer. Turn it "
    "back on in the mobile app: More › Profile.",
    "es": "Retiraste el permiso para compartir datos con Anthropic, así que Loop no "
    "puede responder. Actívalo en la app móvil: Más › Perfil.",
}


def _ai_consent_required(user_id: uuid.UUID) -> JsonResponse:
    locale = _user_locale(user_id)
    return _json_error(
        _AI_OFF.get(locale, _AI_OFF["en"]), status=403, code="ai_consent_required"
    )


def _user_locale(user_id: uuid.UUID) -> str:
    """The language the user reads in. Canned answers are rendered server-side,
    so unlike the LLM tier we cannot let the model match the user's language —
    we have to know it."""
    row = NotificationSettings.objects.filter(user_id=user_id).first()
    return (row.locale if row else "en") or "en"


def _resolve_deep(user_id: uuid.UUID, plan: str) -> bool:
    """Whether this message gets the deep (Sonnet) model.

    Three things must agree, and the user is party to none of them: the
    global admin switch, the plan, and the user's remaining daily cap.
    There is deliberately no request field — a user cannot ask for Sonnet,
    so they can never be told "no" either.
    """
    if not tiers.is_llm_tier(plan):
        return False
    if not prompts.deep_mode_enabled():
        return False
    return quotas.deep_allowed(user_id)


# ---------- POST /chat/ (SSE) ----------


@method_decorator(csrf_exempt, name="dispatch")
class ChatView(View):
    http_method_names = ["post"]

    def post(self, request: HttpRequest):
        early = _auth(request)
        if early is not None:
            return early
        if _burst_limited(request):
            return _json_error("Rate limit exceeded", status=429)

        try:
            body = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return _json_error("Invalid JSON body")

        content = (body.get("content") or "").strip()
        max_chars = settings.ASSISTANT_MAX_INPUT_CHARS
        if not content:
            return _json_error("Empty content")
        if len(content) > max_chars:
            return _json_error(
                f"Message too long (max {max_chars} chars)", status=413
            )

        user_id = request.user_id

        try:
            quota_snapshot = quotas.check(user_id)
        except quotas.QuotaExceeded as e:
            return _json_error(
                "Quota exceeded",
                status=429,
                kind=e.kind,
                reset_at=e.reset_at.isoformat(),
            )

        # Only the `llm` tier reaches the model. Free has no assistant at
        # all; Pro has the deterministic catalogue at /actions/.
        if not tiers.is_llm_tier(quota_snapshot.plan):
            return _plan_required(
                "The conversational assistant needs a Studio plan.", "studio"
            )
        if ai_withdrawn(user_id):
            return _ai_consent_required(user_id)

        conv_id_raw = body.get("conversation_id")
        if conv_id_raw:
            try:
                conv = Conversation.objects.get(
                    id=conv_id_raw, user_id=user_id, archived=False
                )
            except Conversation.DoesNotExist:
                return _json_error("Conversation not found", status=404)
        else:
            conv = Conversation.objects.create(
                user_id=user_id, title=_derive_title(content)
            )

        # Read the history BEFORE persisting the new turn: `build_messages`
        # appends `content` itself, so reading after the insert sent the
        # user's text twice in a row.
        history_messages = prompts.build_messages(conv, content)

        # Persist the user turn upfront so on-disconnect we don't lose it.
        user_msg = Message.objects.create(
            conversation=conv,
            role=MessageRole.USER,
            content=[{"type": "text", "text": content}],
        )

        now = timezone.now()
        plan = quota_snapshot.plan

        try:
            system_blocks = prompts.build_system_blocks(
                user_id, plan=plan, now=now
            )
        except Exception as e:  # noqa: BLE001
            logger.exception("Failed to build system blocks")
            _stamp_outcome(user_msg.pk, "error:context")
            return _json_error(f"Failed to prepare context: {e}", status=500)

        # The deep model is a server-side decision (admin switch + plan +
        # daily cap). No request field, no button: the user gets the better
        # model or doesn't, and is never shown a lever they can't pull.
        used_deep = _resolve_deep(user_id, plan)
        model = prompts.select_model(plan, deep=used_deep)
        max_tokens = settings.ASSISTANT_MAX_TOKENS_OUT

        cancel_key = _cancel_key(conv.id)
        # A new POST means "run THIS one". Clearing the flag up front is
        # what stops a previous Stop — whose flag outlives its turn by up
        # to 60s — from killing the message the user just sent.
        cache.delete(cancel_key)

        # How the turn ended, stamped on the USER row (see `_stamp_outcome`).
        # Stays None until a branch below sets it; still None in `finally`
        # means the client vanished mid-turn.
        outcome: dict[str, Any] = {"value": None}
        started = time.monotonic()

        def _run_stream() -> Iterable[bytes]:
            yield _format_sse(
                "meta",
                {
                    "conversation_id": str(conv.id),
                    "user_message_id": str(user_msg.id),
                    "model": model,
                    "plan": plan,
                    "messages_remaining_today": (
                        None
                        if quota_snapshot.daily_message_cap is None
                        else max(
                            0,
                            quota_snapshot.daily_message_cap
                            - quota_snapshot.messages_sent_today
                            - 1,
                        )
                    ),
                },
            )

            from .anthropic_client import AppendedMessage as _Appended
            from .anthropic_client import TurnResult as _TurnResult

            # Written as the turn happens, not at the end.
            #
            # The old code collected every message and persisted the lot
            # after the generator finished. Anything that killed the stream
            # first — a worker timeout on a long turn, a dropped phone
            # connection — threw all of it away. The tools had ALREADY run,
            # so the user was left with a real project and eight real tasks
            # and a conversation that never mentioned creating them. Writing
            # each row as it is produced means a cut stream loses at most
            # the tail.
            last_assistant_pk: dict[str, Any] = {"pk": None}

            def _persist(msg: _Appended) -> None:
                row = Message.objects.create(
                    conversation=conv,
                    role=(
                        MessageRole.ASSISTANT
                        if msg.kind == "assistant"
                        else MessageRole.TOOL
                    ),
                    content=msg.content,
                    model=model if msg.kind == "assistant" else "",
                )
                if msg.kind == "assistant":
                    last_assistant_pk["pk"] = row.pk
                # Touch the thread now too, so a cut stream still leaves the
                # conversation at the top of the user's list.
                conv.save(update_fields=["updated_at"])

            result: _TurnResult | None = None
            try:
                for item in anthropic_client.run_turn_iter(
                    user_id=user_id,
                    system_blocks=system_blocks,
                    messages=history_messages,
                    model=model,
                    max_tokens=max_tokens,
                    plan=plan,
                    is_cancelled=lambda: bool(cache.get(cancel_key)),
                    on_append=_persist,
                ):
                    if isinstance(item, _TurnResult):
                        result = item
                        continue
                    # Tuple (kind, payload) — forward to browser immediately
                    # so the user sees text appear as the model writes it.
                    kind, payload = item
                    if kind == "ping":
                        # SSE comment: keeps proxies from idling the socket
                        # out and every client ignores it.
                        yield b": ping\n\n"
                        continue
                    yield _format_sse(kind, payload)
            except AssistantConfigError as e:
                logger.error("Assistant config error: %s", e)
                outcome["value"] = "error:config"
                yield _format_sse(
                    "error",
                    {"message": str(e), "code": "config"},
                )
                yield _format_sse("done", {"ok": False})
                return
            except Exception as e:  # noqa: BLE001
                logger.exception("Assistant run_turn failed")
                outcome["value"] = f"error:{type(e).__name__}"
                msg = _humanize_anthropic_error(e)
                yield _format_sse("error", {"message": msg})
                yield _format_sse("done", {"ok": False})
                return

            if result is None:
                # Defensive — generator exited without a TurnResult.
                outcome["value"] = "error:no_result"
                yield _format_sse("error", {"message": "no result"})
                yield _format_sse("done", {"ok": False})
                return

            # Every row is already written (see `_persist`). All that's left
            # is to stamp the totals onto the turn's last assistant row —
            # they're only knowable now.
            if last_assistant_pk["pk"] is not None:
                Message.objects.filter(pk=last_assistant_pk["pk"]).update(
                    stop_reason=result.final_stop_reason,
                    tokens_in=result.total_usage.tokens_in,
                    tokens_out=result.total_usage.tokens_out,
                    cache_read_in=result.total_usage.cache_read_in,
                    cache_creation_in=result.total_usage.cache_creation_in,
                )

            quotas.record(
                user_id,
                tokens_in=result.total_usage.tokens_in,
                tokens_out=result.total_usage.tokens_out,
                cache_read_in=result.total_usage.cache_read_in,
                deep=used_deep,
            )
            # One interaction per assistant message, tagged by the client
            # channel (web/mobile). Best-effort — never breaks the stream.
            interactions.record_from_request(request)

            conv.save(update_fields=["updated_at"])

            outcome["value"] = result.final_stop_reason or "end_turn"
            yield _format_sse(
                "done",
                {
                    "ok": True,
                    "stop_reason": result.final_stop_reason,
                    "conversation_id": str(conv.id),
                },
            )

        def event_stream() -> Iterable[bytes]:
            try:
                yield from _run_stream()
            finally:
                # The client can vanish mid-stream — Stop, navigation, a
                # dropped connection — which raises GeneratorExit right
                # here. Clearing the cancel flag in `finally` is what
                # guarantees an abandoned turn never poisons the next one:
                # the flag dies with the turn that owned it, not 60s later.
                cache.delete(cancel_key)
                # A turn that never reached a branch above was cut: the
                # client (or a proxy) hung up first. Recording it is what
                # makes these visible — before, a cut turn left no trace.
                final = outcome["value"] or "cut"
                _stamp_outcome(user_msg.pk, final)
                logger.info(
                    "assistant turn conv=%s outcome=%s secs=%.1f model=%s",
                    conv.id,
                    final,
                    time.monotonic() - started,
                    model,
                )

        response = StreamingHttpResponse(
            event_stream(), content_type="text/event-stream"
        )
        response["Cache-Control"] = "no-cache"
        response["X-Accel-Buffering"] = "no"
        return response


# ---------- GET /actions/ · POST /actions/<id>/ ----------


@method_decorator(csrf_exempt, name="dispatch")
class ActionsView(View):
    """The `canned` tier's catalogue — Pro's chat.

    Deliberately not SSE: there is nothing to stream. A catalogue action
    is one database query and a template, so it answers in one JSON
    response and cannot half-finish.

    It spends no quota either. `quotas.record` exists to meter what we pay
    Anthropic, and this path never leaves our servers — charging a message
    for it would be inventing a cost. The rate limiter still applies.
    """

    http_method_names = ["get"]

    def get(self, request: HttpRequest):
        early = _auth(request, method="GET")
        if early is not None:
            return early

        plan = quotas.get_or_create_profile(request.user_id).plan
        if not tiers.is_canned_tier(plan):
            return _plan_required("No action catalogue on this plan.", "pro")

        return JsonResponse(
            {"groups": canned.catalogue(_user_locale(request.user_id))}
        )


@method_decorator(csrf_exempt, name="dispatch")
class RunActionView(View):
    http_method_names = ["post"]

    def post(self, request: HttpRequest, action_id: str):
        early = _auth(request)
        if early is not None:
            return early
        if _burst_limited(request):
            return _json_error("Rate limit exceeded", status=429)

        try:
            body = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return _json_error("Invalid JSON body")

        user_id = request.user_id
        plan = quotas.get_or_create_profile(user_id).plan
        if not tiers.is_canned_tier(plan):
            return _plan_required("No action catalogue on this plan.", "pro")

        query = (body.get("query") or "").strip()
        if len(query) > settings.ASSISTANT_MAX_INPUT_CHARS:
            return _json_error("Query too long", status=413)

        conv_id_raw = body.get("conversation_id")
        if conv_id_raw:
            try:
                conv = Conversation.objects.get(
                    id=conv_id_raw, user_id=user_id, archived=False
                )
            except Conversation.DoesNotExist:
                return _json_error("Conversation not found", status=404)
        else:
            conv = None

        locale = _user_locale(user_id)
        try:
            answer = canned.run(action_id, user_id, locale=locale, query=query)
        except canned.UnknownAction:
            return _json_error(f"Unknown action: {action_id}", status=404)
        except Exception as e:  # noqa: BLE001 — one bad query must not 500 the chat
            logger.exception("Canned action %s failed", action_id)
            return _json_error(f"Could not run that action: {e}", status=502)

        # Persist as a normal turn. The user's side is the action's own
        # label, so the thread reads like a conversation and — if they
        # upgrade to Studio mid-thread — the model sees coherent history
        # instead of an assistant talking to itself.
        if conv is None:
            conv = Conversation.objects.create(
                user_id=user_id, title=_derive_title(answer["label"])
            )
        Message.objects.create(
            conversation=conv,
            role=MessageRole.USER,
            content=[{"type": "text", "text": answer["label"]}],
        )
        assistant_msg = Message.objects.create(
            conversation=conv,
            role=MessageRole.ASSISTANT,
            content=answer["content"],
            model="",  # nothing answered this but our own templates
            stop_reason="canned",
        )
        conv.save(update_fields=["updated_at"])
        interactions.record_from_request(request)

        return JsonResponse(
            {
                "conversation_id": str(conv.id),
                "message_id": str(assistant_msg.id),
                "action_id": action_id,
                "label": answer["label"],
                "content": answer["content"],
                # Not persisted above on purpose: see `canned.run`.
                "studio_hint": answer["studio_hint"],
            }
        )


# ---------- POST /cancel/ ----------


@method_decorator(csrf_exempt, name="dispatch")
class CancelView(View):
    http_method_names = ["post"]

    def post(self, request: HttpRequest):
        early = _auth(request)
        if early is not None:
            return early
        try:
            body = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return _json_error("Invalid JSON")
        conv_id = body.get("conversation_id")
        if not conv_id:
            return _json_error("Missing conversation_id")
        if not Conversation.objects.filter(
            id=conv_id, user_id=request.user_id
        ).exists():
            return _json_error("Conversation not found", status=404)
        cache.set(_cancel_key(uuid.UUID(str(conv_id))), 1, 60)
        return JsonResponse({"ok": True})


# ---------- GET /conversations/ ----------


@method_decorator(csrf_exempt, name="dispatch")
class ConversationsView(View):
    http_method_names = ["get"]

    def get(self, request: HttpRequest):
        early = _auth(request, method="GET")
        if early is not None:
            return early
        rows = Conversation.objects.filter(
            user_id=request.user_id, archived=False
        ).order_by("-updated_at")[:50]
        return JsonResponse(
            {
                "conversations": [
                    {
                        "id": str(c.id),
                        "title": c.title,
                        "updated_at": c.updated_at.isoformat(),
                    }
                    for c in rows
                ]
            }
        )


@method_decorator(csrf_exempt, name="dispatch")
class ConversationMessagesView(View):
    http_method_names = ["get"]

    def get(self, request: HttpRequest, conv_id: str):
        early = _auth(request, method="GET")
        if early is not None:
            return early
        try:
            conv = Conversation.objects.get(id=conv_id, user_id=request.user_id)
        except Conversation.DoesNotExist:
            return _json_error("Not found", status=404)
        msgs = list(Message.objects.filter(conversation=conv).order_by("created"))
        return JsonResponse(
            {
                "id": str(conv.id),
                "title": conv.title,
                "messages": [
                    {
                        "id": str(m.id),
                        "role": m.role,
                        "content": m.content,
                        "model": m.model,
                        "created": m.created.isoformat(),
                    }
                    for m in msgs
                ],
            }
        )


# ---------- DELETE /conversations/<id>/ ----------


@method_decorator(csrf_exempt, name="dispatch")
class ConversationDetailView(View):
    """Delete one conversation and its messages for good (right to erasure).

    Free plans may delete too: a downgrade must not lock someone out of
    removing what they wrote while they had the assistant.
    """

    http_method_names = ["delete"]

    def delete(self, request: HttpRequest, conv_id: str):
        early = _auth(request, method="DELETE")
        if early is not None:
            return early
        deleted, _ = Conversation.objects.filter(
            id=conv_id, user_id=request.user_id
        ).delete()
        if not deleted:
            return _json_error("Not found", status=404)
        return JsonResponse({"ok": True})


# ---------- GET /usage/ ----------


@method_decorator(csrf_exempt, name="dispatch")
# ---------- POST /parse-capture/ ----------


@method_decorator(csrf_exempt, name="dispatch")
class ParseCaptureView(View):
    """Interpreta una línea de captura rápida y devuelve un borrador.

    **No escribe nada.** El guardado sigue siendo `createTask` y compañía,
    disparado por el usuario cuando ya vio lo que se va a guardar. Aquí solo se
    traduce texto suelto a campos.

    Es tier de pago: la captura rápida entera funciona sin esto (el parser de
    `#`, `@`, `~` y `!` vive en el cliente y no llama a nadie), así que negar
    este endpoint a un plan free no le quita ninguna función, solo el atajo.
    """

    http_method_names = ["post"]

    def post(self, request: HttpRequest):
        early = _auth(request)
        if early is not None:
            return early
        if _burst_limited(request):
            return _json_error("Rate limit exceeded", status=429)

        try:
            body = json.loads(request.body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return _json_error("Invalid JSON body")

        text = (body.get("text") or "").strip()
        if not text:
            return _json_error("Empty text")
        # Una captura es una línea. El tope es generoso a propósito, pero existe:
        # sin él, este endpoint sería una vía barata de mandar un libro al modelo.
        if len(text) > 2000:
            return _json_error("Text too long (max 2000 chars)", status=413)

        user_id = request.user_id

        try:
            snapshot = quotas.check(user_id)
        except quotas.QuotaExceeded as e:
            return _json_error(
                "Quota exceeded",
                status=429,
                kind=e.kind,
                reset_at=e.reset_at.isoformat(),
            )

        if not tiers.is_llm_tier(snapshot.plan):
            # Same frontier as the chat: this is our money reaching the
            # model. The rest of quick capture (the `#`, `@`, `~`, `!`
            # parser) is local and every plan keeps it — only the
            # interpret-with-AI shortcut is gated.
            return _plan_required(
                "Interpreting a capture with AI needs a Studio plan.", "studio"
            )
        if ai_withdrawn(user_id):
            return _ai_consent_required(user_id)

        kind_hint = body.get("kind")
        projects = capture.capturable_projects(user_id)

        try:
            result = capture.interpret(
                text,
                projects,
                now=timezone.localtime(),
                kind_hint=kind_hint if isinstance(kind_hint, str) else None,
            )
        except AssistantConfigError as e:
            return _json_error(str(e), status=503)
        except Exception as e:  # noqa: BLE001
            logger.exception("parse-capture failed")
            return _json_error(f"Could not interpret the capture: {e}", status=502)

        # Cuenta tokens pero NO mensaje: no es una conversación, y gastar del
        # cupo diario de chat por pulsar ⌘↵ sería cobrar dos veces la misma cosa.
        quotas.record(
            user_id,
            tokens_in=result.tokens_in,
            tokens_out=result.tokens_out,
            cache_read_in=0,
            counts_message=False,
        )

        return JsonResponse({"draft": result.draft.to_json()})


class UsageView(View):
    http_method_names = ["get"]

    def get(self, request: HttpRequest):
        early = _auth(request, method="GET")
        if early is not None:
            return early
        snap = quotas.get_usage(request.user_id)
        profile = quotas.get_or_create_profile(request.user_id)
        from core.assistant.models import EXTERNALLY_MANAGED_SOURCES
        from core.billing.catalog import period_for_profile
        from core.billing.manage import manage_url_for

        # `has_subscription` used to mean "has a Stripe subscription". Now
        # that a plan can also come from the App Store or Google Play it means
        # "someone is charging this account", whichever channel that is —
        # otherwise mobile purchasers would see the upgrade CTA forever.
        # One column now answers that for every channel.
        has_subscription = bool(profile.billing_transaction_id)

        return JsonResponse(
            {
                "plan": snap.plan,
                # Which of the three assistants this account gets:
                # "none" | "canned" | "llm". Web and mobile branch on this
                # instead of re-deriving the rule from `plan`.
                "assistant_mode": tiers.assistant_mode(snap.plan),
                "messages_sent_today": snap.messages_sent_today,
                "daily_message_cap": snap.daily_message_cap,
                "tokens_used_month": snap.tokens_used_month,
                "monthly_token_cap": snap.monthly_token_cap,
                "reset_at": snap.reset_at.isoformat(),
                "is_billing_exempt": profile.is_billing_exempt,
                "has_subscription": has_subscription,
                "plan_renews_at": (
                    profile.plan_renews_at.isoformat()
                    if profile.plan_renews_at
                    else None
                ),
                "had_retention_offer": profile.had_retention_offer,
                "subscription_period": period_for_profile(profile),
                "cancel_at_period_end": profile.cancel_at_period_end,
                # Which channel sold the plan, so each client can send the user
                # to the right place to manage it — and hide its own checkout
                # when it isn't the one that sold it.
                "billing_source": profile.billing_source or "",
                # True for every paid source, web included: since the web moved
                # to RevenueCat's customer portal we no longer own a checkout
                # or a cancel button for anyone. This replaced `store_managed`,
                # which was only true for Apple and Google and would have left
                # a web subscriber looking at a checkout that no longer exists.
                "externally_managed": (
                    profile.billing_source in EXTERNALLY_MANAGED_SOURCES
                ),
                "manage_url": manage_url_for(profile),
            }
        )


# ---------- GET /healthz/ ----------


@method_decorator(csrf_exempt, name="dispatch")
class HealthView(View):
    """Diagnostic endpoint — verifies the API key is wired without leaking it.

    Reports prefix + length only, plus the configured model name. Useful
    to debug "is my Render env var actually set?" without ever logging
    the key. JWT-gated like everything else; admin-only.
    """

    http_method_names = ["get"]

    def get(self, request: HttpRequest):
        early = _auth(request, method="GET")
        if early is not None:
            return early
        from .quotas import get_or_create_profile

        profile = get_or_create_profile(request.user_id)
        if profile.plan != "admin":
            return _json_error("admin only", status=403)

        from django.conf import settings as dj

        key = (getattr(dj, "ANTHROPIC_API_KEY", "") or "").strip()
        return JsonResponse(
            {
                "model": getattr(dj, "ASSISTANT_MODEL_FAST", ""),
                "anthropic_key_present": bool(key),
                "anthropic_key_length": len(key),
                "anthropic_key_prefix": key[:10] if key else "",
                "anthropic_key_starts_with_sk_ant": key.startswith("sk-ant-"),
            }
        )


# ---------- helpers ----------


def _stamp_outcome(user_msg_pk, outcome: str) -> None:
    """Record how a chat turn ended on its USER row's `stop_reason`.

    Assistant rows already carry the model's stop_reason, but a turn that
    errors or gets cut before the first assistant row leaves nothing behind
    — that is how 32 dead turns went unnoticed. The user row exists from
    the start, so it is the one place every turn can report to. Values:
    `end_turn`, `tool_budget_closed`, `cancelled`, `error:<Class>`, `cut`.

    Best-effort: this runs in a `finally` and must never mask the real error.
    """
    try:
        Message.objects.filter(pk=user_msg_pk).update(stop_reason=outcome[:32])
    except Exception:  # noqa: BLE001
        logger.exception("Could not stamp assistant turn outcome")


def _derive_title(content: str) -> str:
    first_line = content.strip().splitlines()[0] if content.strip() else "Conversation"
    return first_line[:80]


def _humanize_anthropic_error(e: Exception) -> str:
    """Translate Anthropic SDK errors into actionable messages.

    Anthropic's `AuthenticationError` (HTTP 401) means the key is being
    sent but rejected — almost always a revoked or wrong key. Surfacing
    the underlying str makes that visible in the UI instead of an
    opaque 500.
    """
    name = type(e).__name__
    if name in {"AuthenticationError", "PermissionDeniedError"}:
        return (
            "Anthropic rejected the API key (HTTP 401/403). The key may be "
            "revoked, mis-pasted, or pointing at the wrong workspace. "
            "Update ANTHROPIC_API_KEY on the server and retry."
        )
    if name == "RateLimitError":
        return "Anthropic rate-limited the request. Try again shortly."
    if name == "APIConnectionError":
        return "Could not reach Anthropic. Check the backend's outbound network."
    return f"{name}: {e}"
