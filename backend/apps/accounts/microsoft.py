"""Thin wrapper over MSAL for the Microsoft Entra ID authorization code flow (with PKCE).

Kept small and import-light on purpose: tests replace `start_flow` / `finish_flow` so no network
is needed, and everything about *who may sign in* lives in `services.py`, not here.
"""

from functools import lru_cache

import msal
from django.conf import settings

# Tenant aliases that accept accounts from outside one directory. A concrete tenant ID/domain is
# strongly recommended; with these, only the invite list limits who can get in.
MULTI_TENANT_ALIASES = {"common", "organizations", "consumers"}


class MicrosoftNotConfigured(Exception):
    pass


def is_configured() -> bool:
    return bool(settings.MS_CLIENT_ID and settings.MS_CLIENT_SECRET and settings.MS_TENANT_ID)


def redirect_uri() -> str:
    return f"{settings.PUBLIC_BASE_URL}/api/auth/microsoft/callback"


@lru_cache(maxsize=1)
def _app() -> msal.ConfidentialClientApplication:
    if not is_configured():
        raise MicrosoftNotConfigured("MS_TENANT_ID, MS_CLIENT_ID and MS_CLIENT_SECRET are not set.")
    return msal.ConfidentialClientApplication(
        settings.MS_CLIENT_ID,
        client_credential=settings.MS_CLIENT_SECRET,
        authority=f"https://login.microsoftonline.com/{settings.MS_TENANT_ID}",
    )


def start_flow() -> dict:
    """Begin sign-in. Returns the flow dict (keep it in the session); redirect to its `auth_uri`."""
    return _app().initiate_auth_code_flow(
        scopes=["User.Read"],
        redirect_uri=redirect_uri(),
        response_mode="query",
        prompt="select_account",
    )


def finish_flow(flow: dict, query_params: dict) -> dict:
    """Exchange the callback parameters for tokens. Returns MSAL's result dict, which contains
    `id_token_claims` on success or `error` / `error_description` on failure."""
    return _app().acquire_token_by_auth_code_flow(flow, query_params)


def tenant_is_allowed(claims: dict) -> bool:
    """With a concrete tenant configured, the signed-in account must belong to it."""
    tenant = (settings.MS_TENANT_ID or "").lower()
    if not tenant or tenant in MULTI_TENANT_ALIASES:
        return True
    return str(claims.get("tid", "")).lower() == tenant or _same_domain_tenant(tenant, claims)


def _same_domain_tenant(tenant: str, claims: dict) -> bool:
    # MS_TENANT_ID may be a verified domain name (e.g. e.ntu.edu.sg) instead of a GUID.
    if "." not in tenant:
        return False
    upn = str(claims.get("preferred_username", "")).lower()
    return upn.endswith("@" + tenant)
