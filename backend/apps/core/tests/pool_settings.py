"""Settings for the gunicorn that `test_db_pool.py` starts: the real settings (so the pool is the
one `DB_POOL_MAX_SIZE` builds), with three changes that only a test wants.

* The pool's wait for a free connection is `TEST_POOL_TIMEOUT` seconds (default 1.5) instead of the
  production 10, so a test of an exhausted pool does not take ten seconds.
* Its connections carry an `application_name`, so the test can count exactly them in
  `pg_stat_activity` and not the ones the test process itself holds to the same database.
* The URLs gain a few routes that only exist for the test (`pool_urls.py`).

Nothing imports this module except that subprocess: it is named in `DJANGO_SETTINGS_MODULE`.
"""

import os

from config.settings import *  # noqa: F403
from config.settings import DATABASES

DATABASES["default"]["OPTIONS"]["pool"]["timeout"] = float(
    os.environ.get("TEST_POOL_TIMEOUT", "1.5")
)
DATABASES["default"]["OPTIONS"]["application_name"] = "lt-pool-test"

ROOT_URLCONF = "apps.core.tests.pool_urls"
