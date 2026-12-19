"""Local-first Authentication & Master Passcode service for MyMonee."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from mymonee.db.models import AppSetting, utcnow
from mymonee.services.oidc import OidcConfig

ITERATIONS = 100_000
TOKEN_MAX_AGE_SECONDS = 30 * 24 * 60 * 60  # 30 days
_AUTH_CACHE_TTL_SECONDS = 60.0

_cached_auth_configured: bool | None = None
_cached_secret_key: str | None = None
_cache_timestamp: float = 0.0


def invalidate_auth_cache() -> None:
    """Clear in-memory auth cache so subsequent checks reload from database."""
    global _cached_auth_configured, _cached_secret_key, _cache_timestamp
    _cached_auth_configured = None
    _cached_secret_key = None
    _cache_timestamp = 0.0


def _get_setting(session: Session, key: str) -> Any | None:
    row = session.get(AppSetting, key)
    return row.value_json if row else None


def _set_setting(session: Session, key: str, value: Any) -> None:
    row = session.get(AppSetting, key)
    if row:
        row.value_json = value
        row.updated_at = utcnow()
    else:
        row = AppSetting(key=key, value_json=value)
        session.add(row)
    session.flush()


def _get_or_create_secret(session: Session) -> str:
    secret = _get_setting(session, "auth_secret_key")
    if not secret:
        secret = secrets.token_hex(32)
        _set_setting(session, "auth_secret_key", secret)
    return secret


def is_auth_configured(session: Session | None = None) -> bool:
    """Check if authentication (OIDC or master PIN) is configured."""
    if OidcConfig.from_env().enabled:
        return True

    global _cached_auth_configured, _cached_secret_key, _cache_timestamp
    now = time.time()
    if _cached_auth_configured is not None and (now - _cache_timestamp) < _AUTH_CACHE_TTL_SECONDS:
        return _cached_auth_configured

    if session is None:
        from mymonee.db.session import get_session_factory

        with get_session_factory()() as db_session:
            return is_auth_configured(db_session)

    pin_hash = _get_setting(session, "auth_pin_hash")
    is_conf = bool(pin_hash)
    _cached_auth_configured = is_conf
    if is_conf and _cached_secret_key is None:
        _cached_secret_key = _get_or_create_secret(session)
    _cache_timestamp = now
    return is_conf


def set_master_pin(session: Session, pin: str) -> str:
    pin = str(pin).strip()
    if len(pin) < 4:
        raise HTTPException(status_code=400, detail="PIN must be at least 4 characters")

    salt = secrets.token_bytes(16)
    derived = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, ITERATIONS)

    _set_setting(session, "auth_pin_hash", derived.hex())
    _set_setting(session, "auth_salt", salt.hex())

    secret = _get_or_create_secret(session)

    global _cached_auth_configured, _cached_secret_key, _cache_timestamp
    _cached_auth_configured = True
    _cached_secret_key = secret
    _cache_timestamp = time.time()

    return create_session_token(secret)


def change_master_pin(session: Session, old_pin: str, new_pin: str) -> str:
    stored_hash = _get_setting(session, "auth_pin_hash")
    stored_salt = _get_setting(session, "auth_salt")

    if not stored_hash or not stored_salt:
        return set_master_pin(session, new_pin)

    salt_bytes = bytes.fromhex(stored_salt)
    derived = hashlib.pbkdf2_hmac(
        "sha256", str(old_pin).strip().encode("utf-8"), salt_bytes, ITERATIONS
    )
    if not hmac.compare_digest(derived.hex(), stored_hash):
        raise HTTPException(status_code=401, detail="Incorrect existing PIN")

    return set_master_pin(session, new_pin)


def verify_master_pin(session: Session, pin: str) -> str:
    stored_hash = _get_setting(session, "auth_pin_hash")
    stored_salt = _get_setting(session, "auth_salt")

    if not stored_hash or not stored_salt:
        raise HTTPException(status_code=400, detail="Master PIN is not configured yet")

    salt_bytes = bytes.fromhex(stored_salt)
    derived = hashlib.pbkdf2_hmac(
        "sha256", str(pin).strip().encode("utf-8"), salt_bytes, ITERATIONS
    )

    if not hmac.compare_digest(derived.hex(), stored_hash):
        raise HTTPException(status_code=401, detail="Invalid PIN")

    secret = _get_or_create_secret(session)
    return create_session_token(secret)


def create_session_token(secret_key: str, *, jti: str | None = None) -> str:
    ts = int(time.time())
    payload = f"session:{ts}:{jti}" if jti else f"session:{ts}"
    sig = hmac.new(secret_key.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}:{sig}"


def _load_oidc_sessions(session: Session) -> dict[str, dict[str, Any]]:
    raw = _get_setting(session, "auth_oidc_sessions")
    if not isinstance(raw, dict):
        return {}
    now = int(time.time())
    return {k: v for k, v in raw.items() if isinstance(v, dict) and int(v.get("exp", 0)) > now}


def _save_oidc_sessions(session: Session, data: dict[str, dict[str, Any]]) -> None:
    _set_setting(session, "auth_oidc_sessions", data)
    session.commit()


def issue_oidc_session(
    session: Session,
    *,
    oidc_sid: str = "",
    oidc_id_token: str = "",
    oidc_sub: str = "",
) -> str:
    """Issues a revocable OIDC-backed MyMonee session token."""
    secret = _get_or_create_secret(session)
    jti = secrets.token_hex(12)
    sessions = _load_oidc_sessions(session)
    sessions[jti] = {
        "sid": oidc_sid,
        "sub": oidc_sub,
        "id_token": oidc_id_token,
        "exp": int(time.time()) + TOKEN_MAX_AGE_SECONDS,
    }
    _save_oidc_sessions(session, sessions)
    return create_session_token(secret, jti=jti)


def revoke_session_token(session: Session, token: str | None) -> tuple[bool, str | None]:
    """Revokes an OIDC session token if present and returns `(was_oidc, id_token_hint)`."""
    if not token:
        return False, None
    parts = token.split(":")
    if len(parts) != 4 or parts[0] != "session":
        return False, None
    jti = parts[2]
    sessions = _load_oidc_sessions(session)
    entry = sessions.pop(jti, None)
    if entry is None:
        return True, None
    _save_oidc_sessions(session, sessions)
    id_token = entry.get("id_token") or None
    return True, id_token


def revoke_oidc_sessions(
    session: Session,
    *,
    sid: str = "",
    subject: str = "",
) -> int:
    """Revokes active MyMonee sessions matching a back-channel logout event."""
    if not sid and not subject:
        return 0
    sessions = _load_oidc_sessions(session)
    to_remove = [
        k
        for k, v in sessions.items()
        if (
            sid
            and v.get("sid") == sid
            and (not subject or not v.get("sub") or v.get("sub") == subject)
        )
        or (not sid and subject and v.get("sub") == subject)
    ]
    if not to_remove:
        return 0
    for k in to_remove:
        sessions.pop(k, None)
    _save_oidc_sessions(session, sessions)
    return len(to_remove)


def verify_session_token(session: Session | None = None, token: str | None = None) -> bool:
    if not token or ":" not in token:
        return False

    try:
        parts = token.split(":")
        if parts[0] != "session" or len(parts) not in (3, 4):
            return False

        ts = int(parts[1])
        now = int(time.time())
        if now - ts > TOKEN_MAX_AGE_SECONDS or ts > now + 300:
            return False

        jti = parts[2] if len(parts) == 4 else None
        presented_sig = parts[-1]

        def _check_with_db(db_sess: Session) -> bool:
            global _cached_secret_key, _cache_timestamp
            secret = _cached_secret_key
            if secret is None:
                secret = _get_or_create_secret(db_sess)
                _cached_secret_key = secret
                _cache_timestamp = now

            payload = f"session:{ts}:{jti}" if jti else f"session:{ts}"
            expected_sig = hmac.new(
                secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256
            ).hexdigest()
            if not hmac.compare_digest(presented_sig, expected_sig):
                return False
            if jti is not None:
                active = _load_oidc_sessions(db_sess)
                return jti in active
            return True

        if session is None:
            from mymonee.db.session import get_session_factory

            with get_session_factory()() as db_session:
                return _check_with_db(db_session)
        return _check_with_db(session)
    except Exception:
        return False
