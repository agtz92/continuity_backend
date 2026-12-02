"""Loop's graveyard autopsy (docs/_archive/state-closure/STATE_CLOSURE_FINAL.md §5.3, D12).

Compute-on-write: a per-project reflection is generated once, when a project is
killed (Capa A); the cross-project pattern is recomputed only when a new project
dies, above a 3-death threshold (Capa B). Reading them never calls the model.

Both are stored in every app language (`*_i18n`), because the user can switch
language long after the kill and reading must not call the model. The plain
column keeps the text in the language the user had at the time (fallback).

All work here is BEST-EFFORT and Pro+, and runs in a background thread: the
model calls take several seconds and used to hold the kill's response (the Kill
button stayed disabled meanwhile). Any failure (no API key, free plan, API
error, a restart mid-way) only means no reflection. Revive marks the cached
pattern stale so the next death recomputes it.
"""

from __future__ import annotations

import logging
import threading
import uuid
from typing import Optional

from django.conf import settings
from django.db import close_old_connections, connection, transaction
from django.utils import timezone

from ..assistant.consent import reflection_allowed
from ..assistant.models import AccountProfile
from ..models import GraveyardInsight, Project, ProjectStatus
from ..notifications.models import NotificationSettings
from ..quotas import effective_plan

logger = logging.getLogger(__name__)

GRAVEYARD_PATTERN_THRESHOLD = 3
_AUTOPSY_PLANS = {"pro", "studio", "admin"}


def _plan(user_id: uuid.UUID) -> str:
    profile = AccountProfile.objects.filter(user_id=user_id).only("plan").first()
    return effective_plan(profile) if profile else "free"


_LANGUAGE_NAMES = {"es": "Spanish", "en": "English"}


def user_locale(user_id: uuid.UUID) -> str:
    """The app language of the user, as a key of `*_i18n`."""
    s = NotificationSettings.objects.filter(user_id=user_id).only("locale").first()
    locale = (s.locale if s and s.locale else "en").split("-")[0].lower()
    return locale if locale in _LANGUAGE_NAMES else "en"


def localized(i18n: Optional[dict], fallback: str, locale: str) -> str:
    # A restored backup is user-supplied JSON: anything but a string is ignored.
    text = i18n.get(locale) if isinstance(i18n, dict) else None
    return text if isinstance(text, str) and text else fallback


def _complete(prompt: str, *, max_tokens: int = 320) -> str:
    from ..assistant.anthropic_client import _build_anthropic_client

    client = _build_anthropic_client()
    resp = client.messages.create(
        model=settings.ASSISTANT_MODEL_FAST,
        max_tokens=max_tokens,
        messages=[{"role": "user", "content": prompt}],
    )
    parts = [b.text for b in resp.content if getattr(b, "type", None) == "text"]
    return "\n".join(parts).strip()


def _in_all_languages(text: str, source: Optional[str], *, max_tokens: int) -> dict[str, str]:
    """`text` in every app language. `source` is the one it is written in (None
    = unknown: translate to all). A failed translation is left out, so the
    reader falls back to the original instead of losing the text."""
    out = {source: text} if source else {}
    for code, name in _LANGUAGE_NAMES.items():
        if code in out:
            continue
        try:
            translated = _complete(
                f"Translate the text below into natural, warm {name}, second person "
                "(in Spanish, informal 'tu'). Keep project names as they are. No "
                "em-dashes. If it is already in that language, return it unchanged. "
                f"Output only the resulting text.\n\n{text}",
                max_tokens=max_tokens,
            )
        except Exception:
            logger.exception("graveyard translation to %s failed", code)
            continue
        if translated:
            out[code] = translated
    return out


def schedule_on_kill(
    user_id: uuid.UUID, project_id: uuid.UUID, *, from_mobile: bool = False
) -> None:
    """Start the autopsy once the kill is committed, without waiting for it."""
    if not settings.ANTHROPIC_API_KEY:
        return
    transaction.on_commit(
        lambda: threading.Thread(
            target=_run_in_thread,
            args=(user_id, project_id, from_mobile),
            name="graveyard-autopsy",
            daemon=True,
        ).start()
    )


def _run_in_thread(user_id: uuid.UUID, project_id: uuid.UUID, from_mobile: bool) -> None:
    close_old_connections()
    try:
        generate_on_kill(user_id, project_id, from_mobile=from_mobile)
    finally:
        # The thread has its own DB connection and nobody else will close it.
        connection.close()


