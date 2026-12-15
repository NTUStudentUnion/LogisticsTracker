"""Thin wrapper over MSAL for the Microsoft Entra ID authorization code flow (with PKCE).

Kept small and import-light on purpose: tests replace `start_flow` / `finish_flow` so no network
is needed, and everything about *who may sign in* lives in `services.py`, not here.
"""

import logging
import re
from functools import lru_cache

import msal
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from django.conf import settings

logger = logging.getLogger(__name__)

# Tenant aliases that accept accounts from outside one directory. Production refuses to start with
# one (`config/settings.py` keeps its own copy of this set, and a test holds the two equal): anyone
# can make an Entra tenant with an account whose `mail` is a pending invitee's address.
MULTI_TENANT_ALIASES = {"common", "organizations", "consumers"}


class MicrosoftNotConfigured(Exception):
    pass


def is_configured() -> bool:
    return bool(settings.MS_CLIENT_ID and settings.MS_TENANT_ID and client_credential())


_PEM_BLOCK = re.compile(r"-----BEGIN ([A-Z0-9 ]+)-----[A-Za-z0-9+/=\s]+?-----END \1-----")


def client_credential() -> dict | None:
    """MSAL's certificate credential, from `MS_CLIENT_CERTIFICATE`, or None when it is unusable.

    Given the private key and the certificate (and no thumbprint), MSAL signs its client assertion
    with PS256 and names the certificate by its SHA-256 thumbprint (`x5t#S256`), never SHA-1.
    """
    pem = (settings.MS_CLIENT_CERTIFICATE or "").strip()
    if not pem:
        return None
    parts = _certificate_parts(pem)
    return {"private_key": parts[0], "public_certificate": parts[1]} if parts else None


@lru_cache(maxsize=4)
def _certificate_parts(pem: str) -> tuple[str, str] | None:
    """The private key and the certificate in `pem`, if both are there and belong together."""
    blocks: dict[str, str] = {}
    for match in _PEM_BLOCK.finditer(pem):
        blocks.setdefault(match.group(1), match.group(0))
    key = next((block for kind, block in blocks.items() if kind.endswith("PRIVATE KEY")), None)
    certificate = blocks.get("CERTIFICATE")
    problem = None
    if not key or not certificate:
        problem = "it must hold both an unencrypted private key and its certificate, as PEM"
    else:
        try:
            private_key = serialization.load_pem_private_key(key.encode(), password=None)
            public_key = x509.load_pem_x509_certificate(certificate.encode()).public_key()
        except (ValueError, TypeError):
            problem = "the private key (it must not be encrypted) or the certificate is unreadable"
        else:
            spki = (serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
            if private_key.public_key().public_bytes(*spki) != public_key.public_bytes(*spki):
                problem = "the private key does not belong to the certificate"
    if problem:
        logger.warning("MS_CLIENT_CERTIFICATE is set but unusable, so sign-in is off: %s.", problem)
        return None
    return key, certificate


def redirect_uri() -> str:
    return f"{settings.PUBLIC_BASE_URL}/api/auth/microsoft/callback"


def extra_tenants() -> frozenset[str]:
    """The other directories allowed to sign in (`MS_EXTRA_TENANT_IDS`), lower-cased IDs."""
    return frozenset(t.strip().lower() for t in settings.MS_EXTRA_TENANT_IDS if t.strip())


def authority() -> str:
    """Where sign-in starts. One directory: that directory's own endpoint, which accepts only its
    accounts. More than one: the `organizations` endpoint, which accepts any work account, so
    `tenant_is_allowed` is then the only thing that keeps other directories out."""
    tenant = "organizations" if extra_tenants() else settings.MS_TENANT_ID
    return f"https://login.microsoftonline.com/{tenant}"


@lru_cache(maxsize=1)
def _app() -> msal.ConfidentialClientApplication:
    if not is_configured():
        raise MicrosoftNotConfigured(
            "MS_TENANT_ID, MS_CLIENT_ID and a usable MS_CLIENT_CERTIFICATE are not all set."
        )
    return msal.ConfidentialClientApplication(
        settings.MS_CLIENT_ID,
        client_credential=client_credential(),
        authority=authority(),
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
    """Whether the token was issued by a directory this site signs people in from.

    Fails closed. Nothing about who someone is may be read from a token before this is true,
    because the `email`, `preferred_username` and `upn` claims are written by whoever administers
    the tenant that issued the token (`services.resolve_microsoft_sign_in` asks first).

    * `MS_TENANT_ID` blank, or one of the multi-tenant aliases: **no one** is allowed in production.
      (`settings.py` refuses to start with an alias when `DEBUG` is off; this is the second lock.
      A development site may use an alias, and then only the invitation list limits who gets in.)
    * `MS_EXTRA_TENANT_IDS` set: the token's `tid` must be `MS_TENANT_ID` or one of those IDs
      (`settings.py` refuses anything but IDs there, and an alias or a domain as the home tenant).
    * `MS_TENANT_ID` a directory (tenant) ID: the token's `tid` must equal it.
    * `MS_TENANT_ID` a verified domain name: the token must carry a `tid`, and the account's sign-in
      name must be in that domain.
    """
    tenant = (settings.MS_TENANT_ID or "").strip().lower()
    if not tenant:
        return False
    if tenant in MULTI_TENANT_ALIASES:
        return bool(settings.DEBUG) and not extra_tenants()
    token_tenant = str(claims.get("tid", "")).strip().lower()
    if not token_tenant:
        return False
    if extra_tenants():
        return token_tenant == tenant or token_tenant in extra_tenants()
    return token_tenant == tenant or _same_domain_tenant(tenant, claims)


def is_home_tenant(claims: dict) -> bool:
    """Whether an allowed token comes from the home directory (`MS_TENANT_ID`) rather than one of
    `MS_EXTRA_TENANT_IDS`. With no extra directories every allowed token is from the home one."""
    if not extra_tenants():
        return True
    tenant = (settings.MS_TENANT_ID or "").strip().lower()
    return str(claims.get("tid", "")).strip().lower() == tenant


def _same_domain_tenant(tenant: str, claims: dict) -> bool:
    # MS_TENANT_ID may be a verified domain name (e.g. e.ntu.edu.sg) instead of a GUID.
    if "." not in tenant:
        return False
    upn = str(claims.get("preferred_username", "")).strip().lower()
    return upn.endswith("@" + tenant)
