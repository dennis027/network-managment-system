"""DEN NMS settings. All environment-specific values come from environment variables."""
from datetime import timedelta
from pathlib import Path
import os
import sys

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def env(name, default=None, required=False):
    value = os.environ.get(name, default)
    if required and not value:
        raise ImproperlyConfigured(f"Environment variable {name} is required")
    return value


def env_bool(name, default=False):
    return str(os.environ.get(name, str(default))).lower() in {"1", "true", "yes", "on"}


def env_int(name, default):
    return int(os.environ.get(name, default))


def env_list(name, default=""):
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


DEBUG = env_bool("DJANGO_DEBUG", False)
TESTING = env_bool("DJANGO_TESTING", False) or "pytest" in sys.modules

SECRET_KEY = env("DJANGO_SECRET_KEY", "insecure-dev-only-key" if (DEBUG or TESTING) else None, required=True)
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")
# The public URL users reach the dashboard on is always an allowed host / trusted origin, so hosted
# deployments (Render) only need PUBLIC_BASE_URL.
if os.environ.get("PUBLIC_BASE_URL"):
    from urllib.parse import urlsplit as _urlsplit

    _public = _urlsplit(os.environ["PUBLIC_BASE_URL"])
    if _public.hostname and _public.hostname not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(_public.hostname)
    if _public.scheme and _public.netloc and f"{_public.scheme}://{_public.netloc}" not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(f"{_public.scheme}://{_public.netloc}")
if os.environ.get("RENDER_EXTERNAL_HOSTNAME"):  # set by Render on web services (the API's own host)
    ALLOWED_HOSTS.append(os.environ["RENDER_EXTERNAL_HOSTNAME"])
# Reverse proxies in front of Django that append to X-Forwarded-For (1 on Render, where Daphne runs
# without --proxy-headers). 0 = use REMOTE_ADDR as is (compose: nginx sets X-Real-IP).
TRUSTED_PROXY_HOPS = env_int("TRUSTED_PROXY_HOPS", 0)

INSTALLED_APPS = [
    "daphne",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework_simplejwt.token_blacklist",
    "django_filters",
    "drf_spectacular",
    "channels",
    "corsheaders",
    "apps.core",
    "apps.accounts",
    "apps.organizations",
    "apps.audit",
    "apps.devices",
    "apps.monitoring",
    "apps.discovery",
    "apps.network",
    "apps.configs",
    "apps.checks",
    "apps.flows",
    "apps.alerts",
    "apps.reports",
    "apps.billing",
    "apps.designer",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "apps.core.proxy.TrustedProxyMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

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
            ]
        },
    }
]

# --- Cross-origin SPA (e.g. GitHub Pages) -------------------------------------------------------
# Only needed when the dashboard is served from another origin than the API. Auth is a Bearer token,
# never cookies, so credentials stay off. The same origins may open the live WebSocket.
CORS_ALLOWED_ORIGINS = [o.rstrip("/") for o in env_list("CORS_ALLOWED_ORIGINS")]
CORS_URLS_REGEX = r"^/api/.*$"
CORS_ALLOW_CREDENTIALS = False
CORS_EXPOSE_HEADERS = ["Content-Disposition"]
from corsheaders.defaults import default_headers as _cors_default_headers  # noqa: E402

CORS_ALLOW_HEADERS = (*_cors_default_headers, "x-organization-id")

# --- Database -----------------------------------------------------------------------------------
if env("DATABASE_URL"):
    # Hosted Postgres (e.g. Neon on Render). Query parameters such as sslmode / channel_binding are
    # passed straight through to libpq.
    from urllib.parse import parse_qsl, unquote, urlsplit

    _db = urlsplit(env("DATABASE_URL"))
    _pooled = env_bool("POSTGRES_POOLED", "-pooler." in (_db.hostname or ""))
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "HOST": _db.hostname,
            "PORT": str(_db.port or 5432),
            "NAME": unquote(_db.path.lstrip("/")),
            "USER": unquote(_db.username or ""),
            "PASSWORD": unquote(_db.password or ""),
            "OPTIONS": dict(parse_qsl(_db.query)),
            "CONN_MAX_AGE": env_int("POSTGRES_CONN_MAX_AGE", 60),
            "CONN_HEALTH_CHECKS": True,
            # PgBouncer in transaction mode cannot hold named cursors across transactions.
            "DISABLE_SERVER_SIDE_CURSORS": _pooled,
        }
    }
