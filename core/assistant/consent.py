"""Permission to send the person's content to Anthropic (App Review 5.1.2(i)).

`NotificationSettings.ai_consent` has three states: None (never asked), True
and False (withdrawn). Withdrawing is honoured on every channel.

"Never asked" depends on the channel. The mobile app asks before anything is
sent, so what comes from it needs an explicit yes. The web discloses it in the
privacy policy and does not ask, so None keeps working there. The chat does not
use that rule: app builds older than the question already send the mobile
header and have no way to answer, so for them the chat only stops on False.
"""

from __future__ import annotations

import uuid
from typing import Optional

from core.notifications.models import NotificationSettings


def ai_consent(user_id: uuid.UUID) -> Optional[bool]:
    return (
        NotificationSettings.objects.filter(user_id=user_id)
        .values_list("ai_consent", flat=True)
        .first()
    )


def ai_withdrawn(user_id: uuid.UUID) -> bool:
    return ai_consent(user_id) is False


def reflection_allowed(user_id: uuid.UUID, *, from_mobile: bool) -> bool:
    consent = ai_consent(user_id)
    return consent is True or (consent is None and not from_mobile)
