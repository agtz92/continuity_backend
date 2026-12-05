import sys
from pathlib import Path
from decouple import config, Csv
import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = config("DJANGO_SECRET_KEY", default="dev-only-insecure-key")
DEBUG = config("DJANGO_DEBUG", default=False, cast=bool)
ALLOWED_HOSTS = config("DJANGO_ALLOWED_HOSTS", default="*", cast=Csv())

SUPABASE_URL = config("SUPABASE_URL", default="").rstrip("/")
# Admin operations require a session that passed TOTP (JWT claim aal=aal2).
# Emergency switch only: set ADMIN_REQUIRE_MFA=false on Render if every admin
# lost their authenticator. See docs/admin-panel.md.
ADMIN_REQUIRE_MFA = config("ADMIN_REQUIRE_MFA", default=True, cast=bool)
# Django's own /admin/ site. Off in production: it has a password-only login
# and no staff accounts exist (the real panel is admon.continuu.it). On by
# default when DEBUG so local inspection keeps working.
DJANGO_ADMIN_ENABLED = config("DJANGO_ADMIN_ENABLED", default=DEBUG, cast=bool)
SUPABASE_JWT_SECRET = config("SUPABASE_JWT_SECRET", default="")  # legacy HS256 fallback
SUPABASE_SERVICE_ROLE_KEY = config("SUPABASE_SERVICE_ROLE_KEY", default="")  # admin-only

# Resend — product/lifecycle emails (welcome + beta lifecycle). Auth emails
# (confirm/magic-link/reset) stay in Supabase. Empty key = no real sends
# (only dry_run rows are logged).
RESEND_API_KEY = config("RESEND_API_KEY", default="")
EMAIL_FROM = config("EMAIL_FROM", default="Alfredo <alfredo@continuu.it>")
# Where replies to hand-written admin emails land (core/notifications/direct.py).
EMAIL_REPLY_TO = config("EMAIL_REPLY_TO", default="hello@continuu.it")

# Google Tasks (plugin: importa tareas desde Google Tasks)
GOOGLE_OAUTH_CLIENT_ID = config("GOOGLE_OAUTH_CLIENT_ID", default="")
GOOGLE_OAUTH_CLIENT_SECRET = config("GOOGLE_OAUTH_CLIENT_SECRET", default="")
GOOGLE_OAUTH_REDIRECT_URI = config("GOOGLE_OAUTH_REDIRECT_URI", default="")
GOOGLE_OAUTH_FRONTEND_BASE_URL = config(
    "GOOGLE_OAUTH_FRONTEND_BASE_URL", default="http://localhost:3000"
)

# Public base URL of THIS backend — used to build the absolute ICS calendar
# feed URL the user subscribes to (iCloud/iOS, Google, Outlook).
BACKEND_PUBLIC_URL = config(
    "BACKEND_PUBLIC_URL", default="http://localhost:8000"
)
# Scopes for the Google Calendar push (plugin). Separate from Google Tasks.
GOOGLE_CALENDAR_SCOPES = [
    "https://www.googleapis.com/auth/calendar.events",
]
# Incremental auth means the token Google returns may carry MORE scopes than the
# single flow requested (tasks + calendar combined). Relax oauthlib's strict
# scope-equality check so the code exchange doesn't raise on that.
import os as _os  # noqa: E402

_os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")

# Notifications
NOTIFICATIONS_DEFAULT_TIMEZONE = config(
    "NOTIFICATIONS_DEFAULT_TIMEZONE", default="America/Mexico_City"
)
# Send Android `channelId` on push. Off until the app version that creates the
# channels (daily/reminders/weekly/announcements) is installed: Android drops a
# push aimed at a channel the device doesn't have.
EXPO_PUSH_ANDROID_CHANNELS = config(
    "EXPO_PUSH_ANDROID_CHANNELS", default=False, cast=bool
)

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "corsheaders",
    "core",
    "core.notifications.apps.NotificationsConfig",
    "core.assistant.apps.AssistantConfig",
    "core.admin_api.apps.AdminApiConfig",
    "core.cms.apps.CmsConfig",
    "core.billing.apps.BillingConfig",
    "core.announcements.apps.AnnouncementsConfig",
    "core.feedback.apps.FeedbackConfig",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # Outermost after SecurityMiddleware so static files (WhiteNoise) get it too.
    "core.security_headers.ContentSecurityPolicyMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "continuity.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "continuity.wsgi.application"

