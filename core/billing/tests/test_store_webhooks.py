"""Tests for the App Store / Google Play webhook endpoint.

Covers the three things that go wrong with store notifications in practice:
an unauthenticated caller, the same event delivered several times, and the
distinction between "cancelled" (auto-renew off, access continues) and
"expired" (access is over) — getting that one backwards cuts paying users
off mid-period.

See `docs/integracion-pagos-web-y-movil.md`.
"""

from __future__ import annotations

import json
import uuid

import pytest
from django.urls import reverse

from core.assistant.models import AccountProfile, BillingSource, Plan
from core.billing import store_webhooks
from core.billing.models import StoreWebhookEvent


AUTH = "shared-secret-for-tests"


@pytest.fixture
def store_settings(settings):
    settings.REVENUECAT_WEBHOOK_AUTH = AUTH
    settings.STORE_PRODUCT_PRO_MONTHLY = "pro_monthly"
    settings.STORE_PRODUCT_PRO_ANNUAL = "pro_annual"
    settings.STORE_PRODUCT_STUDIO_MONTHLY = "studio_monthly"
    settings.STORE_PRODUCT_STUDIO_ANNUAL = "studio_annual"
    return settings


@pytest.fixture
def user_id() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture
def free_profile(db, user_id) -> AccountProfile:
    return AccountProfile.objects.create(user_id=user_id, plan=Plan.FREE.value)


def _payload(
    user_id: uuid.UUID,
    *,
    event_type: str = "INITIAL_PURCHASE",
    event_id: str = "evt_1",
    product_id: str = "pro_monthly",
    expiration_ms: int = 1_800_000_000_000,
    store: str = "APP_STORE",
    cancel_reason: str | None = None,
    environment: str | None = None,
) -> dict:
    event = {
        "id": event_id,
        "type": event_type,
        "app_user_id": str(user_id),
        "product_id": product_id,
        "store": store,
        "original_transaction_id": "1000000999",
        "expiration_at_ms": expiration_ms,
    }
    if cancel_reason:
        event["cancel_reason"] = cancel_reason
    if environment:
        event["environment"] = environment
    return {"api_version": "1.0", "event": event}


def _post(client, body: dict, *, auth: str | None = AUTH):
    headers = {"HTTP_AUTHORIZATION": auth} if auth is not None else {}
    return client.post(
        reverse("store-webhook"),
        data=json.dumps(body),
        content_type="application/json",
        **headers,
    )


@pytest.mark.django_db
class TestAuth:
    def test_missing_header_is_rejected(self, client, store_settings, free_profile):
        res = _post(client, _payload(free_profile.user_id), auth=None)
        assert res.status_code == 401
        free_profile.refresh_from_db()
        assert free_profile.plan == Plan.FREE.value

    def test_wrong_secret_is_rejected(self, client, store_settings, free_profile):
        res = _post(client, _payload(free_profile.user_id), auth="nope")
        assert res.status_code == 401

    def test_unconfigured_secret_rejects_everything(
        self, client, settings, free_profile
    ):
        """An open billing webhook is worse than a missing one."""
        settings.REVENUECAT_WEBHOOK_AUTH = ""
        res = _post(client, _payload(free_profile.user_id), auth="")
        assert res.status_code == 401


