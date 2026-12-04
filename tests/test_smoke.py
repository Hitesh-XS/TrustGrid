"""Phase 0 smoke tests for the coordinator skeleton."""

import pytest
from django.apps import apps
from django.db import connection


def test_expected_coordinator_apps_are_registered() -> None:
    """
    Verify that all eight TrustGrid applications
    are registered correctly in Django.
    """

    expected_apps = {
        "accounts",
        "jobs",
        "scheduler",
        "validation",
        "reputation",
        "ledger",
        "telemetry",
        "dashboard",
    }

    installed_app_names = {
        app_config.label
        for app_config in apps.get_app_configs()
    }

    assert expected_apps.issubset(installed_app_names)


@pytest.mark.django_db
def test_postgresql_database_connection() -> None:
    """
    Verify that Django can communicate with PostgreSQL.
    """

    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")

        result = cursor.fetchone()

    assert result == (1,)