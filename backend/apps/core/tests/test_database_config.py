"""Where the database is: DATABASE_URL, or the DB_* variables for a Cloud SQL unix socket."""

import environ
import pytest
from django.core.exceptions import ImproperlyConfigured

from config.database import (
    CONNECT_TIMEOUT,
    DEFAULT_CONN_MAX_AGE,
    DEFAULT_URL,
    POOL_LIMIT,
    POOL_MAX_IDLE,
    POOL_MAX_LIFETIME,
    POOL_MIN_SIZE,
    POOL_RECONNECT_TIMEOUT,
    POOL_TIMEOUT,
    POSTGRES_ENGINE,
    check_connection,
    conn_max_age,
    database_config,
    pool_max_size,
    pool_options,
)

SOCKET_DIR = "/cloudsql/my-project:asia-southeast1:tracker-db"


class TestDatabaseUrl:
    def test_nothing_set_is_the_dev_default(self):
        assert database_config({}) == environ.Env.db_url_config(DEFAULT_URL)

    def test_a_url_is_parsed_as_it_always_was(self):
        url = "postgres://tracker:s3cret@db.internal:6543/trackerdb"
        config = database_config({"DATABASE_URL": url})
        assert config == environ.Env.db_url_config(url)
        assert config["ENGINE"] == POSTGRES_ENGINE
        assert (config["HOST"], config["PORT"], config["NAME"]) == (
            "db.internal",
            6543,
            "trackerdb",
        )

    def test_the_url_form_adds_no_options(self):
        assert "OPTIONS" not in database_config({"DATABASE_URL": "postgres://u:p@h/db"})

    def test_sqlite_still_works_for_the_image_build(self):
        config = database_config({"DATABASE_URL": "sqlite:////tmp/build.db"})
        assert config["ENGINE"] == "django.db.backends.sqlite3"

    def test_a_blank_url_counts_as_not_set(self):
        assert database_config({"DATABASE_URL": "  "}) == environ.Env.db_url_config(DEFAULT_URL)

    def test_the_engine_matches_the_one_django_environ_gives_postgres_urls(self):
        assert environ.Env.db_url_config("postgres://u:p@h/db")["ENGINE"] == POSTGRES_ENGINE


class TestSeparateVariables:
    ENV = {
        "DB_HOST": SOCKET_DIR,
        "DB_NAME": "tracker",
        "DB_USER": "tracker",
        "DB_PASSWORD": "p@ss:w/rd?#%",
    }

    def test_a_cloud_sql_socket(self):
        assert database_config(self.ENV) == {
            "ENGINE": POSTGRES_ENGINE,
            "NAME": "tracker",
            "USER": "tracker",
            "PASSWORD": "p@ss:w/rd?#%",
            "HOST": SOCKET_DIR,
            "PORT": "",
            "OPTIONS": {"connect_timeout": CONNECT_TIMEOUT},
        }

    def test_the_password_is_taken_exactly_as_given(self):
        # Characters that need percent-encoding in a URL need nothing here, which is the point.
        for password in ("p@ss:w/rd?#%", "  spaces  ", "ünïcode", "$dollar"):
            assert database_config({**self.ENV, "DB_PASSWORD": password})["PASSWORD"] == password

    def test_a_tcp_host_and_port(self):
        config = database_config({**self.ENV, "DB_HOST": "10.0.0.5", "DB_PORT": "5433"})
        assert (config["HOST"], config["PORT"]) == ("10.0.0.5", "5433")

    def test_the_password_may_be_missing(self):
        env = {k: v for k, v in self.ENV.items() if k != "DB_PASSWORD"}
        assert database_config(env)["PASSWORD"] == ""

    def test_blank_url_next_to_the_variables_is_fine(self):
        assert database_config({**self.ENV, "DATABASE_URL": ""})["HOST"] == SOCKET_DIR

    def test_both_forms_at_once_stop_start_up(self):
        with pytest.raises(ImproperlyConfigured, match="not both"):
            database_config({**self.ENV, "DATABASE_URL": "postgres://u:p@h/db"})

    def test_a_url_next_to_a_stray_variable_stops_start_up_too(self):
        with pytest.raises(ImproperlyConfigured, match="not both"):
            database_config({"DATABASE_URL": "postgres://u:p@h/db", "DB_PASSWORD": "x"})

    @pytest.mark.parametrize("missing", ["DB_NAME", "DB_USER"])
    def test_a_host_needs_a_name_and_a_user(self, missing):
        env = {k: v for k, v in self.ENV.items() if k != missing}
        with pytest.raises(ImproperlyConfigured, match=missing):
            database_config(env)

    def test_variables_without_a_host_stop_start_up(self):
        with pytest.raises(ImproperlyConfigured, match="without DB_HOST"):
            database_config({"DB_NAME": "tracker", "DB_USER": "tracker"})

    def test_the_socket_file_instead_of_its_directory_is_refused(self):
        with pytest.raises(ImproperlyConfigured, match="directory"):
            database_config({**self.ENV, "DB_HOST": f"{SOCKET_DIR}/.s.PGSQL.5432"})

    @pytest.mark.parametrize(
        "port", ["abc", "0", "65536", "-1", "5432.0", "\uff15\uff14\uff13\uff12"]
    )
    def test_a_bad_port_stops_start_up(self, port):
        with pytest.raises(ImproperlyConfigured, match="DB_PORT"):
            database_config({**self.ENV, "DB_PORT": port})