@pytest.mark.django_db
class TestLifecycle:
    def test_initial_purchase_grants_the_plan(
        self, client, store_settings, free_profile
    ):
        res = _post(client, _payload(free_profile.user_id))
        assert res.status_code == 200
        free_profile.refresh_from_db()
        assert free_profile.plan == Plan.PRO.value
        assert free_profile.billing_source == BillingSource.APPLE.value
        assert free_profile.billing_transaction_id == "1000000999"

    def test_play_store_purchase_maps_to_google(
        self, client, store_settings, free_profile
    ):
        res = _post(
            client,
            _payload(free_profile.user_id, store="PLAY_STORE", product_id="studio_annual"),
        )
        assert res.status_code == 200
        free_profile.refresh_from_db()
        assert free_profile.plan == Plan.STUDIO.value
        assert free_profile.billing_source == BillingSource.GOOGLE.value

    def test_web_billing_purchase_maps_to_web(
        self, client, store_settings, free_profile
    ):
        """The web channel arrives through the same webhook as the stores.

        That is the whole point of routing everything through RevenueCat:
        one endpoint, one event shape, and `billing_source` is the only thing
        that differs.
        """
        res = _post(client, _payload(free_profile.user_id, store="RC_BILLING"))
        assert res.status_code == 200
        free_profile.refresh_from_db()
        assert free_profile.plan == Plan.PRO.value
        assert free_profile.billing_source == BillingSource.WEB.value

    def test_cancellation_keeps_access_until_the_period_ends(
        self, client, store_settings, free_profile
    ):
        """"Cancelled" means auto-renew off, not "cut them off now"."""
        _post(client, _payload(free_profile.user_id))
        res = _post(
            client,
            _payload(free_profile.user_id, event_type="CANCELLATION", event_id="evt_2"),
        )
        assert res.status_code == 200
        free_profile.refresh_from_db()
        assert free_profile.plan == Plan.PRO.value
        assert free_profile.cancel_at_period_end is True

    def test_refund_revokes_immediately(self, client, store_settings, free_profile):
        _post(client, _payload(free_profile.user_id))
        res = _post(
            client,
            _payload(
                free_profile.user_id,
                event_type="CANCELLATION",
                event_id="evt_3",
                cancel_reason="CUSTOMER_SUPPORT",
            ),
        )
        assert res.status_code == 200
        free_profile.refresh_from_db()
        assert free_profile.plan == Plan.FREE.value

    def test_expiration_revokes(self, client, store_settings, free_profile):
        _post(client, _payload(free_profile.user_id))
        _post(
            client,
            _payload(free_profile.user_id, event_type="EXPIRATION", event_id="evt_4"),
        )
        free_profile.refresh_from_db()
        assert free_profile.plan == Plan.FREE.value
        assert free_profile.billing_source == ""

    def test_billing_issue_keeps_the_plan_during_grace(
        self, client, store_settings, free_profile
    ):
        """A card that just expired is a retry, not a churn."""
        _post(client, _payload(free_profile.user_id))
        _post(
            client,
            _payload(free_profile.user_id, event_type="BILLING_ISSUE", event_id="evt_5"),
        )
        free_profile.refresh_from_db()
        assert free_profile.plan == Plan.PRO.value


@pytest.mark.django_db
class TestIdempotencyAndSafety:
    def test_duplicate_delivery_is_processed_once(
        self, client, store_settings, free_profile
    ):
        body = _payload(free_profile.user_id)
        first = _post(client, body)
        second = _post(client, body)
        assert first.json()["status"] == "ok"
        assert second.json()["status"] == "duplicate"
        assert StoreWebhookEvent.objects.count() == 1

    def test_unknown_product_does_not_grant_a_plan(
        self, client, store_settings, free_profile
    ):
        """Refusing to guess: a stale product id must not hand out Studio."""
        res = _post(
            client, _payload(free_profile.user_id, product_id="mystery_tier")
        )
        assert res.status_code == 200
        assert res.json()["status"] == "ignored"
        free_profile.refresh_from_db()
        assert free_profile.plan == Plan.FREE.value

    def test_event_is_recorded_with_its_outcome(
        self, client, store_settings, free_profile
    ):
        _post(client, _payload(free_profile.user_id))
        row = StoreWebhookEvent.objects.get(event_id="evt_1")
        assert row.outcome == "granted"
        assert row.event_type == "INITIAL_PURCHASE"
        assert row.source == BillingSource.APPLE.value
        assert row.payload["event"]["product_id"] == "pro_monthly"

    def test_only_billing_fields_of_the_payload_are_stored(
        self, client, store_settings, free_profile
    ):
        body = _payload(free_profile.user_id)
        body["event"]["subscriber_attributes"] = {"$email": {"value": "ana@example.com"}}
        body["event"]["aliases"] = ["$RCAnonymousID:abc"]
        _post(client, body)
        row = StoreWebhookEvent.objects.get(event_id="evt_1")
        assert row.app_user_id == str(free_profile.user_id)
        assert set(row.payload["event"]) <= store_webhooks.BILLING_EVENT_FIELDS
        assert "ana@example.com" not in str(row.payload)
        assert str(free_profile.user_id) not in str(row.payload)

    def test_anonymous_purchase_is_recorded_but_not_applied(
        self, client, store_settings, free_profile
    ):
        """Pre-login purchases can't be attributed until a TRANSFER arrives."""
        body = _payload(free_profile.user_id)
        body["event"]["app_user_id"] = "$RCAnonymousID:abc123"
        res = _post(client, body)
        assert res.status_code == 200
        free_profile.refresh_from_db()
        assert free_profile.plan == Plan.FREE.value
        assert StoreWebhookEvent.objects.filter(event_id="evt_1").exists()

    def test_test_event_is_a_no_op(self, client, store_settings, free_profile):
        res = _post(
            client, _payload(free_profile.user_id, event_type="TEST", event_id="evt_t")
        )
        assert res.status_code == 200
        free_profile.refresh_from_db()
        assert free_profile.plan == Plan.FREE.value

    def test_missing_event_id_is_rejected(self, client, store_settings):
        res = _post(client, {"event": {"type": "RENEWAL"}})
        assert res.status_code == 400


