"""Settings for the TrustGrid coordinator."""

import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

# Load the project-root .env file without overriding explicitly supplied
# environment variables (for example, from CI, Docker, or the deployment host).
load_dotenv(BASE_DIR.parent / ".env", override=False)


# --------------------------------------------------
# SECURITY
# --------------------------------------------------

TRUSTGRID_ENV = os.getenv("TRUSTGRID_ENV", "development").strip().lower()

if TRUSTGRID_ENV not in {"development", "production"}:
    raise ImproperlyConfigured("TRUSTGRID_ENV must be development or production.")

IS_PRODUCTION = TRUSTGRID_ENV == "production"

SECRET_KEY = os.getenv("TRUSTGRID_SECRET_KEY")

if not SECRET_KEY:
    if IS_PRODUCTION:
        raise ImproperlyConfigured("TRUSTGRID_SECRET_KEY must be configured in production.")

    SECRET_KEY = "dev-only-change-this-trustgrid-secret-key"

DEBUG = os.getenv(
    "TRUSTGRID_DEBUG",
    "false" if IS_PRODUCTION else "true",
).strip().lower() in {"1", "true", "yes"}

if IS_PRODUCTION and DEBUG:
    raise ImproperlyConfigured("TRUSTGRID_DEBUG must be false in production.")

ALLOWED_HOSTS = [
    host.strip()
    for host in os.getenv(
        "TRUSTGRID_ALLOWED_HOSTS",
        "127.0.0.1,localhost" if not IS_PRODUCTION else "",
    ).split(",")
    if host.strip()
]

if IS_PRODUCTION and not ALLOWED_HOSTS:
    raise ImproperlyConfigured("TRUSTGRID_ALLOWED_HOSTS must be configured in production.")


# --------------------------------------------------
# INSTALLED APPLICATIONS
# --------------------------------------------------

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "accounts.apps.AccountsConfig",
    "jobs.apps.JobsConfig",
    "scheduler.apps.SchedulerConfig",
    "validation.apps.ValidationConfig",
    "reputation.apps.ReputationConfig",
    "ledger.apps.LedgerConfig",
    "telemetry.apps.TelemetryConfig",
    "dashboard.apps.DashboardConfig",
    "fraud.apps.FraudConfig",
]


# --------------------------------------------------
# MIDDLEWARE
# --------------------------------------------------

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]


# --------------------------------------------------
# HTTPS AND COOKIE SECURITY
# --------------------------------------------------

if IS_PRODUCTION:
    SECURE_SSL_REDIRECT = True

    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True

    SECURE_CONTENT_TYPE_NOSNIFF = True
    SECURE_REFERRER_POLICY = "same-origin"
    X_FRAME_OPTIONS = "DENY"

    SECURE_HSTS_SECONDS = int(os.getenv("TRUSTGRID_HSTS_SECONDS", "0"))

    SECURE_HSTS_INCLUDE_SUBDOMAINS = os.getenv(
        "TRUSTGRID_HSTS_INCLUDE_SUBDOMAINS", "false"
    ).lower() in {"1", "true", "yes"}

    SECURE_HSTS_PRELOAD = False

    SECURE_PROXY_SSL_HEADER = (
        ("HTTP_X_FORWARDED_PROTO", "https")
        if os.getenv("TRUSTGRID_TRUST_PROXY", "false").lower() in {"1", "true", "yes"}
        else None
    )


# --------------------------------------------------
# URL CONFIGURATION
# --------------------------------------------------

ROOT_URLCONF = "config.urls"


# --------------------------------------------------
# TEMPLATES
# --------------------------------------------------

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


# --------------------------------------------------
# APPLICATION SERVERS
# --------------------------------------------------

WSGI_APPLICATION = "config.wsgi.application"

ASGI_APPLICATION = "config.asgi.application"


# --------------------------------------------------
# DATABASE CONFIGURATION
# --------------------------------------------------

TRUSTGRID_DB_PASSWORD = os.getenv("TRUSTGRID_DB_PASSWORD")