def generate_on_kill(
    user_id: uuid.UUID, project_id: uuid.UUID, *, from_mobile: bool = False
) -> None:
    """Generate the per-project reflection and (>=3 deaths) the pattern. Never raises."""
    try:
        if not settings.ANTHROPIC_API_KEY or _plan(user_id) not in _AUTOPSY_PLANS:
            return
        project = Project.objects.filter(
            pk=project_id, user_id=user_id, status=ProjectStatus.KILLED
        ).first()
        if not reflection_allowed(user_id, from_mobile=from_mobile):
            return
        if project is None:  # revived or deleted before we got here
            return
        locale = user_locale(user_id)
        _generate_reflection(project, locale)
        _recompute_pattern(user_id, locale)
    except Exception:  # best-effort: the kill already committed
        logger.exception("graveyard autopsy failed for project %s", project_id)


def mark_pattern_stale(user_id: uuid.UUID) -> None:
    """Called on revive — the death set changed, so the cached pattern is stale."""
    GraveyardInsight.objects.filter(user_id=user_id).update(is_stale=True)


def _generate_reflection(project: Project, locale: str) -> None:
    prompt = (
        "A user just ended (killed) a project on purpose. Write a short, "
        "compassionate reflection (2-3 sentences, second person, no preamble) on "
        "why it likely ended and the lesson worth keeping. Be a peer, not a coach. "
        f"Do not use em-dashes. Write it in {_LANGUAGE_NAMES[locale]}.\n\n"
        f"Project: {project.name}\n"
        f"Why they killed it: {project.killed_reason}\n"
        f"What they learned: {project.killed_learnings}\n"
        f"Would restart: {project.killed_would_restart or 'n/a'}\n"
    )
    text = _complete(prompt, max_tokens=200)
    if not text:
        return
    i18n = _in_all_languages(text, locale, max_tokens=300)
    # Only these columns, and only if this is still the same death: the user may
    # have edited, revived or re-killed the project while the model was writing.
    Project.objects.filter(
        pk=project.pk, status=ProjectStatus.KILLED, killed_at=project.killed_at
    ).update(killed_ai_reflection=text, killed_ai_reflection_i18n=i18n)


def _recompute_pattern(user_id: uuid.UUID, locale: str) -> None:
    killed = list(
        Project.objects.filter(user_id=user_id, status=ProjectStatus.KILLED)
        .order_by("-killed_at")
        .values("name", "killed_reason", "killed_learnings", "killed_would_restart")[:30]
    )
    insight, _ = GraveyardInsight.objects.get_or_create(user_id=user_id)

    if len(killed) < GRAVEYARD_PATTERN_THRESHOLD:
        insight.deaths_count = len(killed)
        insight.is_stale = False
        insight.save(update_fields=["deaths_count", "is_stale", "updated_at"])
        return

    lines = "\n".join(
        f"- {k['name']}: reason={k['killed_reason']}; learned={k['killed_learnings']}"
        for k in killed
    )
    prompt = (
        "Here are a user's killed projects. In 3-4 sentences, name the strongest "
        "recurring PATTERN in why they die and one concrete change for next time. "
        f"Compassionate peer tone, second person, no preamble, no em-dashes. "
        f"Write it in {_LANGUAGE_NAMES[locale]}.\n\n"
        f"{lines}\n"
    )
    text = _complete(prompt, max_tokens=320)
    if text:
        insight.body = text
        insight.body_i18n = _in_all_languages(text, locale, max_tokens=480)
        insight.deaths_count = len(killed)
        insight.computed_at = timezone.now()
        insight.is_stale = False
        insight.save()


def translate_existing(user_id: uuid.UUID) -> int:
    """Fill the missing languages of one user's stored texts (written before
    both were kept). Returns how many texts were updated. Skips complete ones,
    so it is safe to run again."""
    wanted = _LANGUAGE_NAMES.keys()
    done = 0
    for p in Project.objects.filter(user_id=user_id).exclude(killed_ai_reflection=""):
        if wanted <= (p.killed_ai_reflection_i18n or {}).keys():
            continue
        i18n = _in_all_languages(p.killed_ai_reflection, None, max_tokens=300)
        if i18n:
            done += Project.objects.filter(
                pk=p.pk, killed_ai_reflection=p.killed_ai_reflection
            ).update(killed_ai_reflection_i18n=i18n)
    g = GraveyardInsight.objects.filter(user_id=user_id).exclude(body="").first()
    if g and not wanted <= (g.body_i18n or {}).keys():
        i18n = _in_all_languages(g.body, None, max_tokens=480)
        if i18n:
            done += GraveyardInsight.objects.filter(pk=g.pk, body=g.body).update(body_i18n=i18n)
    return done
