"""Settings are evaluated at import time, so each case runs in a fresh interpreter."""

import json
import os
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[3]


def load_settings(**env) -> subprocess.CompletedProcess:
    # Start from a clean slate so the developer's own environment cannot change the outcome.
    clean = {k: v for k, v in os.environ.items() if k not in {"DEBUG", "SECRET_KEY"}}
    # PRINT_SETTING names a setting to print once loaded (read by this script, not by the settings).
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "import os, config.settings as s; n = os.environ.get('PRINT_SETTING'); "
            "n and print(repr(getattr(s, n)))",
        ],
        cwd=BACKEND,
        env={**clean, "DATABASE_URL": "sqlite:////tmp/unused.db", **env},
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_production_refuses_the_development_secret_key():
    result = load_settings(DEBUG="false", SECRET_KEY="insecure-dev-key-change-me")
    assert result.returncode != 0
    assert "development placeholder" in result.stderr


def test_production_requires_a_secret_key():
    result = load_settings(DEBUG="false")
    assert result.returncode != 0
    assert "SECRET_KEY" in result.stderr


def test_production_accepts_a_real_secret_key():
    assert load_settings(DEBUG="false", SECRET_KEY="a-long-random-value-0123456789").returncode == 0


def test_development_may_use_the_placeholder():
    assert load_settings(DEBUG="true").returncode == 0


def production(**env) -> subprocess.CompletedProcess:
    return load_settings(DEBUG="false", SECRET_KEY="a-long-random-value-0123456789", **env)


def test_production_refuses_a_multi_tenant_microsoft_sign_in():
    """`common` lets any Entra tenant's accounts in, and sign-in trusts the claims it sends."""
    for alias in ("common", "organizations", "consumers", "Common", " organizations "):
        result = production(MS_TENANT_ID=alias)
        assert result.returncode != 0, alias
        assert "MS_TENANT_ID" in result.stderr
        assert "ImproperlyConfigured" in result.stderr


def test_production_accepts_one_tenant_or_none():
    # Blank: Microsoft sign-in is simply off (the Cloud Run image is smoke-tested like this).
    assert production().returncode == 0
    assert production(MS_TENANT_ID="").returncode == 0
    assert production(MS_TENANT_ID="11111111-2222-3333-4444-555555555555").returncode == 0
    assert production(MS_TENANT_ID="e.ntu.edu.sg").returncode == 0


def test_development_may_use_a_multi_tenant_alias():
    assert load_settings(DEBUG="true", MS_TENANT_ID="common").returncode == 0


HOME_TENANT = "d8f2c979-6ca1-41d6-92d5-7b3fd1f5f8c9"


