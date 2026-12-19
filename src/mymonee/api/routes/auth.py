"""Authentication API endpoints for Pocket ID OIDC and fallback local PIN lock."""

from __future__ import annotations

import urllib.parse
from typing import Any

from fastapi import APIRouter, Cookie, Depends, Form, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from mymonee.api.deps import DbSession
from mymonee.services.auth import (
    change_master_pin,
    is_auth_configured,
    issue_oidc_session,
    revoke_oidc_sessions,
    revoke_session_token,
    set_master_pin,
    verify_master_pin,
    verify_session_token,
)
from mymonee.services.oidc import (
    OIDC_TRANSACTION_COOKIE,
    OIDC_TRANSACTION_TTL_SECONDS,
    OidcError,
    OidcService,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])

COOKIE_NAME = "mymonee_session"
COOKIE_MAX_AGE = 30 * 24 * 60 * 60  # 30 days


class PinRequest(BaseModel):
    pin: str


class ChangePinRequest(BaseModel):
    old_pin: str
    new_pin: str


class IosExchangeRequest(BaseModel):
    code: str


def _get_token_from_request(
    authorization: str | None = Header(default=None),
    mymonee_session: str | None = Cookie(default=None),
) -> str | None:
    if authorization and authorization.startswith("Bearer "):
        return authorization.removeprefix("Bearer ").strip()
    return mymonee_session


def _is_https_request(request: Request) -> bool:
    forwarded = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return forwarded == "https" or request.url.scheme == "https"


def _safe_local_next(next_url: str | None) -> str:
    if not next_url:
        return "/"
    parsed = urllib.parse.urlsplit(next_url.strip())
    if parsed.scheme or parsed.netloc:
        return "/"
    if not parsed.path.startswith("/") or parsed.path.startswith("//"):
        return "/"
    return next_url.strip()


def _oidc_service(request: Request) -> OidcService:
    svc = getattr(request.app.state, "oidc_service", None)
    if svc is None:
        svc = OidcService()
        request.app.state.oidc_service = svc
    return svc


def _require_pin_allowed(oidc: OidcService) -> None:
    if oidc.config.oidc_only:
        raise HTTPException(
            status_code=403,
            detail="PIN authentication is disabled; sign in with Pocket ID.",
        )


def _set_session_cookie(response: Response, token: str, request: Request) -> None:
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        max_age=COOKIE_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=_is_https_request(request),
        path="/",
    )


@router.get("/status")
def auth_status(
    request: Request,
    session: Session = DbSession,
    token: str | None = Depends(_get_token_from_request),
) -> dict[str, Any]:
    oidc = _oidc_service(request)
    configured = is_auth_configured(session)
    authenticated = verify_session_token(session, token) if configured else True
    return {
        "configured": configured,
        "authenticated": authenticated,
        "oidc_enabled": oidc.config.enabled,
        "oidc_only": oidc.config.oidc_only,
        "provider_name": oidc.config.provider_name if oidc.config.enabled else None,
        "oidc_login_url": "/api/auth/oidc/login" if oidc.config.enabled else None,
    }


@router.post("/setup")
def auth_setup(
    payload: PinRequest,
    request: Request,
    response: Response,
    session: Session = DbSession,
) -> dict[str, Any]:
    _require_pin_allowed(_oidc_service(request))
    if is_auth_configured(session):
        raise HTTPException(status_code=400, detail="Master PIN is already configured")

    token = set_master_pin(session, payload.pin)
    _set_session_cookie(response, token, request)
    return {
        "success": True,
        "token": token,
        "message": "Master PIN successfully configured",
    }


@router.post("/login")
def auth_login(
    payload: PinRequest,
    request: Request,
    response: Response,
    session: Session = DbSession,
) -> dict[str, Any]:
    _require_pin_allowed(_oidc_service(request))
    token = verify_master_pin(session, payload.pin)
    _set_session_cookie(response, token, request)
    return {
        "success": True,
        "token": token,
        "expires_in_days": 30,
    }


@router.post("/logout")
def auth_logout(
    request: Request,
    response: Response,
    session: Session = DbSession,
    token: str | None = Depends(_get_token_from_request),
) -> dict[str, Any]:
    oidc = _oidc_service(request)
    was_oidc, id_token_hint = revoke_session_token(session, token)
    response.delete_cookie(key=COOKIE_NAME, path="/")
    logout_url = oidc.build_logout_url(request, id_token_hint=id_token_hint) if was_oidc else None
    return {
        "success": True,
        "logout_url": logout_url,
    }


