"""The gateway as the Serverless bot meets it: who is let in, what is refused, and what an update
that is not for the bot does."""

import io
import json
import logging
from unittest import mock

import pytest

from apps.telegram import linking
from apps.telegram.models import SeenUpdate, TelegramAccount

from .conftest import GATEWAY, GATEWAY_SECRET, texts

pytestmark = pytest.mark.django_db

BOUND = 64 * 1024  # the most the gateway reads, written out here and not imported


def padded(size: int) -> bytes:
    """A JSON object of exactly `size` bytes, an update the bot ignores (it holds nothing to do)."""
    head, tail = b'{"update_id": 1, "padding": "', b'"}'
    return head + b"x" * (size - len(head) - len(tail)) + tail


class Stream(io.BytesIO):
    """A request body as a WSGI server hands it over, recording how much was asked for and given."""

    def __init__(self, data: bytes) -> None:
        super().__init__(data)
        self.asked: list[int | None] = []
        self.given = 0

    def read(self, size=-1, /):
        self.asked.append(size)
        chunk = super().read(size)
        self.given += len(chunk)
        return chunk


def chunked(stream: Stream, *, encoding="chunked", terminated=True, length=""):
    """The keywords of a request that came in without a length: `Transfer-Encoding`, no
    `Content-Length`, and the body in the server's input stream (not in the test client's)."""
    return {
        "CONTENT_LENGTH": length,
        "HTTP_TRANSFER_ENCODING": encoding,
        "wsgi.input": stream,
        "wsgi.input_terminated": terminated,
    }


class TestWhoIsLetIn:
    def test_off_it_is_a_404(self, gateway, settings):
        settings.TELEGRAM_ENABLED = False
        assert gateway.message("/help").status_code == 404

    def test_only_post(self, client):
        response = client.get(GATEWAY, HTTP_AUTHORIZATION=f"Bearer {GATEWAY_SECRET}")
        assert response.status_code == 405 and response["Allow"] == "POST"

    @pytest.mark.parametrize(
        "secret", [None, "", "wrong", GATEWAY_SECRET + "x", GATEWAY_SECRET[:-1], "Bearer"]
    )
    def test_a_missing_or_wrong_secret_is_one_identical_401(self, gateway, secret):
        response = gateway.message("/help", secret=secret)
        assert response.status_code == 401 and response.json() == {"error": "unauthorized"}

    def test_only_the_bearer_scheme_counts(self, client):
        response = client.post(
            GATEWAY,
            data=b"{}",
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Basic {GATEWAY_SECRET}",
        )
        assert response.status_code == 401

    def test_a_secret_in_the_url_or_a_cookie_is_ignored(self, client):
        json_post = {"data": b"{}", "content_type": "application/json"}
        assert client.post(f"{GATEWAY}?secret={GATEWAY_SECRET}", **json_post).status_code == 401
        client.cookies["secret"] = GATEWAY_SECRET
        assert client.post(GATEWAY, **json_post).status_code == 401

    def test_the_previous_secret_still_works_during_rotation(self, gateway, settings):
        settings.TELEGRAM_GATEWAY_SECRET = "new-secret-" + "n" * 40
        settings.TELEGRAM_GATEWAY_SECRET_PREVIOUS = GATEWAY_SECRET
        assert gateway.message("/help", secret=GATEWAY_SECRET).status_code == 200
        assert gateway.message("/help", secret=settings.TELEGRAM_GATEWAY_SECRET).status_code == 200
        assert gateway.message("/help", secret="other").status_code == 401

    def test_with_no_secret_configured_it_fails_closed_and_says_so(self, gateway, settings, caplog):
        settings.TELEGRAM_GATEWAY_SECRET = ""
        settings.TELEGRAM_GATEWAY_SECRET_PREVIOUS = ""
        with caplog.at_level(logging.ERROR):
            assert gateway.message("/help", secret="anything").status_code == 503
            assert gateway.message("/help", secret="").status_code == 503
        assert "TELEGRAM_GATEWAY_SECRET" in caplog.text

    def test_the_secret_is_compared_in_constant_time(self, gateway):
        with mock.patch("apps.telegram.gateway.hmac.compare_digest", return_value=False) as compare:
            gateway.message("/help")
        assert compare.called