@pytest.mark.django_db
class TestSandboxEnvironment:
    """Test purchases must not move plans on a production database.

    RevenueCat delivers sandbox and production events to the same endpoint,
    so the only thing separating them is `BILLING_TEST_MODE`.
    """

    def test_sandbox_event_is_recorded_but_not_applied(
        self, client, store_settings, free_profile
    ):
        store_settings.BILLING_TEST_MODE = False
        res = _post(
            client, _payload(free_profile.user_id, environment="SANDBOX")
        )

        assert res.status_code == 200
        free_profile.refresh_from_db()
        assert free_profile.plan == Plan.FREE.value

        # The payload still has to survive: it is how we answer questions
        # about a channel's event shape.
        row = StoreWebhookEvent.objects.get(event_id="evt_1")
        assert row.outcome == "sandbox_ignored"
        assert row.payload["event"]["environment"] == "SANDBOX"

    def test_sandbox_event_applies_when_test_mode_is_on(
        self, client, store_settings, free_profile
    ):
        store_settings.BILLING_TEST_MODE = True
        res = _post(
            client, _payload(free_profile.user_id, environment="SANDBOX")
        )

        assert res.status_code == 200
        free_profile.refresh_from_db()
        assert free_profile.plan == Plan.PRO.value
        assert free_profile.billing_source == BillingSource.APPLE.value

    def test_production_event_applies(self, client, store_settings, free_profile):
        store_settings.BILLING_TEST_MODE = False
        res = _post(
            client, _payload(free_profile.user_id, environment="PRODUCTION")
        )

        assert res.status_code == 200
        free_profile.refresh_from_db()
        assert free_profile.plan == Plan.PRO.value

    def test_absent_environment_is_treated_as_production(
        self, client, store_settings, free_profile
    ):
        """Dropping a real purchase is worse than applying a sandbox one."""
        store_settings.BILLING_TEST_MODE = False
        res = _post(client, _payload(free_profile.user_id))

        assert res.status_code == 200
        free_profile.refresh_from_db()
        assert free_profile.plan == Plan.PRO.value

    def test_sandbox_row_is_not_retried_on_redelivery(
        self, client, store_settings, free_profile
    ):
        """`sandbox_ignored` is a decision, not a failure — don't reprocess it."""
        store_settings.BILLING_TEST_MODE = False
        _post(client, _payload(free_profile.user_id, environment="SANDBOX"))

        store_settings.BILLING_TEST_MODE = True
        res = _post(client, _payload(free_profile.user_id, environment="SANDBOX"))

        assert res.json()["status"] == "duplicate"
        free_profile.refresh_from_db()
        assert free_profile.plan == Plan.FREE.value


@pytest.mark.django_db
class TestSandboxAllowlist:
    """`BILLING_SANDBOX_USER_IDS`: the App Review account buys in sandbox."""

    def test_listed_account_gets_its_sandbox_purchase(
        self, client, store_settings, free_profile
    ):
        store_settings.BILLING_TEST_MODE = False
        store_settings.BILLING_SANDBOX_USER_IDS = [str(free_profile.user_id)]
        res = _post(client, _payload(free_profile.user_id, environment="SANDBOX"))

        assert res.json()["status"] == "ok"
        free_profile.refresh_from_db()
        assert free_profile.plan == Plan.PRO.value

    def test_other_accounts_still_ignored(
        self, client, store_settings, free_profile
    ):
        store_settings.BILLING_TEST_MODE = False
        store_settings.BILLING_SANDBOX_USER_IDS = [str(uuid.uuid4())]
        res = _post(client, _payload(free_profile.user_id, environment="SANDBOX"))

        assert res.json()["status"] == "sandbox_ignored"
        free_profile.refresh_from_db()
        assert free_profile.plan == Plan.FREE.value

    def test_listed_account_sandbox_expiration_reverts(
        self, client, store_settings, free_profile
    ):
        """Sandbox renewals run on minutes; the expiry has to land too."""
        store_settings.BILLING_TEST_MODE = False
        store_settings.BILLING_SANDBOX_USER_IDS = [str(free_profile.user_id)]
        _post(client, _payload(free_profile.user_id, environment="SANDBOX"))
        _post(
            client,
            _payload(
                free_profile.user_id,
                event_type="EXPIRATION",
                event_id="evt_2",
                environment="SANDBOX",
            ),
        )

        free_profile.refresh_from_db()
        assert free_profile.plan == Plan.FREE.value

    def test_anonymous_id_never_matches(self, store_settings):
        store_settings.BILLING_TEST_MODE = False
        store_settings.BILLING_SANDBOX_USER_IDS = ["$rcanonymousid:abc"]
        assert not store_webhooks._accepts_sandbox(
            {"app_user_id": "$RCAnonymousID:abc"}
        )


