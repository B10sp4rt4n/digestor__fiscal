from typing import Optional
from pydantic_settings import BaseSettings
from pydantic import Field


class Settings(BaseSettings):
    APP_ENV: str = "development"
    # Explicit, server-owned tenant -> emitter authorization. Never infer this
    # permission from a draft supplied by a caller.
    FISCAL_EMITTER_AUTHORIZATIONS: dict[str, list[str]] = Field(default_factory=dict)
    UPLOAD_MAX_PDF_BYTES: int = Field(default=10 * 1024 * 1024, ge=1024)
    UPLOAD_MAX_ZIP_BYTES: int = Field(default=32 * 1024 * 1024, ge=1024)
    UPLOAD_MAX_ZIP_EXPANDED_BYTES: int = Field(default=128 * 1024 * 1024, ge=1024)
    UPLOAD_MAX_ZIP_ENTRIES: int = Field(default=100, ge=1, le=1000)
    UPLOAD_MAX_REQUEST_BYTES: int = Field(default=40 * 1024 * 1024, ge=1024)
    UPLOAD_MAX_CSD_BYTES: int = Field(default=1024 * 1024, ge=1024)
    AUTH_LOGIN_FAILURE_LIMIT: int = Field(default=10, ge=1)
    AUTH_LOGIN_IP_FAILURE_LIMIT: int = Field(default=60, ge=1)
    AUTH_LOGIN_WINDOW_SECONDS: int = Field(default=300, ge=1)
    FISCAL_NUMBERING_ENABLED: bool = False
    # Explicit maintenance deployment: deny writes and suppress startup writers.
    FISCAL_MAINTENANCE_MODE: bool = False
    FISCAL_PPD_ENABLED: bool = False
    FISCAL_CANCELLATION_PRODUCTION_ENABLED: bool = False
    FISCAL_CORRECTIONS_PRODUCTION_ENABLED: bool = False
    FISCAL_OPERATIONS_PRODUCTION_EMITTER_RFC: str = ''
    FISCAL_PPD_PRODUCTION_ENABLED: bool = False
    FISCAL_PPD_PRODUCTION_EMITTER_RFC: str = ''
    FISCAL_REP_STAMP_ENABLED: bool = False
    FISCAL_CANCELLATION_ENABLED: bool = False
    FISCAL_CORRECTIONS_ENABLED: bool = False
    # Explicit production pilot, pinned to one previously reviewed source XML.
    LIVE_CANCEL_ENABLED: bool = False
    LIVE_CANCEL_DRAFT_ID: str = ''
    LIVE_CANCEL_UUID: str = ''
    LIVE_CANCEL_XML_SHA256: str = ''
    DB_URL: str = "sqlite:///./local.db"
    DATABASE_URL: Optional[str] = None
    USE_SQLITE: bool = False
    DB_SSL_REQUIRE: bool = True
    DB_POOL_PRE_PING: bool = True
    DB_POOL_RECYCLE_SECONDS: int = 1800
    API_KEY: str = "change-me-please"
    TENANT_ID: str = "demo-company"
    DEFAULT_USER_ID: str = "local-user"
    DEFAULT_USER_ROLE: str = "admin"
    SURVIVAL_ENABLED: bool = True
    UPLOAD_DIR: str = "./uploads"
    LOCAL_BACKUP_ENABLED: bool = True
    LOCAL_BACKUP_DIR: str = "./backups"
    LOCAL_BACKUP_PRETTY: bool = True
    LOCAL_BACKUP_INCLUDE_USERS: bool = False

    # Auth / tenancy
    AUTH_CONNECTOR: str = "jwt"  # none|header|jwt
    AUTH_ALLOW_ANONYMOUS: bool = False
    AUTH_HEADER_TENANT: str = "X-Tenant-Id"
    AUTH_HEADER_USER: str = "X-User-Id"
    AUTH_HEADER_ROLE: str = "X-User-Role"

    # JWT
    JWT_SECRET_KEY: str = "cambia-esto-en-produccion-con-secreto-largo"
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 480  # 8 horas

    # Seed admin inicial (solo si no existe ningún usuario en BD)
    SEED_ADMIN_USERNAME: str = "admin"
    SEED_ADMIN_PASSWORD: str = "admin1234"
    SEED_ADMIN_TENANT: str = "demo-company"

    # SAT QR validation
    SAT_ONLINE_VALIDATION: bool = False
    SAT_TIMEOUT: int = 5
    SAT_RETRIES: int = 2
    SAT_CACHE_TTL: int = 86400  # segundos
    SAT_ALLOW_LEGACY_TLS: bool = True

    # Explicit tenant rollout; existing manual SAT consultations remain available.
    SAT_TRACKING_AUTOPOLL: bool = False
    SAT_TRACKING_TENANTS: list[str] = Field(default_factory=list)
    SAT_TRACKING_INTERVAL_SECONDS: int = Field(default=21600, ge=900, le=86400)
    SAT_TRACKING_POLL_SECONDS: int = Field(default=60, ge=30, le=3600)
    SAT_TRACKING_BATCH_SIZE: int = Field(default=10, ge=1, le=50)

    # Alert thresholds
    ALERT_ERR_RATE: float = 0.05
    ALERT_BURST_EPM: int = 500
    ALERT_P95_LATENCY_MS: int = 5000

    # Notificaciones
    ALERTS_NOTIFY_SLACK_WEBHOOK: Optional[str] = None
    ALERTS_NOTIFY_WEBHOOK: Optional[str] = None
    ALERTS_AUTOPOLL: bool = False
    ALERTS_AUTOPOLL_SECONDS: int = 60

    # Groq AI (parser fallback)
    GROQ_API_KEY: Optional[str] = None
    GROQ_MODEL: str = "llama-3.1-8b-instant"
    GROQ_PARSER_ENABLED: bool = True
    AI_FIELD_CORRECTION_ENABLED: bool = True
    AI_FIELD_CORRECTION_MIN_CONFIDENCE: float = 0.70
    OPENAI_API_KEY: Optional[str] = None
    OPENAI_MODEL: str = "gpt-4.1-mini"
    AI_FIELD_VALIDATION_ENABLED: bool = False
    AI_FIELD_VALIDATION_AUTO_APPLY: bool = False
    AI_FIELD_VALIDATION_MIN_CONFIDENCE: float = 0.85

    # Local OCR. These limits bound work per PDF; no provider API is used.
    CSF_OCR_ENABLED: bool = True
    CSF_OCR_LANGUAGE: str = "spa+eng"
    CSF_OCR_TIMEOUT_SECONDS: float = Field(default=45, ge=1, le=90)
    CSF_PDF_MAX_PAGES: int = Field(default=8, ge=1, le=20)
    CSF_OCR_MAX_PAGES: int = Field(default=5, ge=1, le=8)
    CSF_OCR_MIN_CONFIDENCE: float = Field(default=85, ge=0, le=100)

    # Geolocalización por código postal (MX)
    GEO_CP_ENABLED: bool = True
    GEO_CP_TIMEOUT: int = 6
    GEO_ADDRESS_ENABLED: bool = True
    GEO_ADDRESS_TIMEOUT: int = 12
    GEO_USER_AGENT: str = "digestor-fiscal/0.1"

    # OpenCage Geocoding (freemium)
    GEO_OPENCAGE_ENABLED: bool = True
    GEO_OPENCAGE_TIMEOUT: int = 10
    GEO_OPENCAGE_BASE_URL: str = "https://api.opencagedata.com/geocode/v1/json"
    GEO_OPENCAGE_API_KEY: Optional[str] = None

    # Versión
    SERVICE_VERSION: str = "0.1.0"
    DOCUMENT_QUEUE_WORKERS: int = 1
    CIMA_DELIVERY_ENABLED: bool = False
    CIMA_DELIVERY_POLICY_ENABLED: bool = False
    # Scoped fiscal deliveries remain independent of optional commercial links.
    CIMA_DELIVERY_FISCAL_ONLY_ENABLED: bool = False
    CIMA_DELIVERY_POLICY_SHADOW: bool = True
    CIMA_DELIVERY_USERNAME: str = ''
    CIMA_DELIVERY_COMPANY_ID: str = ''
    CIMA_DELIVERY_EMITTER_RFC: str = ''
    CIMA_DELIVERY_TARGET_COMPANY_ID: str = ''
    CIMA_DELIVERY_DRAFT_IDS: str = '[]'
    SYNC_OUTBOUND_AUTOPOLL: bool = True
    SYNC_OUTBOUND_POLL_SECONDS: int = 5
    SYNC_OUTBOUND_WEBHOOK_URL: Optional[str] = None
    SYNC_OUTBOUND_MAX_ATTEMPTS: int = 6
    SYNC_OUTBOUND_ALLOW_NOOP_TARGET: bool = True

    # Facturación / Timbrado CFDI
    # Flujo recomendado: dejar `TIMBRACFDI_ENV=sandbox` mientras el PAC no active productivo.
    # Cuando activen productivo, solo cambia `TIMBRACFDI_ENV=production` y llena las variables PROD.
    TIMBRACFDI_ENV: str = "sandbox"  # sandbox|production
    TIMBRACFDI_BASE_URL: str = "https://pruebas.timbracfdi33.mx:1444/api/v2"  # compatibilidad legacy
    TIMBRACFDI_TOKEN: Optional[str] = None  # compatibilidad legacy
    TIMBRACFDI_SANDBOX_BASE_URL: str = "https://pruebas.timbracfdi33.mx:1444/api/v2"
    TIMBRACFDI_SANDBOX_TOKEN: Optional[str] = None
    TIMBRACFDI_PRODUCTION_BASE_URL: Optional[str] = None
    TIMBRACFDI_PRODUCTION_TOKEN: Optional[str] = None
    TIMBRACFDI_TIMEOUT: int = 45
    TIMBRACFDI_EMIT_OFFSET_HOURS: int = 6
    TIMBRACFDI_DEMO_ENABLED: bool = True
    TIMBRACFDI_USE_SOAP: bool = False
    TIMBRACFDI_SOAP_URL: str = "https://timbracfdi33.mx:1443/Timbrado.asmx"

    # Developer-led GTM
    DEVELOPER_PORTAL_ENABLED: bool = False
    DEVELOPER_SANDBOX_ENABLED: bool = False
    DEVELOPER_SANDBOX_TENANT_PREFIX: str = "sandbox"
    DEVELOPER_SANDBOX_USERNAME_PREFIX: str = "dev"
    DEVELOPER_SANDBOX_DEFAULT_ROLE: str = "operator"
    DEVELOPER_SANDBOX_TOKEN_EXPIRE_MINUTES: int = 1440

    model_config = {"env_file": ".env", "extra": "ignore"}

    @property
    def effective_db_url(self) -> str:
        return (self.DATABASE_URL or self.DB_URL).strip()

    @property
    def timbracfdi_environment(self) -> str:
        env = (self.TIMBRACFDI_ENV or "sandbox").strip().lower()
        return env if env in {"sandbox", "production"} else "sandbox"

    @property
    def timbracfdi_active_base_url(self) -> str:
        if self.timbracfdi_environment == "production":
            return (self.TIMBRACFDI_PRODUCTION_BASE_URL or self.TIMBRACFDI_BASE_URL).strip()
        return (self.TIMBRACFDI_SANDBOX_BASE_URL or self.TIMBRACFDI_BASE_URL).strip()

    @property
    def timbracfdi_active_token(self) -> str:
        if self.timbracfdi_environment == "production":
            return (self.TIMBRACFDI_PRODUCTION_TOKEN or self.TIMBRACFDI_TOKEN or "").strip()
        return (self.TIMBRACFDI_SANDBOX_TOKEN or self.TIMBRACFDI_TOKEN or "").strip()

    @property
    def timbracfdi_sandbox_configured(self) -> bool:
        sandbox_base = (self.TIMBRACFDI_SANDBOX_BASE_URL or self.TIMBRACFDI_BASE_URL).strip()
        sandbox_token = (self.TIMBRACFDI_SANDBOX_TOKEN or self.TIMBRACFDI_TOKEN or "").strip()
        return bool(sandbox_base and sandbox_token)

    @property
    def timbracfdi_production_configured(self) -> bool:
        production_base = (self.TIMBRACFDI_PRODUCTION_BASE_URL or "").strip()
        production_token = (self.TIMBRACFDI_PRODUCTION_TOKEN or "").strip()
        return bool(production_base and production_token)


settings = Settings()

