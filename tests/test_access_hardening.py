"""Production authorization and continuity, using only synthetic users and PACs."""
import asyncio
import base64
import io
import zipfile
from unittest.mock import Mock

import bcrypt
import pytest
from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.routers import auth_router, billing_v1, developer_portal
from app.core.auth import SecurityContext, _active_user_context
from app.core.config import settings
from app.core.emitter_scope import authorize_emitter
from app.core.login_limits import LoginLimiter, login_limiter
from app.core.production_security import validate_production_security
from app.core.upload_limits import BodyLimitMiddleware, read_upload
from app.db.session import get_db
from app.models.user import User
from app.services import ingest, sat_qr
from app.services.jwt_service import create_access_token


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_CONNECTOR", "jwt")
    monkeypatch.setattr(settings, "AUTH_ALLOW_ANONYMOUS", False)
    monkeypatch.setattr(settings, "CIMA_DELIVERY_USERNAME", "")
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    User.__table__.create(engine)
    with sessionmaker(bind=engine)() as db:
        hashed = bcrypt.hashpw(b"synthetic-password", bcrypt.gensalt(rounds=4)).decode()
        for role in ("operator", "admin", "superadmin", "viewer"):
            db.add(User(username=role, role=role, tenant_id="company-a", hashed_password=hashed, is_active=True))
        db.commit()
        yield db
    login_limiter.failures.clear()
    engine.dispose()


@pytest.fixture
def client(db):
    app = FastAPI()
    app.include_router(auth_router.router)
    app.include_router(billing_v1.router)
    app.include_router(developer_portal.router)
    app.add_middleware(BodyLimitMiddleware)
    def override():
        yield db
    app.dependency_overrides[get_db] = override
    with TestClient(app) as client:
        yield client


def headers(role="operator", tenant="company-a"):
    return {"Authorization": "Bearer " + create_access_token({"sub": role, "role": role, "tenant": tenant})}


def test_admin_normal_registration_survives_but_cannot_create_superadmin(client, db):
    body = dict(username="new-user", password="Synthetic123", tenant_id="company-a", role="superadmin")
    assert client.post("/auth/register", json=body, headers=headers("admin")).status_code == 403
    assert db.query(User).count() == 4
    body["role"] = "operator"
    assert client.post("/auth/register", json=body, headers=headers("admin")).status_code == 201
    body.update(username="other-user", tenant_id="company-b")
    assert client.post("/auth/register", json=body, headers=headers("admin")).status_code == 403
    body.update(username="platform-user", tenant_id="company-a", role="superadmin")
    assert client.post("/auth/register", json=body, headers=headers("superadmin")).status_code == 201


def test_old_token_revoked_immediately_and_role_cannot_increase(client, db):
    old = headers("admin")
    assert client.get("/auth/me", headers=old).status_code == 200
    user = db.query(User).filter_by(username="admin").one()
    user.role = "viewer"; db.commit()
    body = dict(username="forbidden", password="Synthetic123", tenant_id="company-a", role="operator")
    assert client.post("/auth/register", json=body, headers=old).status_code == 403
    user.is_active = False; db.commit()
    assert client.get("/auth/me", headers=old).status_code == 401
    assert client.post("/auth/login", json={"username": "admin", "password": "synthetic-password"}).status_code == 403


def test_token_tenant_must_still_match_user(client):
    assert client.get("/auth/me", headers=headers(tenant="company-b")).status_code == 401


def test_close_public_signup_preserves_existing_login(client, db, monkeypatch):
    monkeypatch.setattr(settings, "DEVELOPER_SANDBOX_ENABLED", False)
    monkeypatch.setattr(settings, "DEVELOPER_PORTAL_ENABLED", False)
    assert client.post("/auth/sandbox/signup", json={}).status_code == 404
    assert client.get("/developer").status_code == 404
    assert db.query(User).count() == 4
    response = client.post("/auth/login", json={"username": "operator", "password": "synthetic-password"})
    assert response.status_code == 200
    assert client.get("/auth/me", headers={"Authorization": "Bearer " + response.json()["access_token"]}).status_code == 200


def test_login_failures_are_bounded_without_counting_successful_logins(client, monkeypatch):
    monkeypatch.setattr(settings, "AUTH_LOGIN_FAILURE_LIMIT", 2)
    for _ in range(4):
        assert client.post("/auth/login", json={"username": "operator", "password": "synthetic-password"}).status_code == 200
    for _ in range(2):
        assert client.post("/auth/login", json={"username": "operator", "password": "bad"}).status_code == 401
    response = client.post("/auth/login", json={"username": "operator", "password": "bad"})
    assert response.status_code == 429 and int(response.headers["Retry-After"]) > 0


