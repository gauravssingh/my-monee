"""OpenID Connect (Pocket ID) authentication service for MyMonee.

Supports Authorization Code + PKCE (`S256`), `nonce`, HMAC-signed transaction
cookie (`mymonee_oidc_tx`), JWKS signature validation, RP-initiated logout,
Back-Channel Logout (`logout_token`), and single-use short-lived exchange codes
for the native `my-monee-ios` app.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx
import jwt
from fastapi import Request

logger = logging.getLogger(__name__)

OIDC_TRANSACTION_COOKIE = "mymonee_oidc_tx"
OIDC_TRANSACTION_TTL_SECONDS = 600
_IOS_EXCHANGE_TTL_SECONDS = 60
_DISCOVERY_CACHE_TTL_SECONDS = 3600
_JWKS_CACHE_TTL_SECONDS = 3600
_SUPPORTED_ID_TOKEN_ALGS = ("RS256", "PS256", "ES256", "ES384")


class OidcError(RuntimeError):
    """Raised when an OIDC handshake, token exchange, or JWT check fails."""


@dataclass(frozen=True)
class OidcConfig:
    """Environment-driven configuration for MyMonee OIDC (Pocket ID)."""

    enabled: bool
    issuer: str
    client_id: str
    client_secret: str
    oidc_only: bool = False
    logout_enabled: bool = True
    provider_name: str = "Pocket ID"
    public_url: str = ""
    redirect_uri: str = ""
    scopes: str = "openid email profile groups"
    require_verified_email: bool = True
    allowed_emails: tuple[str, ...] = ()
    allowed_group: str = ""

    @classmethod
    def from_env(cls) -> OidcConfig:
        issuer = os.environ.get("MYMONEE_OIDC_ISSUER", "").strip().rstrip("/")
        client_id = os.environ.get("MYMONEE_OIDC_CLIENT_ID", "").strip()
        client_secret = os.environ.get("MYMONEE_OIDC_CLIENT_SECRET", "").strip()
        enabled_raw = os.environ.get("MYMONEE_OIDC_ENABLED", "").strip().lower()
        if enabled_raw in {"0", "false", "no"}:
            enabled = False
        elif enabled_raw in {"1", "true", "yes"}:
            enabled = bool(issuer and client_id)
            if not enabled:
                logger.warning(
                    "MYMONEE_OIDC_ENABLED is set, but MYMONEE_OIDC_ISSUER or "
                    "MYMONEE_OIDC_CLIENT_ID is empty; disabling OIDC."
                )
        else:
            enabled = bool(issuer and client_id)

        oidc_only = os.environ.get("MYMONEE_OIDC_ONLY", "").strip().lower() in {"1", "true", "yes"}
        if not enabled:
            oidc_only = False

        require_verified = os.environ.get(
            "MYMONEE_OIDC_REQUIRE_VERIFIED_EMAIL", "true"
        ).strip().lower() not in {"0", "false", "no"}
        logout_enabled = os.environ.get("MYMONEE_OIDC_LOGOUT", "true").strip().lower() not in {
            "0",
            "false",
            "no",
        }

        raw_emails = os.environ.get("MYMONEE_OIDC_ALLOWED_EMAILS", "")
        allowed_emails = tuple(e.strip().lower() for e in raw_emails.split(",") if e.strip())

        return cls(
            enabled=enabled,
            issuer=issuer,
            client_id=client_id,
            client_secret=client_secret,
            oidc_only=oidc_only,
            logout_enabled=logout_enabled and enabled,
            provider_name=os.environ.get("MYMONEE_OIDC_PROVIDER_NAME", "Pocket ID").strip()
            or "Pocket ID",
            public_url=os.environ.get("MYMONEE_PUBLIC_URL", "").strip().rstrip("/"),
            redirect_uri=os.environ.get("MYMONEE_OIDC_REDIRECT_URI", "").strip(),
            scopes=os.environ.get("MYMONEE_OIDC_SCOPES", "openid email profile groups").strip(),
            require_verified_email=require_verified,
            allowed_emails=allowed_emails,
            allowed_group=os.environ.get("MYMONEE_OIDC_ALLOWED_GROUP", "").strip(),
        )


@dataclass(frozen=True)
class OidcIdentity:
    """Verified OIDC user identity."""

    issuer: str
    subject: str
    email: str
    email_verified: bool
    display_name: str
    groups: tuple[str, ...] = ()
    sid: str = ""
    id_token: str = ""


@dataclass(frozen=True)
class OidcLogoutEvent:
    """Verified OIDC Back-Channel Logout event."""

    issuer: str
    subject: str = ""
    sid: str = ""


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def _pkce_challenge(verifier: str) -> str:
    return _b64url_encode(hashlib.sha256(verifier.encode("ascii")).digest())


class OidcService:
    """Stateless OIDC PKCE client with short-lived iOS code exchange store."""

    def __init__(
        self,
        config: OidcConfig | None = None,
        *,
        http_client_factory: Callable[[], httpx.Client] | None = None,
        state_secret: bytes | None = None,
    ):
        self.config = config or OidcConfig.from_env()
        self._http_client_factory = http_client_factory or (lambda: httpx.Client(timeout=10.0))
        if state_secret is not None:
            self._state_secret = state_secret
        else:
            env_secret = os.environ.get("MYMONEE_OIDC_STATE_SECRET", "").strip()
            if env_secret:
                self._state_secret = env_secret.encode("utf-8")
            elif self.config.client_secret:
                self._state_secret = hashlib.sha256(
                    f"mymonee-oidc-state:{self.config.client_secret}".encode()
                ).digest()
            else:
                self._state_secret = secrets.token_bytes(32)

        self._lock = threading.Lock()
        self._discovery: dict[str, Any] | None = None
        self._discovery_expires_at: float = 0.0
        self._jwks: jwt.PyJWKSet | None = None
        self._jwks_expires_at: float = 0.0
        # Maps single-use code -> (session_token, expires_at)
        self._ios_codes: dict[str, tuple[str, float]] = {}

    def _external_url_for(self, request: Request, path: str) -> str:
        if self.config.public_url:
            return f"{self.config.public_url}{path}"
        proto = (
            request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
            or request.url.scheme
        )
        host = (
            request.headers.get("x-forwarded-host", "").split(",")[0].strip()
            or request.headers.get("host", "").strip()
            or request.url.netloc
        )
        return f"{proto}://{host}{path}"

    def callback_url_for(self, request: Request) -> str:
        if self.config.redirect_uri:
            return self.config.redirect_uri
        return self._external_url_for(request, "/api/auth/oidc/callback")

    def post_logout_url_for(self, request: Request) -> str:
        return self._external_url_for(request, "/")

    def _get_discovery(self, *, force_refresh: bool = False) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            if (
                not force_refresh
                and self._discovery is not None
                and now < self._discovery_expires_at
            ):
                return self._discovery

        url = f"{self.config.issuer}/.well-known/openid-configuration"
        try:
            with self._http_client_factory() as client:
                response = client.get(url)
                response.raise_for_status()
                doc = response.json()
        except Exception as exc:
            raise OidcError(f"Failed to load OIDC discovery metadata: {exc}") from exc

        for required in ("issuer", "authorization_endpoint", "token_endpoint", "jwks_uri"):
            if not doc.get(required):
                raise OidcError(f"OIDC discovery metadata is missing {required!r}.")

        with self._lock:
            self._discovery = doc
            self._discovery_expires_at = time.time() + _DISCOVERY_CACHE_TTL_SECONDS
        return doc

    def _get_jwks(self, jwks_uri: str, *, force_refresh: bool = False) -> jwt.PyJWKSet:
        now = time.time()
        with self._lock:
            if not force_refresh and self._jwks is not None and now < self._jwks_expires_at:
                return self._jwks

        try:
            with self._http_client_factory() as client:
                response = client.get(jwks_uri)
                response.raise_for_status()
                payload = response.json()
            jwk_set = jwt.PyJWKSet.from_dict(payload)
        except Exception as exc:
            raise OidcError(f"Failed to load OIDC JWKS: {exc}") from exc

        with self._lock:
            self._jwks = jwk_set
            self._jwks_expires_at = time.time() + _JWKS_CACHE_TTL_SECONDS
        return jwk_set

    def _sign_payload(self, payload: dict[str, Any]) -> str:
        encoded = _b64url_encode(
            json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        )
        sig = hmac.new(self._state_secret, encoded.encode("ascii"), hashlib.sha256).digest()
        return f"{encoded}.{_b64url_encode(sig)}"

    def _verify_payload(self, cookie_value: str | None) -> dict[str, Any]:
        if not cookie_value or "." not in cookie_value:
            raise OidcError("Missing or malformed OIDC transaction cookie.")
        encoded, presented_sig = cookie_value.split(".", 1)
        expected_sig = _b64url_encode(
            hmac.new(self._state_secret, encoded.encode("ascii"), hashlib.sha256).digest()
        )
        if not hmac.compare_digest(expected_sig, presented_sig):
            raise OidcError("Invalid OIDC transaction signature.")
        try:
            payload = json.loads(_b64url_decode(encoded).decode("utf-8"))
        except Exception as exc:
            raise OidcError("Malformed OIDC transaction payload.") from exc
        if int(payload.get("exp", 0)) < int(time.time()):
            raise OidcError("OIDC sign-in session expired; please try again.")
        return payload

    def begin_login(
        self,
        request: Request,
        *,
        client_kind: str = "web",
        next_url: str = "/",
    ) -> tuple[str, str]:
        if not self.config.enabled:
            raise OidcError("OIDC is not enabled.")
        discovery = self._get_discovery()
        state = _b64url_encode(secrets.token_bytes(24))
        nonce = _b64url_encode(secrets.token_bytes(24))
        verifier = _b64url_encode(secrets.token_bytes(32))
        redirect_uri = self.callback_url_for(request)

        cookie_token = self._sign_payload(
            {
                "state": state,
                "nonce": nonce,
                "verifier": verifier,
                "client": client_kind,
                "next": next_url,
                "redirect_uri": redirect_uri,
                "exp": int(time.time()) + OIDC_TRANSACTION_TTL_SECONDS,
            }
        )

        params = {
            "response_type": "code",
            "client_id": self.config.client_id,
            "redirect_uri": redirect_uri,
            "scope": self.config.scopes,
            "state": state,
            "nonce": nonce,
            "code_challenge": _pkce_challenge(verifier),
            "code_challenge_method": "S256",
        }
        auth_endpoint = discovery["authorization_endpoint"]
        sep = "&" if "?" in auth_endpoint else "?"
        return f"{auth_endpoint}{sep}{urllib.parse.urlencode(params)}", cookie_token

    def complete_login(
        self,
        *,
        code: str,
        returned_state: str,
        cookie_value: str | None,
    ) -> tuple[OidcIdentity, str, str]:
        if not self.config.enabled:
            raise OidcError("OIDC is not enabled.")
        tx = self._verify_payload(cookie_value)
        if not returned_state or not hmac.compare_digest(str(tx.get("state", "")), returned_state):
            raise OidcError("OIDC state mismatch.")

        discovery = self._get_discovery()
        form_data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": str(tx["redirect_uri"]),
            "client_id": self.config.client_id,
            "code_verifier": str(tx["verifier"]),
        }
        if self.config.client_secret:
            form_data["client_secret"] = self.config.client_secret

        try:
            with self._http_client_factory() as client:
                token_resp = client.post(discovery["token_endpoint"], data=form_data)
                token_resp.raise_for_status()
                token_body = token_resp.json()
        except Exception as exc:
            raise OidcError(f"OIDC token exchange failed: {exc}") from exc

        id_token = token_body.get("id_token")
        if not id_token:
            raise OidcError("OIDC token response did not contain an id_token.")

        claims = self._decode_jwt(id_token, discovery)
        expected_nonce = str(tx.get("nonce", ""))
        presented_nonce = str(claims.get("nonce", ""))
        if not expected_nonce or not hmac.compare_digest(expected_nonce, presented_nonce):
            raise OidcError("OIDC nonce mismatch.")

        subject = str(claims.get("sub", "")).strip()
        if not subject:
            raise OidcError("OIDC ID token did not include a subject.")

        email = str(claims.get("email", "")).strip()
        email_verified = bool(claims.get("email_verified", False))
        display_name = str(
            claims.get("name") or claims.get("preferred_username") or email or subject
        ).strip()
        raw_groups = claims.get("groups")

        if (
            (not email or raw_groups is None)
            and discovery.get("userinfo_endpoint")
            and token_body.get("access_token")
        ):
            userinfo = self._fetch_userinfo(
                discovery["userinfo_endpoint"], str(token_body["access_token"])
            )
            if not email:
                email = str(userinfo.get("email", "")).strip()
                email_verified = bool(userinfo.get("email_verified", email_verified))
            if raw_groups is None:
                raw_groups = userinfo.get("groups")

        groups = tuple(str(g) for g in raw_groups) if isinstance(raw_groups, list) else ()
        identity = OidcIdentity(
            issuer=str(discovery["issuer"]).rstrip("/"),
            subject=subject,
            email=email,
            email_verified=email_verified,
            display_name=display_name,
            groups=groups,
            sid=str(claims.get("sid", "")).strip(),
            id_token=str(id_token),
        )
        return identity, str(tx.get("client", "web")), str(tx.get("next", "/"))

    def is_identity_allowed(self, identity: OidcIdentity) -> tuple[bool, str]:
        if self.config.require_verified_email and not identity.email_verified:
            return False, "Verified email is required."
        if self.config.allowed_emails and identity.email.lower() not in self.config.allowed_emails:
            return False, "Account is not authorized for MyMonee."
        if self.config.allowed_group and self.config.allowed_group not in identity.groups:
            return False, "Account is missing required group membership."
        return True, ""

    def issue_ios_exchange_code(self, session_token: str) -> str:
        """Creates a short-lived single-use code exchanged over POST for the session token."""
        code = _b64url_encode(secrets.token_bytes(32))
        now = time.time()
        with self._lock:
            expired = [k for k, (_, exp) in self._ios_codes.items() if exp <= now]
            for k in expired:
                self._ios_codes.pop(k, None)
            self._ios_codes[code] = (session_token, now + _IOS_EXCHANGE_TTL_SECONDS)
        return code

    def consume_ios_exchange_code(self, code: str) -> str | None:
        now = time.time()
        with self._lock:
            entry = self._ios_codes.pop(code.strip(), None)
        if entry is None or entry[1] <= now:
            return None
        return entry[0]

    def build_logout_url(self, request: Request, *, id_token_hint: str | None = None) -> str | None:
        if not self.config.enabled or not self.config.logout_enabled:
            return None
        try:
            discovery = self._get_discovery()
        except OidcError as exc:
            logger.warning("Skipping OIDC RP-initiated logout; discovery failed: %s", exc)
            return None

        end_session = str(discovery.get("end_session_endpoint", "")).strip()
        if not end_session:
            return None

        params: dict[str, str] = {
            "client_id": self.config.client_id,
            "post_logout_redirect_uri": self.post_logout_url_for(request),
        }
        if id_token_hint:
            params["id_token_hint"] = id_token_hint
        sep = "&" if "?" in end_session else "?"
        return f"{end_session}{sep}{urllib.parse.urlencode(params)}"

    def verify_logout_token(self, logout_token: str) -> OidcLogoutEvent:
        if not self.config.enabled:
            raise OidcError("OIDC is not enabled.")
        if not logout_token or not logout_token.strip():
            raise OidcError("Missing logout_token.")

        discovery = self._get_discovery()
        claims = self._decode_jwt(logout_token.strip(), discovery)
        if "nonce" in claims:
            raise OidcError("Back-channel logout token must not contain 'nonce'.")

        events = claims.get("events")
        if (
            not isinstance(events, dict)
            or "http://schemas.openid.net/event/backchannel-logout" not in events
        ):
            raise OidcError("Back-channel logout token is missing required logout event.")

        subject = str(claims.get("sub", "")).strip()
        sid = str(claims.get("sid", "")).strip()
        if not subject and not sid:
            raise OidcError("Back-channel logout token must include 'sub' or 'sid'.")

        return OidcLogoutEvent(
            issuer=str(discovery["issuer"]).rstrip("/"),
            subject=subject,
            sid=sid,
        )

    def _decode_jwt(self, token: str, discovery: dict[str, Any]) -> dict[str, Any]:
        header = jwt.get_unverified_header(token)
        kid = header.get("kid")
        alg = header.get("alg")
        if alg not in _SUPPORTED_ID_TOKEN_ALGS:
            raise OidcError(f"Unsupported OIDC JWT algorithm: {alg!r}.")

        jwks_uri = str(discovery["jwks_uri"])
        jwk_set = self._get_jwks(jwks_uri)
        try:
            signing_key = self._select_signing_key(jwk_set, kid)
        except OidcError:
            jwk_set = self._get_jwks(jwks_uri, force_refresh=True)
            signing_key = self._select_signing_key(jwk_set, kid)

        try:
            return jwt.decode(
                token,
                signing_key.key,
                algorithms=[alg],
                audience=self.config.client_id,
                issuer=discovery["issuer"],
            )
        except jwt.PyJWTError as exc:
            raise OidcError(f"OIDC JWT verification failed: {exc}") from exc

    @staticmethod
    def _select_signing_key(jwk_set: jwt.PyJWKSet, kid: str | None) -> jwt.PyJWK:
        if kid:
            for key in jwk_set.keys:
                if key.key_id == kid:
                    return key
            raise OidcError(f"Signing key {kid!r} not found in JWKS.")
        if len(jwk_set.keys) == 1:
            return jwk_set.keys[0]
        raise OidcError("OIDC JWT header is missing 'kid'.")

    def _fetch_userinfo(self, userinfo_endpoint: str, access_token: str) -> dict[str, Any]:
        try:
            with self._http_client_factory() as client:
                resp = client.get(
                    userinfo_endpoint,
                    headers={"Authorization": f"Bearer {access_token}"},
                )
                resp.raise_for_status()
                return resp.json()
        except Exception as exc:
            logger.warning("Failed to fetch OIDC userinfo: %s", exc)
            return {}
