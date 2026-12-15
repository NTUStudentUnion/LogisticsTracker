"""Size limits for what a person (or an assistant) may send, in one place.

The REST serializers use these. The assistant tools (`apps/mcp/tools/support.py`) carry the same
numbers; `apps/core/tests/test_limits.py` fails if the two ever differ, so a field cannot be
bounded for an assistant and open for a browser.
"""

MAX_REQUEST_BODY = 1024 * 1024  # bytes: the most a JSON request may declare (photos have their own)
NOTE_MAX_LENGTH = 1000  # a decision note or a reason
FREE_TEXT_MAX_LENGTH = 2000  # a purpose, or remarks
MAX_BULK_USERS = 200  # people added in one go on the Users page ("Add many people")
MAX_LINES = 30  # item lines in one request, and entries in one batch of returns
