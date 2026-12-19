from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from mymonee.app import create_app
from mymonee.config import AppConfig, DatabaseConfig, LoggingConfig, Settings


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        app=AppConfig(data_dir=tmp_path),
        database=DatabaseConfig(filename="test.db"),
        logging=LoggingConfig(file=tmp_path / "test.log"),
    )


def test_auth_lifecycle(tmp_path: Path):
    app = create_app(_settings(tmp_path))
    client = TestClient(app)

    # 1. Check initial status -> not configured
    res = client.get("/api/auth/status")
    assert res.status_code == 200
    data = res.json()
    assert data["configured"] is False

    # 2. Setup PIN "123456"
    res = client.post("/api/auth/setup", json={"pin": "123456"})
    assert res.status_code == 200
    token = res.json()["token"]
    assert token is not None

    # 3. Check status with token
    res = client.get("/api/auth/status", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 200
    assert res.json()["configured"] is True
    assert res.json()["authenticated"] is True

    # 4. Login with wrong PIN -> 401
    res = client.post("/api/auth/login", json={"pin": "000000"})
    assert res.status_code == 401

    # 5. Login with correct PIN -> 200
    res = client.post("/api/auth/login", json={"pin": "123456"})
    assert res.status_code == 200
    new_token = res.json()["token"]
    assert new_token is not None

    # 6. Change PIN
    res = client.post("/api/auth/change-pin", json={"old_pin": "123456", "new_pin": "654321"})
    assert res.status_code == 200

    # 7. Old PIN fails, new PIN succeeds
    assert client.post("/api/auth/login", json={"pin": "123456"}).status_code == 401
    assert client.post("/api/auth/login", json={"pin": "654321"}).status_code == 200


def test_configured_pin_is_enforced_on_data_routes(tmp_path: Path):
    """The lock screen must be backed by real server-side enforcement, not just
    a client-side gate — a configured PIN should block every /api/* data route
    (except /api/auth/* and /api/health) until a valid session token is presented."""
    app = create_app(_settings(tmp_path))
    client = TestClient(app)

    # Before any PIN is configured, data routes are open (no lock to enforce yet).
    assert client.get("/api/overview").status_code == 200
    assert client.get("/api/health").status_code == 200

    token = client.post("/api/auth/setup", json={"pin": "123456"}).json()["token"]
    client.cookies.clear()  # setup's response set a session cookie — drop it to test as logged-out

    # Now that a PIN is configured, an unauthenticated request must be rejected.
    res = client.get("/api/overview")
    assert res.status_code == 401

    # /api/auth/* and /api/health stay reachable so the lock screen itself can load.
    assert client.get("/api/auth/status").status_code == 200
    assert client.get("/api/health").status_code == 200

    # A valid session token (via Bearer header or cookie) restores access.
    res = client.get("/api/overview", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 200

    client.cookies.set("mymonee_session", token)
    assert client.get("/api/overview").status_code == 200


def _generate_rsa_jwk(kid: str = "mymonee-test-key"):
    import json

    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key()))
    pub["kid"] = kid
    pub["use"] = "sig"
    pub["alg"] = "RS256"
    return private_key, {"keys": [pub]}


