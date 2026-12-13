"""Where the database is: DATABASE_URL, or the DB_* variables for a Cloud SQL unix socket."""

import environ
import pytest
from django.core.exceptions import ImproperlyConfigured

from config.database import (
    CONNECT_TIMEOUT,
    DEFAULT_CONN_MAX_AGE,
    DEFAULT_URL,
    POSTGRES_ENGINE,
    conn_max_age,
    database_config,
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