@router.post("/change-pin")
def auth_change_pin(
    payload: ChangePinRequest,
    request: Request,
    response: Response,
    session: Session = DbSession,
) -> dict[str, Any]:
    _require_pin_allowed(_oidc_service(request))
    token = change_master_pin(session, payload.old_pin, payload.new_pin)
    _set_session_cookie(response, token, request)
    return {
        "success": True,
        "token": token,
        "message": "PIN changed successfully",
    }


@router.get("/oidc/login")
def oidc_login(
    request: Request,
    client: str = "web",
    next: str | None = None,
):
    oidc = _oidc_service(request)
    if not oidc.config.enabled:
        raise HTTPException(status_code=404, detail="OIDC is not enabled")
    client_kind = "ios" if client == "ios" else "web"
    try:
        auth_url, tx_cookie = oidc.begin_login(
            request,
            client_kind=client_kind,
            next_url=_safe_local_next(next),
        )
    except OidcError as exc:
        if client_kind == "ios":
            err = urllib.parse.quote(str(exc), safe="")
            return RedirectResponse(url=f"mymonee://auth/callback?error={err}", status_code=302)
        return RedirectResponse(
            url=f"/?auth_error={urllib.parse.quote(str(exc), safe='')}", status_code=303
        )

    response = RedirectResponse(url=auth_url, status_code=302)
    response.set_cookie(
        key=OIDC_TRANSACTION_COOKIE,
        value=tx_cookie,
        max_age=OIDC_TRANSACTION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=_is_https_request(request),
        path="/api/auth/oidc",
    )
    return response


@router.get("/oidc/callback")
def oidc_callback(
    request: Request,
    session: Session = DbSession,
    code: str = "",
    state: str = "",
    error: str = "",
):
    oidc = _oidc_service(request)
    if not oidc.config.enabled:
        raise HTTPException(status_code=404, detail="OIDC is not enabled")

    def _clear_tx(resp: Response) -> Response:
        resp.delete_cookie(key=OIDC_TRANSACTION_COOKIE, path="/api/auth/oidc")
        return resp

    if error or not code or not state:
        msg = urllib.parse.quote(error or "Sign-in was cancelled or incomplete.", safe="")
        return _clear_tx(RedirectResponse(url=f"/?auth_error={msg}", status_code=303))

    try:
        identity, client_kind, next_url = oidc.complete_login(
            code=code,
            returned_state=state,
            cookie_value=request.cookies.get(OIDC_TRANSACTION_COOKIE),
        )
    except OidcError as exc:
        msg = urllib.parse.quote(str(exc), safe="")
        return _clear_tx(RedirectResponse(url=f"/?auth_error={msg}", status_code=303))

    allowed, reason = oidc.is_identity_allowed(identity)
    if not allowed:
        msg = urllib.parse.quote(reason, safe="")
        if client_kind == "ios":
            return _clear_tx(
                RedirectResponse(url=f"mymonee://auth/callback?error={msg}", status_code=302)
            )
        return _clear_tx(RedirectResponse(url=f"/?auth_error={msg}", status_code=303))

    session_token = issue_oidc_session(
        session,
        oidc_sid=identity.sid,
        oidc_id_token=identity.id_token,
        oidc_sub=identity.subject,
    )

    if client_kind == "ios":
        ios_code = oidc.issue_ios_exchange_code(session_token)
        return _clear_tx(
            RedirectResponse(
                url=f"mymonee://auth/callback?code={urllib.parse.quote(ios_code, safe='')}",
                status_code=302,
            )
        )

    response = RedirectResponse(url=_safe_local_next(next_url), status_code=303)
    _set_session_cookie(response, session_token, request)
    return _clear_tx(response)


@router.post("/oidc/ios-exchange")
def oidc_ios_exchange(
    payload: IosExchangeRequest,
    request: Request,
) -> dict[str, Any]:
    oidc = _oidc_service(request)
    if not oidc.config.enabled:
        raise HTTPException(status_code=404, detail="OIDC is not enabled")
    token = oidc.consume_ios_exchange_code(payload.code)
    if not token:
        raise HTTPException(status_code=401, detail="Invalid or expired sign-in code")
    return {
        "success": True,
        "token": token,
        "expires_in_days": 30,
    }


@router.post("/oidc/backchannel-logout")
def oidc_backchannel_logout(
    request: Request,
    logout_token: str = Form(""),
    session: Session = DbSession,
):
    oidc = _oidc_service(request)
    if not oidc.config.enabled:
        return JSONResponse({"error": "OIDC is not enabled"}, status_code=404)
    try:
        event = oidc.verify_logout_token(logout_token)
    except OidcError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    revoked = revoke_oidc_sessions(session, sid=event.sid, subject=event.subject)
    return JSONResponse({"revoked": revoked}, status_code=200)