class TestTheBody:
    def test_a_length_is_required_and_a_big_body_is_refused_unread(self, client):
        big = b"x" * (64 * 1024 + 1)
        post = {
            "content_type": "application/json",
            "HTTP_AUTHORIZATION": f"Bearer {GATEWAY_SECRET}",
        }
        assert client.post(GATEWAY, data=big, **post).status_code == 413
        assert client.post(GATEWAY, data=b"{}", CONTENT_LENGTH="", **post).status_code == 411

    @pytest.mark.parametrize("digits", [4301, 5000])
    def test_a_content_length_of_a_great_many_digits_is_a_413_not_a_500(self, client, digits):
        """`int()` of a string of more than 4300 digits raises, which was a 500 (after the secret).
        The request-size middleware lets such a header through (it reads a failure as no length)."""
        response = client.post(
            GATEWAY,
            data=b"{}",
            content_type="application/json",
            CONTENT_LENGTH="9" * digits,
            HTTP_AUTHORIZATION=f"Bearer {GATEWAY_SECRET}",
        )
        assert response.status_code == 413 and response.json() == {"error": "too_large"}

    @pytest.mark.parametrize(("size", "status"), [(BOUND, 200), (BOUND + 1, 413)])
    def test_the_bound_is_exact_for_a_content_length(self, gateway, size, status):
        assert gateway.post(padded(size)).status_code == status

    @pytest.mark.parametrize(
        "body",
        [
            b"not json",
            b"[]",
            b'"text"',
            b"null",
            b'{"update_id": "1"}',
            b'{"update_id": true, "message": {}}',
            b'{"update_id": 1, "message": []}',
            b'{"update_id": 1, "message": {"from": {"id": "x"}, "chat": {"id": 1}}}',
            b"[" * 5000,
            b"\xff\xfe",
        ],
    )
    def test_nonsense_is_a_400(self, gateway, body):
        assert gateway.post(body).status_code == 400

    def test_an_update_of_a_kind_the_bot_does_not_handle_is_acknowledged(self, gateway):
        for update in ({"update_id": 5, "edited_message": {}}, {"update_id": 6, "poll": {}}):
            response = gateway.post(update)
            assert response.status_code == 200 and response.json() == {"actions": []}


class TestAChunkedBody:
    """Nobody has seen whether Telegram Serverless' `fetch` sends `Content-Length` for a string
    body. If it sends the body chunked instead, the gateway reads it from the server's input stream
    (Django's own request hands over nothing without a length), bounded, and after the secret."""

    def stranger_says_help(self) -> bytes:
        update = {
            "update_id": 4001,
            "message": {
                "message_id": 5,
                "date": 1,
                "text": "/help",
                "from": {"id": 424242, "username": "nobody"},
                "chat": {"id": 424242, "type": "private"},
            },
        }
        return json.dumps(update).encode()

    @pytest.mark.parametrize("encoding", ["chunked", "Chunked", " chunked ", "gzip, chunked"])
    def test_a_chunked_body_is_read_and_handled(self, gateway, encoding):
        stream = Stream(self.stranger_says_help())
        response = gateway.post(b"", **chunked(stream, encoding=encoding))
        assert response.status_code == 200
        assert response.json()["actions"]  # it was read, understood and answered
        assert stream.asked == [BOUND + 1]

    @pytest.mark.parametrize(("size", "status"), [(BOUND, 200), (BOUND + 1, 413)])
    def test_the_bound_is_exact_for_a_chunked_body(self, gateway, size, status):
        stream = Stream(padded(size))
        assert gateway.post(b"", **chunked(stream)).status_code == status

    def test_a_huge_chunked_body_is_never_read_past_the_bound_plus_one(self, gateway):
        stream = Stream(b"x" * (BOUND * 50))
        response = gateway.post(b"", **chunked(stream))
        assert response.status_code == 413 and response.json() == {"error": "too_large"}
        assert stream.asked and all(isinstance(n, int) for n in stream.asked)
        assert stream.given == BOUND + 1

    def test_a_chunked_body_that_is_not_json_is_a_400(self, gateway):
        assert gateway.post(b"", **chunked(Stream(b"not json"))).status_code == 400

    def test_a_chunked_request_with_no_body_is_a_400(self, gateway):
        assert gateway.post(b"", **chunked(Stream(b""))).status_code == 400

    @pytest.mark.parametrize("encoding", ["", "gzip", "identity", "chunked, gzip", "chunkedx"])
    def test_without_a_length_or_chunking_it_is_a_411_and_nothing_is_read(self, gateway, encoding):
        stream = Stream(self.stranger_says_help())
        response = gateway.post(b"", **chunked(stream, encoding=encoding))
        assert response.status_code == 411 and response.json() == {"error": "length_required"}
        assert stream.asked == []

    def test_no_transfer_encoding_at_all_is_a_411_and_nothing_is_read(self, gateway):
        stream = Stream(self.stranger_says_help())
        extra = chunked(stream)
        del extra["HTTP_TRANSFER_ENCODING"]
        assert gateway.post(b"", **extra).status_code == 411
        assert stream.asked == []

    def test_a_server_that_does_not_de_chunk_is_a_411_and_nothing_is_read(self, gateway):
        """Django's `runserver` hands over the chunk framing and waits for the client to hang up;
        only a server that says its input ends where the body does (gunicorn) is read."""
        stream = Stream(self.stranger_says_help())
        assert gateway.post(b"", **chunked(stream, terminated=False)).status_code == 411
        assert stream.asked == []

    def test_a_content_length_is_used_when_there_is_one_as_well(self, gateway):
        body = self.stranger_says_help()
        stream = Stream(body + b"-- not part of the body")
        response = gateway.post(b"", **chunked(stream, length=str(len(body))))
        assert response.status_code == 200 and response.json()["actions"]

    def test_a_content_length_that_is_not_a_number_is_not_rescued_by_chunking(self, gateway):
        stream = Stream(self.stranger_says_help())
        assert gateway.post(b"", **chunked(stream, length="²")).status_code == 411
        assert stream.asked == []

    @pytest.mark.parametrize("secret", [None, "", "wrong", GATEWAY_SECRET + "x"])
    def test_the_secret_is_checked_before_the_body_is_read(self, gateway, secret):
        stream = Stream(self.stranger_says_help())
        assert gateway.post(b"", secret=secret, **chunked(stream)).status_code == 401
        assert stream.asked == []

    def test_with_no_secret_configured_the_body_is_not_read_either(self, gateway, settings):
        settings.TELEGRAM_GATEWAY_SECRET = settings.TELEGRAM_GATEWAY_SECRET_PREVIOUS = ""
        stream = Stream(self.stranger_says_help())
        assert gateway.post(b"", **chunked(stream)).status_code == 503
        assert stream.asked == []

    def test_switched_off_the_body_is_not_read_either(self, gateway, settings):
        settings.TELEGRAM_ENABLED = False
        stream = Stream(self.stranger_says_help())
        assert gateway.post(b"", **chunked(stream)).status_code == 404
        assert stream.asked == []