# Tests must NEVER touch the real (Supabase) database. conftest.py sets an
# in-memory SQLite DATABASE_URL, but pytest-django imports this settings module
# before the project conftest runs, so that env override can lose the race and
# DATABASES would get built against Postgres. Detecting pytest here pins SQLite
# regardless of import order — `pytest` is only in sys.modules during test runs
# (never under gunicorn/runserver in production).
if "pytest" in sys.modules:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": ":memory:",
        }
    }
else:
    _DATABASE_URL = config("DATABASE_URL", default="sqlite:///db.sqlite3")
    DATABASES = {
        "default": dj_database_url.config(
            default=_DATABASE_URL,
            conn_max_age=600,
            # Persistent connections (conn_max_age > 0) are cheap, but Supabase's
            # pooler closes idle server-side connections before our 10-min TTL
            # elapses. Without a health check Django reuses the now-dead socket and
            # psycopg raises "server closed the connection unexpectedly" on the next
            # request (classic symptom: a tab left open for days, then reloaded).
            # CONN_HEALTH_CHECKS makes Django validate the connection at the start of
            # each request and transparently reconnect if it's dead. Django 4.1+.
            conn_health_checks=True,
            ssl_require=_DATABASE_URL.startswith("postgres") and not DEBUG,
        )
    }

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_STORAGE = "whitenoise.storage.CompressedManifestStaticFilesStorage"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

CORS_ALLOWED_ORIGINS = config(
    "CORS_ALLOWED_ORIGINS",
    default="http://localhost:3000",
    cast=Csv(),
)
CORS_ALLOW_CREDENTIALS = True

# Allow the custom client-attribution header (web/mobile) through CORS preflight.
# Without this, browser requests carrying `X-Continuity-Client` would be blocked
# cross-origin. See core/services/interactions.py + docs/admin-metrics/INTERACTIONS.md.
from corsheaders.defaults import default_headers as _cors_default_headers

CORS_ALLOW_HEADERS = (*_cors_default_headers, "x-continuity-client")

CSRF_TRUSTED_ORIGINS = [o for o in CORS_ALLOWED_ORIGINS if o.startswith("http")]

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "ratelimit",
    }
}

GRAPHQL_RATE_LIMIT_USER = config("GRAPHQL_RATE_LIMIT_USER", default="120/m")
GRAPHQL_RATE_LIMIT_IP = config("GRAPHQL_RATE_LIMIT_IP", default="300/m")

# `restoreBackup` receives the whole backup as one GraphQL variable. Django's
# 2.5 MB default fits ~2x a heavy account (≈1 MB); 10 MB leaves room.
DATA_UPLOAD_MAX_MEMORY_SIZE = config("DATA_UPLOAD_MAX_MEMORY_SIZE", default=10 * 1024 * 1024, cast=int)

# MCP connector (/mcp/) — protects our infra (Postgres/compute), not an AI bill,
# since the model runs on the user's Claude. See docs/mcp-connector/PLAN.md §2.
MCP_RATE_LIMIT_USER = config("MCP_RATE_LIMIT_USER", default="120/m")
MCP_RATE_LIMIT_IP = config("MCP_RATE_LIMIT_IP", default="300/m")
# Changes made through a personal write key (`cty_…`, Studio). Stricter than
# the plan limit: a leaked key can't rewrite an account in a minute.
MCP_KEY_WRITE_RATE = config("MCP_KEY_WRITE_RATE", default="60/h")
# Per-plan user rate for the connector (higher plans = more throughput).
# Unknown plans fall back to MCP_RATE_LIMIT_USER.
MCP_RATE_LIMIT_BY_PLAN = {
    "free": config("MCP_RATE_LIMIT_FREE", default="30/m"),
    "pro": config("MCP_RATE_LIMIT_PRO", default="120/m"),
    "studio": config("MCP_RATE_LIMIT_STUDIO", default="300/m"),
    "admin": config("MCP_RATE_LIMIT_ADMIN", default="600/m"),
}