def test_extra_tenants_are_read_as_a_list_of_directory_ids():
    result = production(
        MS_TENANT_ID=HOME_TENANT,
        MS_EXTRA_TENANT_IDS=" 15CE9348-be2a-462b-8fc0-e1765a9b204a , ,"
        "11111111-2222-3333-4444-555555555555",
        PRINT_SETTING="MS_EXTRA_TENANT_IDS",
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == (
        "('15ce9348-be2a-462b-8fc0-e1765a9b204a', '11111111-2222-3333-4444-555555555555')"
    )


def test_extra_tenants_must_be_directory_ids_in_any_mode():
    for debug in ("false", "true"):
        for bad in ("common", "organizations", "e.ntu.edu.sg", "15ce9348"):
            result = load_settings(
                DEBUG=debug,
                SECRET_KEY="a-long-random-value-0123456789",
                MS_TENANT_ID=HOME_TENANT,
                MS_EXTRA_TENANT_IDS=f"15ce9348-be2a-462b-8fc0-e1765a9b204a,{bad}",
            )
            assert result.returncode != 0, (debug, bad)
            assert "MS_EXTRA_TENANT_IDS" in result.stderr


def test_extra_tenants_need_the_home_tenant_to_be_a_directory_id():
    for home in ("", "e.ntu.edu.sg", "common"):
        result = load_settings(
            DEBUG="true",
            MS_TENANT_ID=home,
            MS_EXTRA_TENANT_IDS="15ce9348-be2a-462b-8fc0-e1765a9b204a",
        )
        assert result.returncode != 0, home
        assert "MS_EXTRA_TENANT_IDS needs MS_TENANT_ID" in result.stderr


def test_production_refuses_a_transport_that_does_not_exist_and_says_what_replaced_graph():
    """The Graph transport was removed (15 Dec 2026): a leftover value must stop start-up."""
    for value in ("graph", "Graph", "carrier-pigeon", ""):
        result = production(EMAIL_TRANSPORT=value)
        assert result.returncode != 0, repr(value)
        assert "EMAIL_TRANSPORT" in result.stderr
        assert "ImproperlyConfigured" in result.stderr
    assert "smtp" in production(EMAIL_TRANSPORT="graph").stderr


def test_production_accepts_the_transports_that_exist():
    assert production(EMAIL_TRANSPORT="smtp").returncode == 0
    assert production(EMAIL_TRANSPORT="console").returncode == 0
    assert production().returncode == 0  # unset: the default is console


def test_development_leaves_an_unknown_transport_to_send_time():
    # The outbox then shows the refusal on each message (get_transport), as for any broken setting.
    assert load_settings(DEBUG="true", EMAIL_TRANSPORT="graph").returncode == 0


def read_settings(expression: str, **env) -> subprocess.CompletedProcess:
    """Evaluate `expression` (using `s`, the settings module) in a fresh interpreter, as JSON."""
    clean = {
        k: v
        for k, v in os.environ.items()
        if k not in {"DEBUG", "SECRET_KEY", "SPA_DIST_DIR", "DATABASE_URL"}
        and not k.startswith("DB_")
    }
    return subprocess.run(  # noqa: S603 (the expression is written in this file)
        [
            sys.executable,
            "-c",
            f"import json, config.settings as s; print(json.dumps({expression}))",
        ],
        cwd=BACKEND,
        env={**clean, "DEBUG": "true", "DATABASE_URL": "sqlite:////tmp/unused.db", **env},
        capture_output=True,
        text=True,
        timeout=60,
    )


COMMON = "django.middleware.common.CommonMiddleware"
SPA = "apps.core.spa.SpaMiddleware"


def test_the_spa_is_not_served_unless_asked():
    result = read_settings("[s.SPA_DIST_DIR, s.MIDDLEWARE]")
    assert result.returncode == 0, result.stderr
    directory, middleware = json.loads(result.stdout)
    assert directory == ""
    assert SPA not in middleware


def test_a_blank_spa_dist_dir_means_the_same_as_unset():
    result = read_settings("s.MIDDLEWARE", SPA_DIST_DIR="   ")
    assert result.returncode == 0, result.stderr
    assert SPA not in result.stdout


def test_the_spa_middleware_comes_straight_after_common_middleware():
    result = read_settings("s.MIDDLEWARE", SPA_DIST_DIR="/app/spa")
    assert result.returncode == 0, result.stderr
    middleware = json.loads(result.stdout)
    assert middleware.index(SPA) == middleware.index(COMMON) + 1
    # ...and so before the CSRF check, which a POST to a page must not reach.
    assert middleware.index(SPA) < middleware.index("django.middleware.csrf.CsrfViewMiddleware")


def test_database_url_is_still_how_compose_says_where_the_database_is():
    result = read_settings(
        "s.DATABASES['default']",
        DATABASE_URL="postgres://u:p@db.internal:5432/tracker",
    )
    assert result.returncode == 0, result.stderr
    database = json.loads(result.stdout)
    assert (database["HOST"], database["NAME"], database["USER"]) == (
        "db.internal",
        "tracker",
        "u",
    )
    assert database["CONN_MAX_AGE"] == 60
    assert database["CONN_HEALTH_CHECKS"] is True
    assert database["ATOMIC_REQUESTS"] is True


def test_the_cloud_sql_socket_is_set_with_separate_variables():
    result = read_settings(
        "s.DATABASES['default']",
        DATABASE_URL="",
        DB_HOST="/cloudsql/p:r:i",
        DB_NAME="tracker",
        DB_USER="app",
        DB_PASSWORD="a/b?c#d%",
        DB_CONN_MAX_AGE="30",
    )
    assert result.returncode == 0, result.stderr
    database = json.loads(result.stdout)
    assert database["HOST"] == "/cloudsql/p:r:i"
    assert database["PASSWORD"] == "a/b?c#d%"
    assert database["CONN_MAX_AGE"] == 30
    assert database["CONN_HEALTH_CHECKS"] is True
    assert database["ATOMIC_REQUESTS"] is True


def test_both_ways_of_naming_the_database_stop_start_up():
    result = read_settings(
        "1",
        DATABASE_URL="postgres://u:p@h/db",
        DB_HOST="/cloudsql/p:r:i",
        DB_NAME="tracker",
        DB_USER="app",
    )
    assert result.returncode != 0
    assert "not both" in result.stderr


def test_a_bad_connection_age_stops_start_up():
    result = read_settings("1", DB_CONN_MAX_AGE="soon")
    assert result.returncode != 0
    assert "DB_CONN_MAX_AGE" in result.stderr


POSTGRES_URL = "postgres://u:p@db.internal:5432/tracker"


def test_there_is_no_pool_unless_one_is_asked_for():
    result = read_settings("s.DATABASES['default']", DATABASE_URL=POSTGRES_URL)
    assert result.returncode == 0, result.stderr
    database = json.loads(result.stdout)
    assert "pool" not in database.get("OPTIONS", {})
    assert database["CONN_MAX_AGE"] == 60
    for blank in ("", "0"):
        result = read_settings(
            "s.DATABASES['default']", DATABASE_URL=POSTGRES_URL, DB_POOL_MAX_SIZE=blank
        )
        assert "pool" not in json.loads(result.stdout).get("OPTIONS", {})


def test_a_pool_is_set_by_one_variable_and_ends_persistent_connections():
    result = read_settings(
        "[{k: v for k, v in s.DATABASES['default']['OPTIONS']['pool'].items() if k != 'check'},"
        " s.DATABASES['default']['OPTIONS']['pool']['check'].__name__,"
        " s.DATABASES['default']['CONN_MAX_AGE'],"
        " s.DATABASES['default']['CONN_HEALTH_CHECKS'],"
        " s.DATABASES['default']['ATOMIC_REQUESTS']]",
        DATABASE_URL=POSTGRES_URL,
        DB_POOL_MAX_SIZE="3",
    )
    assert result.returncode == 0, result.stderr
    pool, check, max_age, health_checks, atomic = json.loads(result.stdout)
    assert (pool["min_size"], pool["max_size"], pool["timeout"]) == (0, 3, 10.0)
    assert check == "check_connection"
    assert (max_age, health_checks, atomic) == (0, True, True)


def test_the_cloud_sql_socket_takes_a_pool_and_keeps_its_connect_timeout():
    result = read_settings(
        "sorted(s.DATABASES['default']['OPTIONS'])",
        DATABASE_URL="",
        DB_HOST="/cloudsql/p:r:i",
        DB_NAME="tracker",
        DB_USER="app",
        DB_POOL_MAX_SIZE="2",
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == ["connect_timeout", "pool"]


def test_a_pool_beside_a_persistent_connection_stops_start_up():
    result = read_settings(
        "1", DATABASE_URL=POSTGRES_URL, DB_POOL_MAX_SIZE="3", DB_CONN_MAX_AGE="60"
    )
    assert result.returncode != 0
    assert "DB_CONN_MAX_AGE must be 0 or unset" in result.stderr


def test_a_bad_pool_size_stops_start_up():
    result = read_settings("1", DATABASE_URL=POSTGRES_URL, DB_POOL_MAX_SIZE="many")
    assert result.returncode != 0
    assert "DB_POOL_MAX_SIZE" in result.stderr


def test_a_pool_needs_postgresql():
    result = read_settings("1", DB_POOL_MAX_SIZE="3")  # the helper's default database is SQLite
    assert result.returncode != 0
    assert "needs PostgreSQL" in result.stderr


def test_the_pool_middleware_is_the_outermost_and_the_pool_is_quiet_in_the_log():
    result = read_settings("[s.MIDDLEWARE[0], s.LOGGING['loggers']['psycopg.pool']['level']]")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == ["apps.core.middleware.DatabasePoolMiddleware", "WARNING"]


def test_the_worker_trigger_is_off_unless_a_job_is_named():
    result = read_settings("s.WORKER_TRIGGER_JOB")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == ""
    assert json.loads(read_settings("s.WORKER_TRIGGER_JOB", WORKER_TRIGGER_JOB="  ").stdout) == ""


def test_the_worker_trigger_takes_the_full_name_of_a_cloud_run_job():
    name = "projects/demo/locations/asia-southeast1/jobs/demo-worker"
    result = read_settings("s.WORKER_TRIGGER_JOB", WORKER_TRIGGER_JOB=name)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == name


def test_a_worker_trigger_that_is_not_a_job_name_stops_start_up():
    for wrong in ("demo-worker", "projects/demo/jobs/demo-worker", "https://run.googleapis.com/x"):
        result = read_settings("1", WORKER_TRIGGER_JOB=wrong)
        assert result.returncode != 0, wrong
        assert "WORKER_TRIGGER_JOB" in result.stderr