class TestConnectionAge:
    def test_the_default(self):
        assert conn_max_age({}) == conn_max_age({"DB_CONN_MAX_AGE": " "}) == DEFAULT_CONN_MAX_AGE

    def test_zero_closes_a_connection_after_each_request(self):
        assert conn_max_age({"DB_CONN_MAX_AGE": "0"}) == 0

    def test_a_number_of_seconds(self):
        assert conn_max_age({"DB_CONN_MAX_AGE": "300"}) == 300

    @pytest.mark.parametrize("raw", ["-1", "ten", "1.5", "None"])
    def test_anything_else_stops_start_up(self, raw):
        with pytest.raises(ImproperlyConfigured, match="DB_CONN_MAX_AGE"):
            conn_max_age({"DB_CONN_MAX_AGE": raw})


class TestPool:
    """`DB_POOL_MAX_SIZE`: no pool unless asked for, and the numbers a pool is built with.
    `test_db_pool.py` runs a pool built from this against real connections."""

    @pytest.mark.parametrize("env", [{}, {"DB_POOL_MAX_SIZE": ""}, {"DB_POOL_MAX_SIZE": "  "}])
    def test_blank_means_no_pool(self, env):
        assert pool_max_size(env) == 0
        assert pool_options(env) is None

    def test_zero_means_no_pool_either(self):
        assert pool_max_size({"DB_POOL_MAX_SIZE": "0"}) == 0
        assert pool_options({"DB_POOL_MAX_SIZE": "0"}) is None

    def test_a_size_builds_a_pool_with_the_documented_numbers(self):
        options = pool_options({"DB_POOL_MAX_SIZE": "3"})
        assert options == {
            "min_size": POOL_MIN_SIZE,
            "max_size": 3,
            "timeout": POOL_TIMEOUT,
            "max_lifetime": POOL_MAX_LIFETIME,
            "max_idle": POOL_MAX_IDLE,
            "reconnect_timeout": POOL_RECONNECT_TIMEOUT,
            "check": check_connection,
            "name": "default",
        }

    def test_the_numbers_are_the_ones_the_reasons_are_written_for(self):
        # Each has its reason beside it in config/database.py; a change must change both.
        assert POOL_MIN_SIZE == 0  # nothing held in reserve
        assert POOL_TIMEOUT == 10.0 and POOL_TIMEOUT < 120  # well inside gunicorn's timeout
        assert POOL_RECONNECT_TIMEOUT <= POOL_TIMEOUT  # a retry never outlives a waiting request
        assert POOL_MAX_LIFETIME <= 3600

    def test_the_largest_size_is_accepted(self):
        assert pool_max_size({"DB_POOL_MAX_SIZE": str(POOL_LIMIT)}) == POOL_LIMIT

    @pytest.mark.parametrize("raw", ["-1", "two", "1.5", f"{POOL_LIMIT + 1}", "None", "\uff12"])
    def test_anything_else_stops_start_up(self, raw):
        with pytest.raises(ImproperlyConfigured, match="DB_POOL_MAX_SIZE"):
            pool_max_size({"DB_POOL_MAX_SIZE": raw})

    def test_a_pool_has_no_persistent_connections(self):
        # Django refuses a pool next to CONN_MAX_AGE, and the pool is what keeps connections.
        assert conn_max_age({"DB_POOL_MAX_SIZE": "3"}) == 0
        assert conn_max_age({"DB_POOL_MAX_SIZE": "3", "DB_CONN_MAX_AGE": "0"}) == 0

    def test_asking_for_both_stops_start_up_rather_than_choosing(self):
        with pytest.raises(ImproperlyConfigured, match="DB_CONN_MAX_AGE must be 0 or unset"):
            conn_max_age({"DB_POOL_MAX_SIZE": "3", "DB_CONN_MAX_AGE": "60"})

    def test_without_a_pool_the_connection_age_is_exactly_what_it_was(self):
        assert conn_max_age({"DB_POOL_MAX_SIZE": "0"}) == DEFAULT_CONN_MAX_AGE
        assert conn_max_age({"DB_POOL_MAX_SIZE": "", "DB_CONN_MAX_AGE": "30"}) == 30

    def test_a_bad_age_is_refused_whether_or_not_there_is_a_pool(self):
        with pytest.raises(ImproperlyConfigured, match="DB_CONN_MAX_AGE"):
            conn_max_age({"DB_POOL_MAX_SIZE": "3", "DB_CONN_MAX_AGE": "soon"})