# MCP OAuth 2.1 (Fase 1). The consent page lives in the frontend; access tokens
# are JWTs signed with our own key (sub = Supabase UUID). See PLAN.md §4.2.
FRONTEND_BASE_URL = config("FRONTEND_BASE_URL", default=GOOGLE_OAUTH_FRONTEND_BASE_URL)
MCP_OAUTH_SIGNING_KEY = config("MCP_OAUTH_SIGNING_KEY", default=SECRET_KEY)
MCP_OAUTH_ACCESS_TTL = config("MCP_OAUTH_ACCESS_TTL", default=3600, cast=int)
MCP_OAUTH_REFRESH_TTL = config(
    "MCP_OAUTH_REFRESH_TTL", default=60 * 60 * 24 * 30, cast=int
)
MCP_OAUTH_CODE_TTL = config("MCP_OAUTH_CODE_TTL", default=300, cast=int)

# AI assistant
ANTHROPIC_API_KEY = config("ANTHROPIC_API_KEY", default="")
ASSISTANT_MODEL_FAST = config(
    "ASSISTANT_MODEL_FAST", default="claude-haiku-4-5-20251001"
)
ASSISTANT_MODEL_DEEP = config(
    "ASSISTANT_MODEL_DEEP", default="claude-sonnet-4-6"
)
# Only the `llm` tier (studio/admin — see core/assistant/tiers.py) ever
# reaches the model, so there is one ceiling, not one per tier.
#
# 16384, not 8192: a turn that writes project notes carries the note BODIES
# in its tool_use blocks, and a handful of detailed notes is thousands of
# output tokens before the model has said anything. Truncation there is the
# expensive kind — the calls can't run, so the work silently doesn't happen.
ASSISTANT_MAX_TOKENS_OUT = config("ASSISTANT_MAX_TOKENS_OUT", default=16384, cast=int)
# Model round-trips allowed per user turn. Generous on purpose: running out
# is no longer an error — `run_turn_iter` spends one more call without tools
# so the model can close the turn and say what it managed to do.
ASSISTANT_MAX_TOOL_ITERATIONS = config(
    "ASSISTANT_MAX_TOOL_ITERATIONS", default=32, cast=int
)
# Conversational TURNS of history replayed to the model (a turn is one user
# message plus everything the assistant did in response, tool rows included).
# Counting DB rows instead — the old behaviour — meant two tool-heavy turns
# pushed the user's original instruction out of the window.
ASSISTANT_MAX_HISTORY_TURNS = config(
    "ASSISTANT_MAX_HISTORY_TURNS", default=8, cast=int
)
# Hard ceiling on rows pulled from the DB before turn-grouping, so a
# pathological conversation can't load unboundedly.
ASSISTANT_MAX_HISTORY_ROWS = config(
    "ASSISTANT_MAX_HISTORY_ROWS", default=120, cast=int
)
ASSISTANT_MAX_INPUT_CHARS = config(
    "ASSISTANT_MAX_INPUT_CHARS", default=4000, cast=int
)
ASSISTANT_RATE_LIMIT_USER = config(
    "ASSISTANT_RATE_LIMIT_USER", default="30/m"
)
ASSISTANT_RATE_LIMIT_BURST = config(
    "ASSISTANT_RATE_LIMIT_BURST", default="5/10s"
)
ASSISTANT_RATE_LIMIT_IP = config("ASSISTANT_RATE_LIMIT_IP", default="60/m")

