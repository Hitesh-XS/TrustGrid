import os
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
COORDINATOR_DIR = PROJECT_ROOT / "coordinator"

BASE_PRODUCTION_ENV = {
    "TRUSTGRID_ENV": "production",
    "TRUSTGRID_SECRET_KEY": "test-production-secret-key",
    "TRUSTGRID_DEBUG": "false",
    "TRUSTGRID_ALLOWED_HOSTS": "trustgrid.example.com",
    "TRUSTGRID_DB_PASSWORD": "test-database-password",
    "TRUSTGRID_CACHE_URL": "redis://127.0.0.1:16379/1",
}


def load_production_settings(overrides=None, code=None):
    env = os.environ.copy()
    env.update(BASE_PRODUCTION_ENV)

    if overrides:
        env.update(overrides)

    script = code or "import config.settings"

    return subprocess.run(
        [sys.executable, "-c", script],
        cwd=COORDINATOR_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    ("variable", "expected_message"),
    [
        ("TRUSTGRID_SECRET_KEY", "TRUSTGRID_SECRET_KEY must be configured"),
        ("TRUSTGRID_DB_PASSWORD", "TRUSTGRID_DB_PASSWORD must be configured"),
        ("TRUSTGRID_ALLOWED_HOSTS", "TRUSTGRID_ALLOWED_HOSTS must be configured"),
        ("TRUSTGRID_CACHE_URL", "TRUSTGRID_CACHE_URL must point to a shared Redis"),
    ],
)
def test_production_requires_critical_configuration(variable, expected_message):
    result = load_production_settings({variable: ""})

    assert result.returncode != 0
    assert expected_message in result.stderr


def test_production_rejects_debug_mode():
    result = load_production_settings({"TRUSTGRID_DEBUG": "true"})

    assert result.returncode != 0
    assert "TRUSTGRID_DEBUG must be false in production" in result.stderr


def test_rejects_unsupported_environment():
    result = load_production_settings({"TRUSTGRID_ENV": "testing"})

    assert result.returncode != 0
    assert "TRUSTGRID_ENV must be development or production" in result.stderr


def test_production_enables_security_settings():
    code = """
import config.settings as settings

assert settings.IS_PRODUCTION is True
assert settings.DEBUG is False
assert settings.SECURE_SSL_REDIRECT is True
assert settings.SESSION_COOKIE_SECURE is True
assert settings.CSRF_COOKIE_SECURE is True
assert settings.SECURE_CONTENT_TYPE_NOSNIFF is True
assert settings.SECURE_REFERRER_POLICY == "same-origin"
assert settings.X_FRAME_OPTIONS == "DENY"
assert settings.SECURE_HSTS_SECONDS == 0
assert settings.SECURE_PROXY_SSL_HEADER is None
"""

    result = load_production_settings(code=code)

    assert result.returncode == 0, result.stderr


def test_production_trusts_proxy_only_when_explicitly_enabled():
    code = """
import config.settings as settings

assert settings.SECURE_PROXY_SSL_HEADER == (
    "HTTP_X_FORWARDED_PROTO",
    "https",
)
"""

    result = load_production_settings(
        {"TRUSTGRID_TRUST_PROXY": "true"},
        code=code,
    )

    assert result.returncode == 0, result.stderr