elif env("POSTGRES_HOST"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "HOST": env("POSTGRES_HOST"),
            "PORT": env("POSTGRES_PORT", "5432"),
            "NAME": env("POSTGRES_DB", "den_nms"),
            "USER": env("POSTGRES_USER", "den_nms"),
            "PASSWORD": env("POSTGRES_PASSWORD", required=True),
            "CONN_MAX_AGE": env_int("POSTGRES_CONN_MAX_AGE", 60),
            "CONN_HEALTH_CHECKS": True,
        }
    }
elif os.environ.get("RENDER"):  # Render sets RENDER=true; never fall back to a throwaway SQLite file there
    raise ImproperlyConfigured("DATABASE_URL is required on Render (the Neon connection string)")
else:  # local development / unit tests only
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUTH_USER_MODEL = "accounts.User"

# --- Passwords: Argon2 first ---------------------------------------------------------------------
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]
if TESTING:
    PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]  # speed; never in prod

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 12}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# --- Redis / cache / channels / celery -----------------------------------------------------------
REDIS_URL = env("REDIS_URL")
REDIS_CACHE_URL = env("REDIS_CACHE_URL", REDIS_URL)

if REDIS_CACHE_URL and not TESTING:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": REDIS_CACHE_URL}}
else:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}

if REDIS_URL and not TESTING:
    CHANNEL_LAYERS = {
        "default": {
            "BACKEND": "channels_redis.core.RedisChannelLayer",
            "CONFIG": {"hosts": [REDIS_URL], "capacity": 1000, "expiry": 30},
        }
    }
else:
    CHANNEL_LAYERS = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}

CELERY_BROKER_URL = REDIS_URL or "memory://"
CELERY_RESULT_BACKEND = None
CELERY_TASK_IGNORE_RESULT = True
CELERY_TASK_ALWAYS_EAGER = TESTING or not REDIS_URL
CELERY_TASK_ACKS_LATE = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TASK_DEFAULT_QUEUE = "default"
CELERY_TASK_ROUTES = {
    "monitoring.poll_icmp_batch": {"queue": "icmp"},
    "monitoring.poll_snmp": {"queue": "snmp"},
    "monitoring.poll_routeros": {"queue": "routeros"},
    "configs.backup_device": {"queue": "configs"},
    "checks.run_check": {"queue": "checks"},
    "discovery.run_job": {"queue": "discovery"},
    "alerts.deliver": {"queue": "notify"},
    "alerts.evaluate": {"queue": "default"},
    "reports.generate": {"queue": "maintenance"},
    "reports.run_schedules": {"queue": "maintenance"},
    "monitoring.rollup_hourly": {"queue": "maintenance"},
    "monitoring.enforce_retention": {"queue": "maintenance"},
}
CELERY_BEAT_SCHEDULE = {
    "dispatch-due-polls": {"task": "monitoring.dispatch_due_polls", "schedule": 10.0},
    "worker-heartbeat": {"task": "monitoring.heartbeat_all", "schedule": 30.0},
    "rollup-hourly": {"task": "monitoring.rollup_hourly", "schedule": 300.0},
    "enforce-retention": {"task": "monitoring.enforce_retention", "schedule": 3600.0},
    "dispatch-service-checks": {"task": "checks.dispatch", "schedule": 15.0},
    "check-retention": {"task": "checks.enforce_retention", "schedule": 3600.0},
    "flow-retention": {"task": "flows.enforce_retention", "schedule": 3600.0},
    "alerts-evaluate": {"task": "alerts.evaluate", "schedule": 60.0},
    "report-schedules": {"task": "reports.run_schedules", "schedule": 300.0},
}

# --- DRF / JWT / OpenAPI -------------------------------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework_simplejwt.authentication.JWTAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.LimitOffsetPagination",
    "PAGE_SIZE": 50,
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": env("THROTTLE_ANON", "60/min"),
        "user": env("THROTTLE_USER", "600/min"),
        "login": env("THROTTLE_LOGIN", "10/min"),
        "poll_now": env("THROTTLE_POLL_NOW", "30/min"),
    },
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=env_int("JWT_ACCESS_MINUTES", 15)),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=env_int("JWT_REFRESH_DAYS", 7)),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "SIGNING_KEY": env("JWT_SIGNING_KEY", SECRET_KEY),
    "UPDATE_LAST_LOGIN": True,
}

SPECTACULAR_SETTINGS = {
    "TITLE": "DEN NMS API",
    "DESCRIPTION": "Network monitoring & management platform. Send `X-Organization-ID` to select a tenant.",
    "VERSION": "0.2.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
}