# ---------------------------------------------------------------------------
# Billing — every channel (web, App Store, Google Play) goes through RevenueCat.
# Stripe is NOT an issuer here; it is only the card processor underneath Web
# Billing, which is why a card fee appears below and nothing else Stripe does.
# Model: docs/integracion-pagos-web-y-movil.md
# Migration in progress: docs/pagos-unificados/PLAN.md
# ---------------------------------------------------------------------------
# Shared secret echoed by RevenueCat in the Authorization header of every
# webhook delivery. Empty = the endpoint rejects everything, which is the
# right default: an unauthenticated billing webhook is worse than none.
REVENUECAT_WEBHOOK_AUTH = config("REVENUECAT_WEBHOOK_AUTH", default="")
# Product identifiers as created in App Store Connect, Play Console and
# RevenueCat Web Billing. Use the SAME id on all three for a given plan+period.
STORE_PRODUCT_PRO_MONTHLY = config("STORE_PRODUCT_PRO_MONTHLY", default="")
STORE_PRODUCT_PRO_ANNUAL = config("STORE_PRODUCT_PRO_ANNUAL", default="")
STORE_PRODUCT_STUDIO_MONTHLY = config("STORE_PRODUCT_STUDIO_MONTHLY", default="")
STORE_PRODUCT_STUDIO_ANNUAL = config("STORE_PRODUCT_STUDIO_ANNUAL", default="")
# Gross price in cents — ONE value per product, shared by every channel. That
# is what makes price parity structural: charging differently per channel is
# not something you can do by forgetting to set a variable.
#
# Los defaults son los precios REALES fijados en App Store Connect. Apple manda
# porque es el único canal que no deja elegir el número: vende en puntos de
# precio de un catálogo fijo. Web Billing sí puede igualar a Apple; al revés no.
PRICE_PRO_MONTHLY_AMOUNT_CENTS = config(
    "PRICE_PRO_MONTHLY_AMOUNT_CENTS", default=899, cast=int
)
PRICE_PRO_ANNUAL_AMOUNT_CENTS = config(
    "PRICE_PRO_ANNUAL_AMOUNT_CENTS", default=8999, cast=int
)
PRICE_STUDIO_MONTHLY_AMOUNT_CENTS = config(
    "PRICE_STUDIO_MONTHLY_AMOUNT_CENTS", default=1499, cast=int
)
PRICE_STUDIO_ANNUAL_AMOUNT_CENTS = config(
    "PRICE_STUDIO_ANNUAL_AMOUNT_CENTS", default=14999, cast=int
)
BILLING_CURRENCY = config("BILLING_CURRENCY", default="usd")
# Commission the stores keep. 0.15 while under $1M/year (Apple Small Business
# Program — requires enrolling; Google Play applies it automatically).
STORE_COMMISSION_RATE = config("STORE_COMMISSION_RATE", default=0.15, cast=float)
# Web-channel fees, used only to estimate net revenue in the admin dashboard.
# RevenueCat is free below $2,500 monthly tracked revenue, so on a small
# account this overstates the cost — the safe direction to be wrong in.
CARD_FEE_PERCENT = config("CARD_FEE_PERCENT", default=0.029, cast=float)
CARD_FEE_FIXED_CENTS = config("CARD_FEE_FIXED_CENTS", default=30, cast=int)
REVENUECAT_FEE_PERCENT = config("REVENUECAT_FEE_PERCENT", default=0.01, cast=float)
# Whether this deployment acts on sandbox purchases. RevenueCat delivers
# sandbox and production events to the same endpoint, so this flag is the only
# thing separating them: off (production) records test events without applying
# them, on (local/staging) processes them normally. Also shows the "sandbox"
# badge in the admin panel.
BILLING_TEST_MODE = config("BILLING_TEST_MODE", default=False, cast=bool)
# Accounts whose sandbox purchases are applied even with BILLING_TEST_MODE off
# (comma-separated user uuids). For the App Review account: Apple's reviewer
# buys in sandbox against production, and a purchase that leaves the plan
# unchanged gets the app rejected. Keep it to accounts we own.
BILLING_SANDBOX_USER_IDS = config(
    "BILLING_SANDBOX_USER_IDS",
    default="",
    cast=lambda v: [s.strip().lower() for s in v.split(",") if s.strip()],
)
# Where billing redirects send the user back.
BILLING_FRONTEND_BASE_URL = config(
    "BILLING_FRONTEND_BASE_URL", default="http://localhost:3000"
)
