"""Linking with Telegram login. Telegram's three endpoints (authorize, token, keys) are stubbed from
its documentation: **this has not run against the real service**."""

import base64
import json
import logging
import time
from urllib.parse import parse_qs, urlparse

import jwt
import pytest
import responses
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from jwt.algorithms import ECAlgorithm, RSAAlgorithm

from apps.telegram import oidc
from apps.telegram.models import TelegramAccount

pytestmark = pytest.mark.django_db

START = "/api/v1/me/telegram/oidc/"
CALLBACK = "/api/auth/telegram/callback"
CLIENT_ID = "987654321"

RSA_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
EC_KEY = ec.generate_private_key(ec.SECP256R1())


def jwks(*keys):
    return {"keys": list(keys)}


def public_jwk(private, algorithm, kid):
    data = json.loads(
        (RSAAlgorithm if algorithm == "RS256" else ECAlgorithm).to_jwk(private.public_key())
    )
    return {**data, "kid": kid, "alg": algorithm, "use": "sig"}


def id_token(private=RSA_KEY, algorithm="RS256", kid="k1", **claims):
    now = int(time.time())
    body = {
        "iss": oidc.ISSUER,
        "aud": CLIENT_ID,
        "sub": "opaque-sub",
        "iat": now,
        "exp": now + 3600,
        "id": 424242,
        "name": "Wendy Member",
        "preferred_username": "wendy_m",
    }
    body.update(claims)
    body = {k: v for k, v in body.items() if v is not None}
    return jwt.encode(body, private, algorithm=algorithm, headers={"kid": kid})


@pytest.fixture(autouse=True)
def fresh_keys():
    oidc.reset_key_cache()
    yield
    oidc.reset_key_cache()


def begin(client):
    """Start a login and return the state, nonce and the authorise address's query."""
    response = client.post(START)
    assert response.status_code == 201, response.content
    url = urlparse(response.json()["url"])
    return {k: v[0] for k, v in parse_qs(url.query).items()}, url


def stub_telegram(token, *, keys=None, status=200):
    responses.add(
        responses.GET, oidc.JWKS_URL, json=keys or jwks(public_jwk(RSA_KEY, "RS256", "k1"))
    )
    responses.add(
        responses.POST,
        oidc.TOKEN_URL,
        json={"access_token": "a", "token_type": "Bearer", "id_token": token}
        if status == 200
        else {"error": "invalid_grant"},
        status=status,
    )


def session_client(user):
    from django.test import Client

    client = Client()
    client.force_login(user)
    return client


def return_to_site(client, query, **extra):
    return client.get(CALLBACK, {"code": "the-code", "state": query["state"], **extra})


class TestStarting:
    def test_the_address_carries_pkce_state_and_the_scopes(self, member):
        client = session_client(member)
        query, url = begin(client)
        assert f"{url.scheme}://{url.netloc}{url.path}" == oidc.AUTH_URL
        assert query["client_id"] == CLIENT_ID and query["response_type"] == "code"
        assert query["redirect_uri"] == "https://logistics.example.org/api/auth/telegram/callback"
        assert query["scope"] == "openid profile telegram:bot_access"
        assert query["code_challenge_method"] == "S256" and len(query["state"]) >= 32
        verifier = client.session[oidc.SESSION_KEY]["verifier"]
        assert oidc._challenge(verifier) == query["code_challenge"]
        assert verifier not in json.dumps(query)  # the verifier never leaves the server

    def test_not_set_up_without_a_client_secret(self, member, settings):
        settings.TELEGRAM_OIDC_CLIENT_SECRET = ""
        refused = session_client(member).post(START)
        assert refused.status_code == 409 and refused.json()["code"] == "oidc_not_set_up"

    def test_refused_while_linked(self, member, link):
        link(member, 1)
        assert session_client(member).post(START).status_code == 409

    def test_signed_out_is_refused(self):
        from django.test import Client

        assert Client().post(START).status_code == 401