def _create_oidc_app(tmp_path: Path, monkeypatch, *, oidc_only: bool = True):
    import base64
    import hashlib
    import time
    import urllib.parse

    import httpx
    import jwt

    from mymonee.services.oidc import OidcConfig, OidcService

    issuer = "https://id.example.test"
    client_id = "mymonee-test-client"
    monkeypatch.setenv("MYMONEE_OIDC_ENABLED", "true")
    monkeypatch.setenv("MYMONEE_OIDC_ISSUER", issuer)
    monkeypatch.setenv("MYMONEE_OIDC_CLIENT_ID", client_id)
    monkeypatch.setenv("MYMONEE_OIDC_CLIENT_SECRET", "mymonee-test-secret")
    monkeypatch.setenv("MYMONEE_OIDC_ONLY", "true" if oidc_only else "false")
    monkeypatch.setenv("MYMONEE_OIDC_ALLOWED_EMAILS", "gauravssingh@icloud.com")
    monkeypatch.setenv("MYMONEE_OIDC_ALLOWED_GROUP", "admins")

    private_key, jwks_doc = _generate_rsa_jwk()
    claims_box: dict = {
        "sub": "sub-gaurav",
        "email": "gauravssingh@icloud.com",
        "email_verified": True,
        "groups": ["admins"],
        "sid": "sid-mymonee-1",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == f"{issuer}/.well-known/openid-configuration":
            return httpx.Response(
                200,
                json={
                    "issuer": issuer,
                    "authorization_endpoint": f"{issuer}/authorize",
                    "token_endpoint": f"{issuer}/api/oidc/token",
                    "jwks_uri": f"{issuer}/.well-known/jwks.json",
                    "end_session_endpoint": f"{issuer}/api/oidc/end-session",
                },
            )
        if url == f"{issuer}/.well-known/jwks.json":
            return httpx.Response(200, json=jwks_doc)
        if url == f"{issuer}/api/oidc/token":
            body = urllib.parse.parse_qs(request.content.decode("utf-8"))
            verifier = body["code_verifier"][0]
            computed = (
                base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
                .rstrip(b"=")
                .decode("ascii")
            )
            assert computed == claims_box["expected_challenge"]
            now = int(time.time())
            payload = {
                "iss": issuer,
                "aud": client_id,
                "sub": claims_box["sub"],
                "email": claims_box["email"],
                "email_verified": claims_box["email_verified"],
                "groups": claims_box["groups"],
                "sid": claims_box["sid"],
                "nonce": claims_box["nonce"],
                "iat": now,
                "exp": now + 300,
            }
            id_token = jwt.encode(
                payload, private_key, algorithm="RS256", headers={"kid": jwks_doc["keys"][0]["kid"]}
            )
            return httpx.Response(200, json={"access_token": "acc", "id_token": id_token})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    app = create_app(_settings(tmp_path))
    app.state.oidc_service = OidcService(
        OidcConfig.from_env(),
        http_client_factory=lambda: httpx.Client(transport=transport),
    )
    claims_box["_private_key"] = private_key
    claims_box["_jwks_doc"] = jwks_doc
    claims_box["_issuer"] = issuer
    claims_box["_client_id"] = client_id
    return app, claims_box


def test_mymonee_oidc_web_lan_ios_and_logout(tmp_path: Path, monkeypatch):
    import time
    import urllib.parse

    import jwt

    app, claims_box = _create_oidc_app(tmp_path, monkeypatch, oidc_only=True)
    client = TestClient(app)

    # 1. PIN endpoints disabled in OIDC-only mode; /api/overview enforces auth.
    status = client.get("/api/auth/status").json()
    assert status["configured"] is True
    assert status["authenticated"] is False
    assert status["oidc_enabled"] is True
    assert status["oidc_only"] is True
    assert client.get("/api/overview").status_code == 401
    assert client.post("/api/auth/login", json={"pin": "1234"}).status_code == 403
    assert client.post("/api/auth/setup", json={"pin": "1234"}).status_code == 403
    assert (
        client.post("/api/auth/change-pin", json={"old_pin": "1234", "new_pin": "5678"}).status_code
        == 403
    )

    # 2. LAN HTTP request builds LAN callback URI and sets non-Secure session cookie.
    lan_headers = {"host": "192.168.68.57:8477"}
    r_start = client.get("/api/auth/oidc/login", headers=lan_headers, follow_redirects=False)
    assert r_start.status_code == 302
    qs = urllib.parse.parse_qs(urllib.parse.urlparse(r_start.headers["location"]).query)
    assert qs["redirect_uri"][0] == "http://192.168.68.57:8477/api/auth/oidc/callback"
    claims_box["nonce"] = qs["nonce"][0]
    claims_box["expected_challenge"] = qs["code_challenge"][0]

    r_cb = client.get(
        f"/api/auth/oidc/callback?code=c1&state={urllib.parse.quote(qs['state'][0])}",
        headers=lan_headers,
        follow_redirects=False,
    )
    assert r_cb.status_code == 303
    assert r_cb.headers["location"] == "/"
    assert "Secure" not in r_cb.headers.get("set-cookie", "")
    assert client.get("/api/overview").status_code == 200

    # 3. RP-initiated logout revokes session and returns Pocket ID end_session URL.
    r_out = client.post("/api/auth/logout", headers=lan_headers)
    assert r_out.status_code == 200
    assert r_out.json()["logout_url"].startswith("https://id.example.test/api/oidc/end-session?")
    assert client.get("/api/overview").status_code == 401

    # 4. Unauthorized email/group refused.
    claims_box["email"] = "stranger@example.com"
    r_start_bad = client.get("/api/auth/oidc/login", follow_redirects=False)
    qs_bad = urllib.parse.parse_qs(urllib.parse.urlparse(r_start_bad.headers["location"]).query)
    claims_box["nonce"] = qs_bad["nonce"][0]
    claims_box["expected_challenge"] = qs_bad["code_challenge"][0]
    r_bad_cb = client.get(
        f"/api/auth/oidc/callback?code=c2&state={urllib.parse.quote(qs_bad['state'][0])}",
        follow_redirects=False,
    )
    assert r_bad_cb.status_code == 303
    assert "auth_error=" in r_bad_cb.headers["location"]
    claims_box["email"] = "gauravssingh@icloud.com"

    # 5. iOS ASWebAuthenticationSession flow: short-lived code -> POST exchange -> Bearer token.
    r_ios = client.get("/api/auth/oidc/login?client=ios", follow_redirects=False)
    assert r_ios.status_code == 302
    qs_ios = urllib.parse.parse_qs(urllib.parse.urlparse(r_ios.headers["location"]).query)
    claims_box["nonce"] = qs_ios["nonce"][0]
    claims_box["expected_challenge"] = qs_ios["code_challenge"][0]
    claims_box["sid"] = "sid-ios-77"
    r_ios_cb = client.get(
        f"/api/auth/oidc/callback?code=c3&state={urllib.parse.quote(qs_ios['state'][0])}",
        follow_redirects=False,
    )
    assert r_ios_cb.status_code == 302
    assert r_ios_cb.headers["location"].startswith("mymonee://auth/callback?code=")
    ios_code = urllib.parse.parse_qs(urllib.parse.urlparse(r_ios_cb.headers["location"]).query)[
        "code"
    ][0]

    ex = client.post("/api/auth/oidc/ios-exchange", json={"code": ios_code})
    assert ex.status_code == 200
    bearer = ex.json()["token"]
    # Single-use: second exchange must fail.
    assert client.post("/api/auth/oidc/ios-exchange", json={"code": ios_code}).status_code == 401
    assert (
        client.get("/api/overview", headers={"Authorization": f"Bearer {bearer}"}).status_code
        == 200
    )

    # 6. Back-channel logout revokes Bearer session immediately.
    now = int(time.time())
    logout_tok = jwt.encode(
        {
            "iss": claims_box["_issuer"],
            "aud": claims_box["_client_id"],
            "sub": claims_box["sub"],
            "sid": "sid-ios-77",
            "events": {"http://schemas.openid.net/event/backchannel-logout": {}},
            "iat": now,
            "exp": now + 120,
        },
        claims_box["_private_key"],
        algorithm="RS256",
        headers={"kid": claims_box["_jwks_doc"]["keys"][0]["kid"]},
    )
    bc = client.post("/api/auth/oidc/backchannel-logout", data={"logout_token": logout_tok})
    assert bc.status_code == 200
    assert bc.json()["revoked"] == 1
    assert (
        client.get("/api/overview", headers={"Authorization": f"Bearer {bearer}"}).status_code
        == 401
    )
