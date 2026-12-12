"""Validate production auth before serving traffic, without changing accounts."""
import os

from app.core.config import settings


def validate_production_security():
    production = (settings.APP_ENV.lower() == "production"
                  or os.getenv("RAILWAY_ENVIRONMENT_NAME", "").lower() == "production")
    if not production:
        return
    if settings.AUTH_CONNECTOR.strip().lower() != "jwt" or settings.AUTH_ALLOW_ANONYMOUS:
        raise RuntimeError("Production requires JWT authentication and anonymous access disabled")
    secret = settings.JWT_SECRET_KEY
    if len(secret.encode()) < 32 or secret == "cambia-esto-en-produccion-con-secreto-largo":
        raise RuntimeError("Set a unique JWT_SECRET_KEY of at least 32 bytes before production")
    if settings.DEVELOPER_SANDBOX_ENABLED:
        from app.core.fiscal_sandbox import ppd_transport_is_sandbox
        if not ppd_transport_is_sandbox() or settings.timbracfdi_production_configured:
            raise RuntimeError("Public sandbox registration requires an isolated sandbox-only PAC")