def test_login_ip_limit_and_expiry(monkeypatch):
    clock = Mock(return_value=1000)
    monkeypatch.setattr("app.core.login_limits.time.monotonic", clock)
    monkeypatch.setattr(settings, "AUTH_LOGIN_IP_FAILURE_LIMIT", 2)
    limiter = LoginLimiter()
    limiter.failed("first", "ip"); limiter.failed("second", "ip")
    with pytest.raises(HTTPException) as error:
        limiter.check("third", "ip")
    assert error.value.status_code == 429
    clock.return_value += settings.AUTH_LOGIN_WINDOW_SECONDS + 1
    limiter.check("third", "ip")


@pytest.mark.parametrize("role", ["operator", "admin", "superadmin"])
def test_production_emitter_bound_to_company_even_for_superadmin(monkeypatch, role):
    monkeypatch.setattr(settings, "TIMBRACFDI_ENV", "production")
    monkeypatch.setattr(settings, "FISCAL_EMITTER_AUTHORIZATIONS", {"company-a": ["AAA010101AAA"]})
    monkeypatch.setattr(settings, "CIMA_DELIVERY_COMPANY_ID", "")
    ctx = SecurityContext("company-a", role, role)
    authorize_emitter(ctx, "AAA010101AAA")
    with pytest.raises(HTTPException) as error:
        authorize_emitter(ctx, "BBB010101BBB")
    assert error.value.status_code == 403


def test_existing_cima_server_binding_preserves_current_issuer(monkeypatch):
    monkeypatch.setattr(settings, "TIMBRACFDI_ENV", "production")
    monkeypatch.setattr(settings, "CIMA_DELIVERY_COMPANY_ID", "existing-company")
    monkeypatch.setattr(settings, "CIMA_DELIVERY_EMITTER_RFC", "AAA010101AAA")
    authorize_emitter(SecurityContext("existing-company", "service-user", "operator"), "AAA010101AAA")
    with pytest.raises(HTTPException):
        authorize_emitter(SecurityContext("other-company", "other-user", "superadmin"), "AAA010101AAA")


def test_raw_pac_routes_cannot_bypass_normal_authorization(client, monkeypatch):
    monkeypatch.setattr(settings, "TIMBRACFDI_ENV", "production")
    monkeypatch.setattr(settings, "FISCAL_EMITTER_AUTHORIZATIONS", {"company-a": ["AAA010101AAA"]})
    pac = Mock(return_value={"ok": True, "status_code": 200, "provider_response": {}})
    monkeypatch.setattr(billing_v1.timbracfdi_client, "timbra_cfdi", pac)
    xml = '<c:Comprobante xmlns:c="http://www.sat.gob.mx/cfd/4"><c:Emisor Rfc="AAA010101AAA"/></c:Comprobante>'
    body = {"xml_base64": base64.b64encode(xml.encode()).decode()}
    assert client.post("/v1/billing/timbracfdi/timbra", json=body, headers=headers()).status_code == 403
    assert client.post("/v1/billing/timbracfdi/timbra", json=body, headers=headers("admin")).status_code == 403
    pac.assert_not_called()
    assert client.post("/v1/billing/timbracfdi/timbra", json=body, headers=headers("superadmin")).status_code == 200
    assert pac.call_count == 1
    body["xml_base64"] = base64.b64encode(xml.replace("AAA010101AAA", "BBB010101BBB").encode()).decode()
    assert client.post("/v1/billing/timbracfdi/timbra", json=body, headers=headers("superadmin")).status_code == 403
    assert pac.call_count == 1


@pytest.mark.parametrize("url", ["http://127.0.0.1/", "https://sat.gob.mx.attacker.test/", "https://user:pass@sat.gob.mx/", "http://sat.gob.mx/", "https://sat.gob.mx:8080/"])
def test_unsafe_qr_never_connects(url, monkeypatch):
    network = Mock(side_effect=AssertionError("No network allowed"))
    monkeypatch.setattr(sat_qr, "public_destination", network)
    assert sat_qr.fetch_status(url) is False
    network.assert_not_called()


def test_sat_redirect_checked_before_next_connection_and_head_get_preserved(monkeypatch):
    monkeypatch.setattr(sat_qr, "public_destination", lambda _: True)
    redirect = Mock(status_code=302, headers={"Location": "http://127.0.0.1/private"})
    request = Mock(return_value=redirect)
    monkeypatch.setattr(sat_qr.requests, "request", request)
    assert sat_qr.fetch_status("https://siat.sat.gob.mx/app/qr") is False
    assert request.call_count == 1
    assert request.call_args.kwargs["allow_redirects"] is False
    request.reset_mock(side_effect=True)
    request.side_effect = [Mock(status_code=405), Mock(status_code=200)]
    assert sat_qr.fetch_status("https://siat.sat.gob.mx/app/qr") is True
    assert [call.args[0] for call in request.call_args_list] == ["HEAD", "GET"]


