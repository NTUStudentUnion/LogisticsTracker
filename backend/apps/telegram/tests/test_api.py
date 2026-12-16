"""The Profile page's endpoints, as the SPA calls them."""

import pytest

from apps.telegram import linking
from apps.telegram.models import LinkChallenge, TelegramAccount, TelegramPreference

pytestmark = pytest.mark.django_db

BASE = "/api/v1/me/telegram/"


def started_on_site(user, telegram_id=111, username="wendy_m"):
    started = linking.start_site_link(user)
    return linking.bind_start_token(started.token, telegram_id=telegram_id, username=username).code


class TestStatus:
    def test_signed_out_is_401(self, api_client):
        assert api_client().get(BASE).status_code == 401

    def test_not_linked(self, api_client, member):
        body = api_client(member).get(BASE).json()
        assert body["available"] is True and body["bot_username"] == "TestLogisticsBot"
        assert body["linked"] is False and body["account"] is None
        assert body["oidc_available"] is True and body["handle_state"] == "none"

    def test_not_available_when_the_bot_is_off(self, api_client, member, settings):
        settings.TELEGRAM_ENABLED = False
        assert api_client(member).get(BASE).json()["available"] is False

    def test_linked(self, api_client, member, link):
        link(member, 111, "wendy_m")
        member.telegram = "@wendy_m"
        member.save()
        body = api_client(member).get(BASE).json()
        assert body["linked"] is True and body["handle_state"] == "verified"
        assert body["account"]["username"] == "wendy_m" and body["account"]["access"] == "read"
        assert "telegram_id" not in body["account"]

    def test_responses_are_never_cached(self, api_client, member):
        assert "no-cache" in api_client(member).get(BASE)["Cache-Control"]


class TestLinkingOnTheSite:
    def test_the_whole_journey(self, api_client, member):
        client = api_client(member)
        started = client.post(BASE + "link/")
        assert started.status_code == 201
        assert started.json()["deep_link"].startswith("https://t.me/TestLogisticsBot?start=")
        token = started.json()["deep_link"].split("start=")[1]
        bound = linking.bind_start_token(token, telegram_id=111, username="wendy_m")

        preview = client.post(BASE + "link/verify/", {"code": bound.code}, format="json")
        assert preview.status_code == 200
        assert preview.json() == {"username": "wendy_m", "origin": "site"}
        assert client.get(BASE).json()["linked"] is False  # nothing is linked until confirmed

        done = client.post(BASE + "link/confirm/")
        assert done.status_code == 201
        assert done.json()["handle"] == "filled" and done.json()["status"]["linked"] is True
        assert done.json()["status"]["handle"] == "@wendy_m"

    def test_a_wrong_code_is_a_400_with_a_reason(self, api_client, member):
        started_on_site(member)
        refused = api_client(member).post(
            BASE + "link/verify/", {"code": "00000000"}, format="json"
        )
        assert refused.status_code == 400 and refused.json()["code"] == "invalid_code"

    def test_a_missing_code_is_a_field_error(self, api_client, member):
        assert api_client(member).post(BASE + "link/verify/", {}, format="json").status_code == 400

    def test_confirming_without_a_verified_code_is_refused(self, api_client, member):
        started_on_site(member)
        refused = api_client(member).post(BASE + "link/confirm/")
        assert refused.status_code == 400 and refused.json()["code"] == "no_challenge"

    def test_linking_is_refused_while_the_bot_is_off(self, api_client, member, settings):
        settings.TELEGRAM_ENABLED = False
        refused = api_client(member).post(BASE + "link/")
        assert refused.status_code == 409 and refused.json()["code"] == "telegram_disabled"

    def test_a_second_link_while_linked_is_a_conflict(self, api_client, member, link):
        link(member, 111)
        assert api_client(member).post(BASE + "link/").status_code == 409


class TestWrongGuessesAreCountedForReal:
    """The request transaction rolls back when a request ends in an error. A count of wrong guesses
    that went with it would be no limit at all, so this runs with real transactions."""

    @pytest.mark.django_db(transaction=True)
    def test_five_wrong_codes_end_the_challenge_even_through_http(self, api_client, member):
        from apps.accounts.models import Role, User

        # (transaction=True does not load the seeded fixtures, so make them here)
        from apps.accounts.seed import seed_roles
        from apps.catalog.seed import seed_catalog

        seed_roles()
        seed_catalog()
        user = User.objects.create_user(
            "real@example.com", "Real", role=Role.objects.get(name="Committee Member")
        )
        code = started_on_site(user)
        client = api_client(user)
        wrong = "00000000" if code != "00000000" else "11111111"
        statuses = [
            client.post(BASE + "link/verify/", {"code": wrong}, format="json").json()["code"]
            for _ in range(linking.MAX_WRONG_CODES)
        ]
        assert statuses[-1] == "challenge_ended"
        assert not LinkChallenge.objects.filter(user=user).exists()
        right = client.post(BASE + "link/verify/", {"code": code}, format="json")
        assert right.status_code == 400