# --- Security headers ----------------------------------------------------------------------------
SECURE_COOKIES = env_bool("SECURE_COOKIES", not DEBUG)
SESSION_COOKIE_SECURE = SECURE_COOKIES
CSRF_COOKIE_SECURE = SECURE_COOKIES
SESSION_COOKIE_HTTPONLY = True
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_HSTS_SECONDS = env_int("SECURE_HSTS_SECONDS", 0)
DATA_UPLOAD_MAX_MEMORY_SIZE = 2 * 1024 * 1024

# --- Application settings ------------------------------------------------------------------------
# Comma-separated Fernet keys; the first encrypts, all decrypt (key rotation).
FIELD_ENCRYPTION_KEYS = env_list("FIELD_ENCRYPTION_KEYS")
if not FIELD_ENCRYPTION_KEYS:
    if DEBUG or TESTING:
        FIELD_ENCRYPTION_KEYS = ["0Wt5x2fM0q1hQZ3gJ8Kp1Zf2b3nq9Yc6c1hJr8k2a0Q="]
    else:
        raise ImproperlyConfigured("FIELD_ENCRYPTION_KEYS is required")

# Networks no tenant may ever monitor or scan (SSRF guard). Defaults cover loopback, link-local
# (incl. cloud metadata 169.254.169.254), multicast, "this network", and reserved space. Add the
# platform's own Docker networks via MONITORING_DENY_CIDRS in deployment.
MONITORING_DENY_CIDRS = [
    "0.0.0.0/8", "127.0.0.0/8", "169.254.0.0/16", "224.0.0.0/4", "240.0.0.0/4", "255.255.255.255/32",
    "::/128", "::1/128", "fe80::/10", "ff00::/8",
] + env_list("MONITORING_DENY_CIDRS")
DISCOVERY_MAX_HOSTS = env_int("DISCOVERY_MAX_HOSTS", 1024)
MIN_POLL_INTERVALS = {"icmp": 10, "snmp": 30, "routeros": 30, "config": 3600}
ICMP_PING_COUNT = env_int("ICMP_PING_COUNT", 3)
ICMP_TIMEOUT = float(env("ICMP_TIMEOUT", "1.5"))
ICMP_PRIVILEGED = env_bool("ICMP_PRIVILEGED", False)
ICMP_BATCH_SIZE = env_int("ICMP_BATCH_SIZE", 50)
SNMP_TIMEOUT = float(env("SNMP_TIMEOUT", "2"))
SNMP_RETRIES = env_int("SNMP_RETRIES", 1)
SNMP_MAX_REPETITIONS = env_int("SNMP_MAX_REPETITIONS", 25)
ROUTEROS_TIMEOUT = float(env("ROUTEROS_TIMEOUT", "8"))
POLL_DISPATCH_LIMIT = env_int("POLL_DISPATCH_LIMIT", 2000)
POLL_MAX_BACKOFF_SECONDS = env_int("POLL_MAX_BACKOFF_SECONDS", 600)
METRIC_RAW_RETENTION_DAYS = env_int("METRIC_RAW_RETENTION_DAYS", 7)
METRIC_ROLLUP_RETENTION_DAYS = env_int("METRIC_ROLLUP_RETENTION_DAYS", 400)
EVENT_RETENTION_DAYS = env_int("EVENT_RETENTION_DAYS", 180)
WS_TICKET_TTL = 30
ALLOW_SELF_REGISTRATION = env_bool("ALLOW_SELF_REGISTRATION", True)
DEFAULT_PLAN = env("DEFAULT_PLAN", "free")
PUBLIC_BASE_URL = env("PUBLIC_BASE_URL", "http://localhost:8090")
EMAIL_BACKEND = env("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")
EMAIL_HOST = env("EMAIL_HOST", "")
EMAIL_PORT = env_int("EMAIL_PORT", 587)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", "DEN NMS <noreply@localhost>")
OUTBOUND_ALLOW_HTTP = env_bool("OUTBOUND_ALLOW_HTTP", False)
OUTBOUND_ALLOW_CIDRS = env_list("OUTBOUND_ALLOW_CIDRS")

# --- Logging (secrets are redacted by a filter on every handler) ---------------------------------
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"redact": {"()": "apps.core.logging.RedactSecretsFilter"}},
    "formatters": {
        "plain": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "plain", "filters": ["redact"]},
    },
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", "INFO")},
    "loggers": {
        # librouteros logs every API word (including the /login password) at DEBUG. Never enable it.
        "librouteros": {"level": "WARNING"},
        "pysnmp": {"level": "WARNING"},
        "django.db.backends": {"level": "WARNING"},
    },
}