class TestTheReturn:
    @responses.activate
    def test_a_good_login_links_and_fills_the_handle(self, member):
        client = session_client(member)
        query, _ = begin(client)
        stub_telegram(id_token(nonce=query["nonce"]))
        done = return_to_site(client, query)
        assert done.status_code == 302
        assert done["Location"] == "https://logistics.example.org/settings/profile?telegram=linked"
        account = TelegramAccount.objects.get()
        assert (account.user, account.telegram_id, account.username) == (member, 424242, "wendy_m")
        assert account.method == "oauth"
        member.refresh_from_db()
        assert member.telegram == "@wendy_m"
        sent = next(c for c in responses.calls if c.request.url.startswith(oidc.TOKEN_URL)).request
        assert sent.headers["Authorization"].startswith("Basic ")
        decoded = base64.b64decode(sent.headers["Authorization"].split()[1]).decode()
        assert decoded.startswith(f"{CLIENT_ID}:")
        assert "code_verifier=" in sent.body and "the-code" in sent.body

    @responses.activate
    @pytest.mark.parametrize(
        ("sent", "expected"),
        [
            ("1234567890", 1234567890),  # what Telegram really sent on 17 Dec 2026: text
            (1234567890, 1234567890),  # what its documentation shows: a number
            ("424242", 424242),
            (2**63 - 1, 2**63 - 1),  # the largest the database column holds
            ("9223372036854775807", 2**63 - 1),
        ],
    )
    def test_the_account_id_may_be_a_number_or_its_text(self, member, sent, expected):
        client = session_client(member)
        query, _ = begin(client)
        stub_telegram(id_token(nonce=query["nonce"], id=sent))
        done = return_to_site(client, query)
        assert done["Location"] == "https://logistics.example.org/settings/profile?telegram=linked"
        assert TelegramAccount.objects.get().telegram_id == expected

    @responses.activate
    @pytest.mark.parametrize(
        "sent",
        [
            "0424242",  # a leading zero: another spelling of an id that is already one
            " 424242",
            "424242 ",
            "424242\n",
            "+424242",
            "-5",
            "424242.0",
            "0x10",
            "",
            "0",
            "٤٢٤٢٤٢",  # Arabic-Indic digits: int() would read them; the rule is ASCII digits only
            "９９９",  # full-width digits
            "9223372036854775808",  # one more than the column holds
            "1" * 20,
            "1" * 5000,  # far longer than any id: never turned into a number
            0,
            2**63,
            4.5,
            True,
        ],
    )
    def test_an_account_id_that_is_not_one_is_refused_and_nothing_is_linked(self, member, sent):
        done = self.run_with_token(member, lambda n: id_token(nonce=n, id=sent))
        self.assert_refused(done, "no_account_id")
        assert not TelegramAccount.objects.exists()

    @responses.activate
    def test_a_different_typed_handle_is_reported_as_a_mismatch(self, member):
        member.telegram = "@somebody_else"
        member.save()
        client = session_client(member)
        query, _ = begin(client)
        stub_telegram(id_token(nonce=query["nonce"]))
        done = return_to_site(client, query)
        assert done["Location"].endswith("?telegram=mismatch")
        member.refresh_from_db()
        assert member.telegram == "@somebody_else"

    @responses.activate
    def test_an_elliptic_curve_key_works_too(self, member):
        client = session_client(member)
        query, _ = begin(client)
        stub_telegram(
            id_token(EC_KEY, "ES256", "e1", nonce=query["nonce"]),
            keys=jwks(public_jwk(EC_KEY, "ES256", "e1")),
        )
        assert return_to_site(client, query)["Location"].endswith("?telegram=linked")

    @responses.activate
    def test_an_account_without_a_username_still_links(self, member):
        client = session_client(member)
        query, _ = begin(client)
        stub_telegram(id_token(nonce=query["nonce"], preferred_username=None))
        assert return_to_site(client, query)["Location"].endswith("?telegram=linked")
        assert TelegramAccount.objects.get().username == ""

    @responses.activate
    def test_a_token_that_does_not_echo_the_nonce_is_accepted_for_now(self, member):
        """Telegram's documentation lists no nonce for the redirect flow (the reason is written in
        `verify_id_token`), so a missing claim is accepted. A wrong or empty one is refused: see
        `test_a_token_with_a_bad_claim_is_refused`. Make this a refusal once a login echoes it."""
        client = session_client(member)
        query, _ = begin(client)
        stub_telegram(id_token(nonce=None))
        assert return_to_site(client, query)["Location"].endswith("?telegram=linked")

    def assert_refused(self, response, reason, *, already=0):
        assert response.status_code == 302
        assert response["Location"].endswith(f"?telegram=error&reason={reason}")
        assert TelegramAccount.objects.count() == already  # nothing was linked by this attempt

    @responses.activate
    def test_a_wrong_state_is_refused_before_anything_is_exchanged(self, member):
        client = session_client(member)
        query, _ = begin(client)
        stub_telegram(id_token(nonce=query["nonce"]))
        wrong = client.get(CALLBACK, {"code": "c", "state": "not-the-state"})
        self.assert_refused(wrong, "bad_state")
        assert not [c for c in responses.calls if c.request.url.startswith(oidc.TOKEN_URL)]

    @responses.activate
    @pytest.mark.parametrize("state", ["é", "😀", "\u0661\u0662"])
    def test_a_state_with_non_ascii_characters_is_refused_not_a_500(self, member, state):
        """`hmac.compare_digest` raises `TypeError` for a `str` that is not ASCII, so a callback
        address with `?state=%C3%A9` was a 500 for a signed-in person with a live flow."""
        client = session_client(member)
        begin(client)
        wrong = client.get(CALLBACK, {"code": "c", "state": state})
        self.assert_refused(wrong, "bad_state")

    @responses.activate
    def test_a_nonce_claim_with_non_ascii_characters_is_refused_not_a_500(self, member):
        client = session_client(member)
        query, _ = begin(client)
        stub_telegram(id_token(nonce="é" + query["nonce"]))
        self.assert_refused(return_to_site(client, query), "bad_token")

    @responses.activate
    def test_the_flow_is_single_use(self, member):
        client = session_client(member)
        query, _ = begin(client)
        stub_telegram(id_token(nonce=query["nonce"]))
        wrong = client.get(CALLBACK, {"code": "c", "state": "nope"})
        assert wrong["Location"].endswith("reason=bad_state")
        # even the right state is no use once the flow was burned by the failed attempt
        self.assert_refused(return_to_site(client, query), "expired")

    @responses.activate
    def test_a_flow_from_another_person_is_refused(self, member, make_user):
        client = session_client(member)
        query, _ = begin(client)
        stub_telegram(id_token(nonce=query["nonce"]))
        other = make_user("other@example.com")
        stolen = session_client(other)
        stolen.session[oidc.SESSION_KEY] = client.session[oidc.SESSION_KEY]
        stolen.session.save()
        self.assert_refused(return_to_site(stolen, query), "expired")

    def test_a_return_with_no_flow_is_refused(self, member):
        self.assert_refused(
            session_client(member).get(CALLBACK, {"code": "c", "state": "s"}), "expired"
        )

    @responses.activate
    def test_an_old_flow_is_refused(self, member):
        client = session_client(member)
        query, _ = begin(client)
        flow = client.session[oidc.SESSION_KEY]
        flow["started"] -= oidc.FLOW_LIFETIME + 5
        session = client.session
        session[oidc.SESSION_KEY] = flow
        session.save()
        stub_telegram(id_token(nonce=query["nonce"]))
        self.assert_refused(return_to_site(client, query), "expired")

    @responses.activate
    def test_the_person_saying_no(self, member):
        client = session_client(member)
        query, _ = begin(client)
        self.assert_refused(
            client.get(CALLBACK, {"error": "access_denied", "state": query["state"]}), "declined"
        )

    def test_another_provider_error_is_not_reported_as_the_person_declining(self, member, caplog):
        client = session_client(member)
        query, _ = begin(client)
        with caplog.at_level(logging.DEBUG, logger="apps"):
            done = client.get(
                CALLBACK,
                {
                    "error": "invalid_request",
                    "error_description": "Unknown redirect URI for bot 987654321",
                    "state": query["state"],
                    "code": "the-code",
                },
            )
        self.assert_refused(done, "provider_error")
        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert [r.getMessage() for r in warnings] == [
            "Telegram refused the login: error=invalid_request"
        ]
        # only the short code: never the description, the state or the code
        for secret in ("Unknown redirect", "987654321", query["state"], "the-code"):
            assert secret not in caplog.text

    def test_the_person_saying_no_is_not_a_warning(self, member, caplog):
        client = session_client(member)
        query, _ = begin(client)
        with caplog.at_level(logging.DEBUG, logger="apps"):
            done = client.get(CALLBACK, {"error": "access_denied", "state": query["state"]})
        self.assert_refused(done, "declined")
        assert not [r for r in caplog.records if r.levelno >= logging.WARNING]

    @pytest.mark.parametrize(
        ("sent", "logged"),
        [
            ("Server_Error", "server_error"),
            ("bad code\nINJECTED error=access_denied", "badcodeinjectederroraccess_denied"),
            ("x" * 100, "x" * 40),
            ("!!!", "unknown"),
        ],
    )
    def test_the_logged_error_code_is_cut_down_to_a_short_safe_word(
        self, member, caplog, sent, logged
    ):
        client = session_client(member)
        query, _ = begin(client)
        with caplog.at_level(logging.DEBUG, logger="apps"):
            done = client.get(CALLBACK, {"error": sent, "state": query["state"]})
        self.assert_refused(done, "provider_error")
        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert [r.getMessage() for r in warnings] == [f"Telegram refused the login: error={logged}"]

    @responses.activate
    def test_the_token_endpoint_refusing_the_code(self, member):
        client = session_client(member)
        query, _ = begin(client)
        stub_telegram("", status=400)
        self.assert_refused(return_to_site(client, query), "exchange_failed")

    @responses.activate
    def test_an_enormous_token_answer_is_refused_even_with_a_good_token_in_it(self, member):
        client = session_client(member)
        query, _ = begin(client)
        stub_telegram(id_token(nonce=query["nonce"]))
        responses.replace(
            responses.POST,
            oidc.TOKEN_URL,
            json={
                "id_token": id_token(nonce=query["nonce"]),
                "padding": "x" * oidc.MAX_TOKEN_RESPONSE_BYTES,
            },
        )
        self.assert_refused(return_to_site(client, query), "exchange_failed")

    @responses.activate
    @pytest.mark.parametrize("body", [b"<html>not json</html>", b"\xff\xfe\x00", b"[]", b'"x"'])
    def test_a_token_answer_that_is_not_a_json_object_is_refused(self, member, body):
        client = session_client(member)
        query, _ = begin(client)
        responses.add(responses.POST, oidc.TOKEN_URL, body=body)
        self.assert_refused(return_to_site(client, query), "exchange_failed")

    @responses.activate
    def test_a_token_answer_without_an_id_token_is_refused(self, member):
        client = session_client(member)
        query, _ = begin(client)
        responses.add(responses.POST, oidc.TOKEN_URL, json={"access_token": "a"})
        self.assert_refused(return_to_site(client, query), "exchange_failed")

    def run_with_token(self, member, token_for_nonce, **stub):
        client = session_client(member)
        query, _ = begin(client)
        stub_telegram(token_for_nonce(query["nonce"]), **stub)
        return return_to_site(client, query)

    @responses.activate
    def test_a_token_signed_by_someone_else_is_refused(self, member):
        forger = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        done = self.run_with_token(member, lambda n: id_token(forger, nonce=n))
        self.assert_refused(done, "bad_token")

    @responses.activate
    @pytest.mark.parametrize(
        "claims",
        [
            {"aud": "someone-elses-client"},
            {"iss": "https://evil.example.com"},
            {"exp": int(time.time()) - 3600, "iat": int(time.time()) - 7200},
            {"nonce": "not-ours"},
            {"nonce": ""},
            {"id": None},
            {"id": "not-a-number"},
            {"id": -5},
            {"id": True},
        ],
    )
    def test_a_token_with_a_bad_claim_is_refused(self, member, claims):
        done = self.run_with_token(member, lambda n: id_token(**{"nonce": n, **claims}))
        assert done["Location"].endswith(("reason=bad_token", "reason=no_account_id"))
        assert not TelegramAccount.objects.exists()

    def refused_for_its_account_id(self, member, caplog, **claims):
        """Run a login whose token has `claims` and return what the one WARNING said."""
        with caplog.at_level(logging.DEBUG, logger="apps"):
            done = self.run_with_token(member, lambda n: id_token(**{"nonce": n, **claims}))
        self.assert_refused(done, "no_account_id")
        warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warnings) == 1
        assert warnings[0].startswith(
            "Telegram ID token has no usable account id; claims received (names and kinds only): "
        )
        return warnings[0].split("only): ", 1)[1]

    @responses.activate
    def test_a_token_without_an_account_id_says_which_claims_it_did_hold(self, member, caplog):
        claims = self.refused_for_its_account_id(
            member, caplog, id=None, sub="5551234567", picture="https://cdn.example/p.jpg"
        )
        assert claims == (
            "aud:str, exp:int, iat:int, iss:str, name:str, nonce:str, picture:str, "
            "preferred_username:str, sub:str(digits,10)"
        )
        # the kinds only: no value, whoever it belongs to, reaches the log
        for value in ("5551234567", "Wendy Member", "wendy_m", CLIENT_ID, "cdn.example"):
            assert value not in caplog.text

    @responses.activate
    @pytest.mark.parametrize(
        ("claim", "kind"),
        [
            ("0424242", "id:str(digits,7)"),  # digits, but not an id's spelling
            ("not-a-number", "id:str"),
            (-5, "id:int"),
            (True, "id:bool"),
            (4.5, "id:float"),
            ([1], "id:list"),
            ({"a": 1}, "id:object"),
        ],
    )
    def test_the_kind_of_an_unusable_account_id_is_named_not_shown(
        self, member, caplog, claim, kind
    ):
        claims = self.refused_for_its_account_id(member, caplog, id=claim)
        assert kind in claims.split(", ")
        assert "0424242" not in caplog.text and "not-a-number" not in caplog.text

    @responses.activate
    def test_a_claim_name_that_is_not_a_plain_word_is_not_logged_as_it_came(self, member, caplog):
        hostile = {"bad name\nINJECTED error=access_denied": 1, "x" * 80: 2}
        claims = self.refused_for_its_account_id(member, caplog, id=None, **hostile)
        assert claims.count("?:int") == 2
        assert "name:str" in claims.split(", ")  # an ordinary name is kept as it is
        assert "INJECTED" not in caplog.text and "x" * 41 not in caplog.text

    @responses.activate
    def test_only_the_first_thirty_claims_are_described(self, member, caplog):
        many = {f"c{i:02d}": i for i in range(40)}
        claims = self.refused_for_its_account_id(member, caplog, id=None, **many)
        # the seven the helper always makes (no id) and the nonce, then the forty: 48 in all
        assert claims.endswith(", (+18 more)")
        assert len(claims.split(", ")) == 31

    @responses.activate
    def test_an_unsigned_token_is_refused(self, member):
        def unsigned(nonce):
            now = int(time.time())
            return jwt.encode(
                {
                    "iss": oidc.ISSUER,
                    "aud": CLIENT_ID,
                    "iat": now,
                    "exp": now + 99,
                    "id": 1,
                    "nonce": nonce,
                },
                None,
                algorithm="none",
                headers={"kid": "k1"},
            )

        self.assert_refused(self.run_with_token(member, unsigned), "bad_token")

    @responses.activate
    def test_a_token_using_the_public_key_as_a_shared_secret_is_refused(self, member):
        from cryptography.hazmat.primitives import serialization

        pem = RSA_KEY.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )

        def forged(nonce):
            now = int(time.time())
            body = {
                "iss": oidc.ISSUER,
                "aud": CLIENT_ID,
                "iat": now,
                "exp": now + 99,
                "id": 1,
                "nonce": nonce,
            }
            import hashlib
            import hmac

            header = base64.urlsafe_b64encode(
                json.dumps({"alg": "HS256", "typ": "JWT", "kid": "k1"}).encode()
            ).rstrip(b"=")
            payload = base64.urlsafe_b64encode(json.dumps(body).encode()).rstrip(b"=")
            signing_input = header + b"." + payload
            signature = base64.urlsafe_b64encode(
                hmac.new(pem, signing_input, hashlib.sha256).digest()
            ).rstrip(b"=")
            return (signing_input + b"." + signature).decode()

        self.assert_refused(self.run_with_token(member, forged), "bad_token")

    @responses.activate
    def test_a_telegram_account_that_is_taken_is_reported(self, member, make_user, link):
        link(make_user("other@example.com"), 424242)
        done = self.run_with_token(member, lambda n: id_token(nonce=n))
        self.assert_refused(done, "telegram_taken", already=1)

    @responses.activate
    def test_a_rotated_key_is_found_by_refreshing_the_cache_once(self, member):
        oidc._keys.update(
            set=oidc.PyJWKSet.from_dict(jwks(public_jwk(EC_KEY, "ES256", "old"))),
            fetched=time.time(),
        )
        done = self.run_with_token(member, lambda n: id_token(nonce=n))
        assert done["Location"].endswith("?telegram=linked")

    @responses.activate
    def test_keys_that_cannot_be_fetched_fail_closed(self, member):
        client = session_client(member)
        query, _ = begin(client)
        responses.add(
            responses.POST, oidc.TOKEN_URL, json={"id_token": id_token(nonce=query["nonce"])}
        )
        responses.add(responses.GET, oidc.JWKS_URL, status=500)
        self.assert_refused(return_to_site(client, query), "keys_unavailable")

    @responses.activate
    def test_an_enormous_key_document_is_refused_unread(self, member):
        client = session_client(member)
        query, _ = begin(client)
        responses.add(
            responses.POST, oidc.TOKEN_URL, json={"id_token": id_token(nonce=query["nonce"])}
        )
        responses.add(responses.GET, oidc.JWKS_URL, body=b"x" * (oidc.MAX_RESPONSE_BYTES + 10))
        self.assert_refused(return_to_site(client, query), "keys_unavailable")

    def test_the_bot_being_off_sends_the_person_back_with_a_reason(self, member, settings):
        settings.TELEGRAM_ENABLED = False
        response = session_client(member).get(CALLBACK, {"code": "c", "state": "s"})
        assert response["Location"].endswith("?telegram=error&reason=not_set_up")

    def test_only_get_is_allowed(self, member):
        assert session_client(member).post(CALLBACK).status_code == 405