class TestLinkingInTelegramFirst:
    def test_a_code_from_the_bot_is_typed_on_the_site(self, api_client, member):
        bound = linking.start_bot_link(telegram_id=555, username="wendy_m")
        client = api_client(member)
        preview = client.post(BASE + "link/verify/", {"code": bound.code}, format="json")
        assert preview.json() == {"username": "wendy_m", "origin": "bot"}
        assert client.post(BASE + "link/confirm/").status_code == 201
        assert TelegramAccount.objects.get().telegram_id == 555


class TestChangingTheLink:
    def test_access_defaults_to_read_and_can_be_switched(self, api_client, member, link):
        link(member, 111)
        client = api_client(member)
        done = client.patch(BASE, {"access": "read_write"}, format="json")
        assert done.status_code == 200 and done.json()["account"]["access"] == "read_write"
        assert client.patch(BASE, {"access": "root"}, format="json").status_code == 400

    def test_access_needs_a_link(self, api_client, member):
        refused = api_client(member).patch(BASE, {"access": "read_write"}, format="json")
        assert refused.status_code == 409

    def test_the_handle_mismatch_is_settled_by_the_person(self, api_client, member, link):
        link(member, 111, "real_name")
        member.telegram = "@typed_name"
        member.save()
        client = api_client(member)
        assert client.get(BASE).json()["handle_state"] == "mismatch"
        kept = client.post(BASE + "handle/", {"choice": "keep"}, format="json")
        assert kept.json()["handle"] == "@typed_name"
        taken = client.post(BASE + "handle/", {"choice": "telegram"}, format="json")
        assert taken.json()["handle"] == "@real_name" and taken.json()["handle_state"] == "verified"

    def test_unlinking(self, api_client, member, link):
        link(member, 111)
        client = api_client(member)
        assert client.delete(BASE).status_code == 204
        assert not TelegramAccount.objects.exists()
        assert client.delete(BASE).status_code == 204  # nothing left to do is fine

    def test_an_administrator_can_unlink_someone(self, api_client, member, link, make_user):
        link(member, 111)
        admin = make_user("admin@example.com", role="Admin")
        assert (
            api_client(admin).post(f"/api/v1/users/{member.pk}/unlink-telegram/").status_code == 204
        )
        assert not TelegramAccount.objects.exists()
        again = api_client(admin).post(f"/api/v1/users/{member.pk}/unlink-telegram/")
        assert again.status_code == 409

    def test_staff_without_users_manage_cannot(self, api_client, member, staff, link):
        link(member, 111)
        refused = api_client(staff).post(f"/api/v1/users/{member.pk}/unlink-telegram/")
        assert refused.status_code == 403 and TelegramAccount.objects.exists()

    def test_the_users_list_says_who_is_linked_and_verified(
        self, api_client, member, link, make_user
    ):
        link(member, 111, "wendy_m")
        member.telegram = "@wendy_m"
        member.save()
        admin = make_user("admin@example.com", role="Admin")
        rows = {
            row["email"]: row for row in api_client(admin).get("/api/v1/users/").json()["results"]
        }
        assert rows[member.email]["telegram_linked"] is True
        assert rows[member.email]["telegram_verified"] is True
        assert rows[admin.email]["telegram_linked"] is False


class TestNotificationChoices:
    URL = "/api/v1/me/notifications/telegram/"

    def test_everything_is_on_to_begin_with(self, api_client, member):
        rows = api_client(member).get(self.URL).json()
        assert rows and all(row["enabled"] for row in rows)
        assert "ops_requests" not in {row["key"] for row in rows}

    def test_choices_are_saved(self, api_client, member):
        client = api_client(member)
        rows = client.put(self.URL, {"preferences": {"loan_updates": False}}, format="json").json()
        assert {row["key"]: row["enabled"] for row in rows}["loan_updates"] is False

    def test_a_category_the_person_may_not_have_is_refused(self, api_client, member):
        refused = api_client(member).put(
            self.URL, {"preferences": {"ops_requests": True}}, format="json"
        )
        assert refused.status_code == 400
        assert refused.json()["preferences"] == "Unknown or unavailable categories: ops_requests"
        assert not TelegramPreference.objects.filter(user=member).exists()