def test_sat_dns_cannot_point_to_private_address(monkeypatch):
    monkeypatch.setattr(sat_qr.socket, "getaddrinfo", lambda *args, **kwargs: [(2, 1, 6, "", ("127.0.0.1", 443))])
    assert not sat_qr.public_destination("https://siat.sat.gob.mx/app/qr")


def test_oversized_files_and_expansion_rejected_before_processing(monkeypatch):
    file = UploadFile(io.BytesIO(b"abcde"), filename="sample.pdf")
    with pytest.raises(HTTPException) as error:
        asyncio.run(read_upload(file, 4))
    assert error.value.status_code == 413
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("one.pdf", b"A" * 1000)
    monkeypatch.setattr(settings, "UPLOAD_MAX_ZIP_EXPANDED_BYTES", 500)
    process = Mock(side_effect=AssertionError("No extraction permitted"))
    monkeypatch.setattr(ingest, "process_pdf", process)
    with pytest.raises(HTTPException) as error:
        ingest.process_zip(data.getvalue(), "company-a")
    assert error.value.status_code == 413
    process.assert_not_called()


def test_normal_zip_still_returns_each_pdf(monkeypatch):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("one.pdf", b"pdf-one"); archive.writestr("two.pdf", b"pdf-two")
    monkeypatch.setattr(ingest, "process_pdf", lambda content, company, **kwargs: {"company_id": company})
    result = ingest.process_zip(data.getvalue(), "company-a")
    assert [item["filename"] for item in result] == ["one.pdf", "two.pdf"]
    assert all(item["company_id"] == "company-a" for item in result)


def test_declared_and_chunked_body_limits_do_not_reach_handler(monkeypatch):
    monkeypatch.setattr(settings, "UPLOAD_MAX_REQUEST_BYTES", 4)
    reached = []
    async def app(scope, receive, send):
        reached.append(True)
    async def run(declared):
        sent = []
        messages = iter([{"type": "http.request", "body": b"abc", "more_body": True},
                         {"type": "http.request", "body": b"de", "more_body": False}])
        async def receive(): return next(messages)
        async def send(item): sent.append(item)
        await BodyLimitMiddleware(app)({"type": "http", "method": "POST", "path": "/upload/pdf",
            "headers": [(b"content-length", b"5")] if declared else []}, receive, send)
        assert sent[0]["status"] == 413
    asyncio.run(run(True)); asyncio.run(run(False))
    assert reached == []


def test_production_rejects_default_secret_but_accepts_strong_config(monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "cambia-esto-en-produccion-con-secreto-largo")
    with pytest.raises(RuntimeError): validate_production_security()
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "synthetic-unique-not-real-key-" + "x" * 40)
    monkeypatch.setattr(settings, "AUTH_CONNECTOR", "jwt")
    monkeypatch.setattr(settings, "AUTH_ALLOW_ANONYMOUS", False)
    monkeypatch.setattr(settings, "DEVELOPER_SANDBOX_ENABLED", False)
    validate_production_security()


def test_hs256_tokens_from_existing_clients_remain_compatible(monkeypatch):
    import hashlib
    import hmac
    import json
    import time
    from app.services.jwt_service import decode_access_token
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "synthetic-existing-hs256-key-" + "x" * 32)
    claims = {"sub": "cotiza-service", "tenant": "existing-company", "role": "admin", "exp": int(time.time()) + 600}
    def encode(data):
        return base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode()).rstrip(b"=")
    payload = encode({"alg": "HS256", "typ": "JWT"}) + b"." + encode(claims)
    signature = base64.urlsafe_b64encode(hmac.new(settings.JWT_SECRET_KEY.encode(), payload, hashlib.sha256).digest()).rstrip(b"=")
    assert decode_access_token((payload + b"." + signature).decode()) == claims


def test_public_sandbox_never_assigns_privileged_roles(client, monkeypatch):
    monkeypatch.setattr(settings, "DEVELOPER_SANDBOX_ENABLED", True)
    monkeypatch.setattr(settings, "DEVELOPER_SANDBOX_DEFAULT_ROLE", "superadmin")
    result = client.post("/auth/sandbox/signup", json={"username": "synthetic-dev", "password": "Synthetic123"})
    assert result.status_code == 201
    assert result.json()["role"] == "operator"