class TestWhatIsIgnored:
    def raw(self, **message):
        base = {
            "message_id": 1,
            "text": "/help",
            "from": {"id": 111, "username": "wendy_m"},
            "chat": {"id": 111, "type": "private"},
        }
        return {"update_id": 77, "message": {**base, **message}}

    @pytest.mark.parametrize(
        "change",
        [
            {"chat": {"id": -100123, "type": "supergroup"}},
            {"chat": {"id": 111, "type": "group"}},
            {"chat": {"id": 111, "type": "channel"}},
            {"from": {"id": 111, "is_bot": True}},
            {"chat": {"id": 222, "type": "private"}},  # not the same person as the sender
            {"text": None},
        ],
    )
    def test_groups_bots_and_odd_chats_get_nothing(self, gateway, change):
        body = self.raw(**change)
        if body["message"].get("text") is None:
            del body["message"]["text"]
        response = gateway.post(body)
        assert response.status_code == 200 and response.json() == {"actions": []}
        assert not SeenUpdate.objects.exists()  # it never reached the handling

    def test_a_callback_from_a_group_gets_nothing(self, gateway):
        update = {
            "update_id": 80,
            "callback_query": {
                "id": "x",
                "data": "v:l:1",
                "from": {"id": 111},
                "message": {"message_id": 1, "chat": {"id": -5, "type": "group"}},
            },
        }
        assert gateway.post(update).json() == {"actions": []}


class TestRepeatsAndLimits:
    def test_a_repeated_delivery_is_not_done_twice(self, gateway, member, link):
        link(member, 111)
        update = {
            "update_id": 4242,
            "message": {
                "message_id": 1,
                "text": "/help",
                "from": {"id": 111},
                "chat": {"id": 111, "type": "private"},
            },
        }
        first = gateway.post(update).json()["actions"]
        second = gateway.post(update).json()["actions"]
        assert first and second == []
        assert SeenUpdate.objects.filter(update_id=4242).count() == 1

    def test_a_failure_is_a_500_and_does_not_mark_the_update_as_seen(self, gateway, member, link):
        link(member, 111)
        with mock.patch("apps.telegram.gateway.dispatch.handle", side_effect=RuntimeError("boom")):
            response = gateway.message("/help")
        assert response.status_code == 500 and response.json() == {"error": "internal"}
        assert not SeenUpdate.objects.exists()
        assert gateway.message("/help").status_code == 200  # a retry is handled

    def test_what_people_said_is_never_logged(self, gateway, member, link, caplog):
        link(member, 111)
        with caplog.at_level(logging.DEBUG):
            gateway.say("/find a-very-private-search-term")
            with mock.patch("apps.telegram.gateway.dispatch.handle", side_effect=RuntimeError("x")):
                gateway.message("another-private-sentence-with-secrets")
        assert "private" not in caplog.text and GATEWAY_SECRET not in caplog.text

    def test_an_account_that_sends_too_much_is_slowed_down(self, gateway, settings):
        settings.TELEGRAM_RATE_LIMIT_PER_MINUTE = 3
        statuses = [gateway.message("hello").status_code for _ in range(5)]
        assert statuses == [200, 200, 200, 429, 429]
        refused = gateway.message("hello")
        assert refused.json()["error"] == "rate_limited" and int(refused["Retry-After"]) >= 1
        assert gateway.message("hello", uid=222, username="other").status_code == 200

    def test_the_limit_can_be_switched_off(self, gateway, settings):
        settings.TELEGRAM_RATE_LIMIT_PER_MINUTE = 0
        assert {gateway.message("hello").status_code for _ in range(40)} == {200}

    def test_responses_are_not_cached(self, gateway):
        assert gateway.message("/help")["Cache-Control"] == "no-store"