if not TRUSTGRID_DB_PASSWORD:
    if IS_PRODUCTION:
        raise ImproperlyConfigured("TRUSTGRID_DB_PASSWORD must be configured in production.")

    TRUSTGRID_DB_PASSWORD = "trustgrid_dev_password"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.getenv("TRUSTGRID_DB_NAME", "trustgrid"),
        "USER": os.getenv("TRUSTGRID_DB_USER", "trustgrid"),
        "PASSWORD": TRUSTGRID_DB_PASSWORD,
        "HOST": os.getenv("TRUSTGRID_DB_HOST", "127.0.0.1"),
        "PORT": os.getenv("TRUSTGRID_DB_PORT", "15432"),
        "CONN_MAX_AGE": 0,
    }
}


# --------------------------------------------------
# CACHE CONFIGURATION
# --------------------------------------------------

TRUSTGRID_CACHE_URL = os.getenv("TRUSTGRID_CACHE_URL", "").strip()

if IS_PRODUCTION and not TRUSTGRID_CACHE_URL:
    raise ImproperlyConfigured(
        "TRUSTGRID_CACHE_URL must point to a shared Redis instance in production."
    )

if TRUSTGRID_CACHE_URL:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": TRUSTGRID_CACHE_URL,
            "KEY_PREFIX": "trustgrid",
            "TIMEOUT": 300,
        }
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "trustgrid-development-cache",
            "KEY_PREFIX": "trustgrid",
            "TIMEOUT": 300,
        }
    }


# --------------------------------------------------
# REST FRAMEWORK AND RATE LIMITING
# --------------------------------------------------

REST_FRAMEWORK = {
    "DEFAULT_THROTTLE_CLASSES": [
        "accounts.throttling.TrustGridScopedRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "worker_heartbeat": os.getenv("TRUSTGRID_RATE_WORKER_HEARTBEAT", "60/min"),
        "worker_lease": os.getenv("TRUSTGRID_RATE_WORKER_LEASE", "30/min"),
        "worker_submit": os.getenv("TRUSTGRID_RATE_WORKER_SUBMIT", "60/min"),
        "admin_register": os.getenv("TRUSTGRID_RATE_ADMIN_REGISTER", "10/hour"),
        "admin_job_create": os.getenv("TRUSTGRID_RATE_ADMIN_JOB_CREATE", "30/hour"),
        "fraud_read": os.getenv("TRUSTGRID_RATE_FRAUD_READ", "60/min"),
        "fraud_review": os.getenv("TRUSTGRID_RATE_FRAUD_REVIEW", "20/hour"),
    },
}


# --------------------------------------------------
# AUTHENTICATION
# --------------------------------------------------

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": ("django.contrib.auth.password_validation.UserAttributeSimilarityValidator"),
    },
    {
        "NAME": ("django.contrib.auth.password_validation.MinimumLengthValidator"),
    },
    {
        "NAME": ("django.contrib.auth.password_validation.CommonPasswordValidator"),
    },
    {
        "NAME": ("django.contrib.auth.password_validation.NumericPasswordValidator"),
    },
]


# --------------------------------------------------
# INTERNATIONALIZATION
# --------------------------------------------------

LANGUAGE_CODE = "en-us"

TIME_ZONE = "UTC"

USE_I18N = True

USE_TZ = True


# --------------------------------------------------
# STATIC FILES
# --------------------------------------------------

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"


# --------------------------------------------------
# DEFAULT PRIMARY KEY
# --------------------------------------------------

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"


# --------------------------------------------------
# TRUSTGRID SETTINGS
# --------------------------------------------------

TRUSTGRID_LEASE_SECONDS = 60

TRUSTGRID_EXPIRY_BATCH_SIZE = 100

TRUSTGRID_TASK_REWARD_CREDITS = 10

TRUSTGRID_WORKER_STALE_SECONDS = 60

TRUSTGRID_MAX_TASK_ATTEMPTS = 5