@pytest.mark.django_db
class TestStoreMapping:
    """Which `store` values grant a plan, and which deliberately don't."""

    def test_unmapped_store_grants_nothing(
        self, client, store_settings, free_profile
    ):
        """`WEB_BILLING` was a guess; the documented value is `RC_BILLING`.

        Kept as a regression test because the failure is silent: an unmapped
        store drops the event, and nobody notices until someone has paid.
        """
        res = _post(client, _payload(free_profile.user_id, store="WEB_BILLING"))

        assert res.status_code == 200
        free_profile.refresh_from_db()
        assert free_profile.plan == Plan.FREE.value
        assert StoreWebhookEvent.objects.get(event_id="evt_1").outcome == "unusable"

    def test_test_store_grants_nothing(self, client, store_settings, free_profile):
        """RevenueCat's virtual store is for exercising a paywall, not selling."""
        res = _post(client, _payload(free_profile.user_id, store="TEST_STORE"))

        assert res.status_code == 200
        free_profile.refresh_from_db()
        assert free_profile.plan == Plan.FREE.value

    def test_promotional_grants_nothing(self, client, store_settings, free_profile):
        """Comps go through `is_billing_exempt`, not through a store event."""
        res = _post(client, _payload(free_profile.user_id, store="PROMOTIONAL"))

        assert res.status_code == 200
        free_profile.refresh_from_db()
        assert free_profile.plan == Plan.FREE.value


@pytest.mark.django_db
class TestReplayAfterConfigFix:
    """A purchase dropped by our own misconfiguration has to be recoverable.

    This is the situation that motivated it: `STORE_PRODUCT_*` was unset in
    production, a real `INITIAL_PURCHASE` was dropped as `unusable`, and
    because `unusable` was treated as a final decision there was no way to
    apply it short of charging the customer again.
    """

    def test_unmapped_product_is_dropped_then_replayable(
        self, client, settings, free_profile
    ):
        settings.REVENUECAT_WEBHOOK_AUTH = AUTH
        # The deployment that dropped it: no product ids configured.
        settings.STORE_PRODUCT_PRO_MONTHLY = ""
        settings.STORE_PRODUCT_PRO_ANNUAL = ""
        settings.STORE_PRODUCT_STUDIO_MONTHLY = ""
        settings.STORE_PRODUCT_STUDIO_ANNUAL = ""

        body = _payload(free_profile.user_id, store="RC_BILLING")
        res = _post(client, body)

        assert res.status_code == 200
        free_profile.refresh_from_db()
        assert free_profile.plan == Plan.FREE.value
        assert StoreWebhookEvent.objects.get(event_id="evt_1").outcome == "unusable"

        # Config fixed, same event replayed — no second charge.
        settings.STORE_PRODUCT_PRO_MONTHLY = "pro_monthly"
        res = _post(client, body)

        assert res.status_code == 200
        assert res.json()["status"] != "duplicate"
        free_profile.refresh_from_db()
        assert free_profile.plan == Plan.PRO.value
        assert free_profile.billing_source == BillingSource.WEB.value

    def test_an_applied_event_still_will_not_reprocess(
        self, client, store_settings, free_profile
    ):
        """Idempotency is untouched: only *unapplied* rows may be retried."""
        _post(client, _payload(free_profile.user_id))
        res = _post(client, _payload(free_profile.user_id))

        assert res.json()["status"] == "duplicate"