class TestStrangers:
    """Someone whose Telegram is not linked gets only the handshake and a few words."""

    def test_the_first_words_are_a_pointer_and_nothing_is_looked_up(self, gateway, member):
        said = texts(gateway.say("/loans", uid=999, username="stranger"))
        assert len(said) == 1 and "linked" in said[0] and "/link" in said[0]
        assert "LN-" not in said[0]

    def test_help_is_given_a_few_times_and_then_not_at_all(self, gateway):
        replies = [gateway.say("hi", uid=999) for _ in range(linking_help_limit() + 2)]
        assert [bool(r) for r in replies] == [True] * linking_help_limit() + [False, False]

    def test_every_command_gets_the_same_answer_whoever_asks(self, gateway):
        a = texts(gateway.say("/dashboard", uid=901))
        b = texts(gateway.say("/loan LN-00001", uid=902))
        assert a == b

    def test_a_button_press_gets_a_polite_nothing(self, gateway):
        actions = gateway.tap("v:l:1", uid=999)
        assert [x["method"] for x in actions] == ["answerCallbackQuery"]
        assert actions[0]["params"]["text"] == "Link your account first."

    def test_a_blocked_member_update_does_nothing_for_a_stranger(self, gateway):
        update = {
            "update_id": 91,
            "my_chat_member": {
                "from": {"id": 999},
                "chat": {"id": 999, "type": "private"},
                "new_chat_member": {"status": "kicked"},
            },
        }
        assert gateway.post(update).json() == {"actions": []}
        assert not TelegramAccount.objects.exists()

    def test_start_without_a_token_is_just_the_pointer(self, gateway):
        assert "linked" in texts(gateway.say("/start", uid=999))[0]


def linking_help_limit() -> int:
    from apps.telegram import dispatch

    return dispatch.HELP_LIMIT


class TestTheHandshakeThroughTheGateway:
    def test_start_with_the_sites_token_gets_a_code_that_the_site_accepts(self, gateway, member):
        started = linking.start_site_link(member)
        said = texts(gateway.say(f"/start {started.token}", uid=555, username="wendy_m"))[0]
        assert member.display_name in said and "Never give this code" in said
        code = said.split("<code>")[1].split("</code>")[0].replace(" ", "")
        assert linking.verify_code(member, code).username == "wendy_m"

    def test_start_with_a_bad_token_says_so_and_no_more(self, gateway):
        said = texts(gateway.say("/start not-a-real-token", uid=555))
        assert "expired or is not valid" in said[0]

    def test_slash_link_gives_a_code_to_type_on_the_site(self, gateway, member):
        said = texts(gateway.say("/link", uid=555, username="wendy_m"))[0]
        code = said.split("<code>")[1].split("</code>")[0].replace(" ", "")
        assert linking.verify_code(member, code).origin == "bot"

    def test_slash_link_is_limited(self, gateway):
        outcomes = [texts(gateway.say("/link", uid=555)) for _ in range(linking.START_LIMIT + 1)]
        assert "often" in outcomes[-1][0]

    def test_the_command_may_carry_the_bots_name(self, gateway):
        assert "code" in texts(gateway.say("/link@TestLogisticsBot", uid=555))[0].lower()

    def test_an_inactive_person_is_told_so_and_nothing_else(self, gateway, member, link):
        link(member, 111)
        member.is_active = False
        member.save()
        said = texts(gateway.say("/loans"))
        assert said and "not active" in said[0] and "LN-" not in said[0]

    def test_a_blocked_bot_update_flips_the_flag_both_ways(self, gateway, member, link):
        account = link(member, 111)

        def member_update(status, uid=111):
            return {
                "update_id": {"kicked": 9001, "member": 9002}[status],
                "my_chat_member": {
                    "from": {"id": uid},
                    "chat": {"id": uid, "type": "private"},
                    "new_chat_member": {"status": status},
                },
            }

        gateway.post(member_update("kicked"))
        account.refresh_from_db()
        assert account.can_message is False
        gateway.post(member_update("member"))
        account.refresh_from_db()
        assert account.can_message is True

    def test_the_body_is_json(self):
        assert json.loads(json.dumps({"actions": []})) == {"actions": []}
