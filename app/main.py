"""
Punto de entrada principal — Digestor Fiscal API
"""
import asyncio
import contextlib
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.core.config import settings
from app.core.maintenance import FiscalMaintenanceMiddleware, validate_maintenance_auth
from app.core.production_security import validate_production_security
from app.core.upload_limits import BodyLimitMiddleware
from app.db.base import Base
from app.db.session import engine

# Importar modelos para que Alembic/Base los registre
import app.models.audit_log         # noqa: F401
import app.models.billing_payment  # noqa: F401
import app.models.sat_tracking_job  # noqa: F401
import app.models.billing_cancellation  # noqa: F401
import app.models.fiscal_revision  # noqa: F401
import app.models.commercial        # noqa: F401
import app.models.invoice_numbering  # noqa: F401
import app.models.csf              # noqa: F401
import app.models.document_job     # noqa: F401
import app.models.document_sync_event  # noqa: F401
import app.models.sucursal         # noqa: F401
import app.models.usuario          # noqa: F401
import app.models.evento           # noqa: F401
import app.models.user             # noqa: F401

from app.api.routers import audit_v1, backups, billing_v1, commercial_v1, csf, developer_portal, documents_v1, health, metrics_v1, upload, sync, sync_v1, telemetry as telemetry_router
from app.api.routers import auth_router, payments_v1, cancellations_v1, fiscal_revisions_v1
from app.api.routers import invoice_numbering_v1
from app.api.routers import receptor_validate, sat_catalogs_v1
from app.api.routers import sat_tracking_v1, production_cancellation_v1, cima_delivery_v1
from app.services import telemetry
from app.services.document_queue import document_queue
from app.services.outbound_delivery_service import outbound_delivery_worker
from app.services.sat_scheduler import sat_tracking_worker

# Capture once: middleware and lifespan must never disagree during this process.
FISCAL_MAINTENANCE = settings.FISCAL_MAINTENANCE_MODE
if FISCAL_MAINTENANCE:
    validate_maintenance_auth(settings.AUTH_CONNECTOR, settings.AUTH_ALLOW_ANONYMOUS)


async def _autopoll_loop():
    """Revisa alertas activas cada N segundos y notifica si las hay."""
    while True:
        await asyncio.sleep(settings.ALERTS_AUTOPOLL_SECONDS)
        active = telemetry.get_active_alerts()
        if active:
            telemetry.notify_alerts(active)


def _seed_initial_admin() -> None:
    """Crea el primer usuario admin si no existe ningún usuario en BD."""
    from app.db.session import SessionLocal
    from app.services.user_service import create_user, get_user_by_username
    from app.models.user import User

    db = SessionLocal()
    try:
        total = db.query(User).count()
        if total == 0:
            if settings.SEED_ADMIN_PASSWORD in ("", "admin1234"):
                raise RuntimeError("Set a unique SEED_ADMIN_PASSWORD before creating the first administrator")
            create_user(
                db,
                username=settings.SEED_ADMIN_USERNAME,
                password=settings.SEED_ADMIN_PASSWORD,
                tenant_id=settings.SEED_ADMIN_TENANT,
                role="superadmin",
            )
    finally:
        db.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    validate_production_security()
    if FISCAL_MAINTENANCE:
        # No create_all, seed, background task or worker shutdown side effects.
        yield
        return
    if engine.dialect.name != "sqlite":
        from sqlalchemy import inspect
        if not inspect(engine).has_table("billing_fiscal_acts"):
            raise RuntimeError("Apply reviewed fiscal-act migration before leaving maintenance")
        schema = inspect(engine)
        if ('numbering_managed' not in {column['name'] for column in schema.get_columns('billing_draft')}
                or not all(schema.has_table(name) for name in ('invoice_numbering', 'invoice_folio_reservations', 'invoice_numbering_events'))):
            raise RuntimeError('Apply reviewed invoice-numbering migration before deploying this version')
    if engine.dialect.name != "sqlite" and (settings.FISCAL_PPD_ENABLED or settings.FISCAL_CORRECTIONS_ENABLED):
        from sqlalchemy import inspect
        if not all(inspect(engine).has_table(name) for name in ("billing_payments", "billing_payment_receipts", "billing_payment_acts")):
            raise RuntimeError("Apply reviewed PPD migration before enabling payments")
    if engine.dialect.name != "sqlite" and (settings.FISCAL_PPD_ENABLED or settings.FISCAL_CANCELLATION_ENABLED or settings.FISCAL_CORRECTIONS_ENABLED):
        from sqlalchemy import inspect
        if not all(inspect(engine).has_table(name) for name in ('billing_cancellations', 'billing_cancellation_acts')):
            raise RuntimeError('Apply reviewed cancellation migration before enabling fiscal cycle')
    if engine.dialect.name != 'sqlite' and (settings.FISCAL_PPD_ENABLED or settings.FISCAL_CANCELLATION_ENABLED or settings.FISCAL_CORRECTIONS_ENABLED):
        from sqlalchemy import inspect
        if not all(inspect(engine).has_table(name) for name in ('billing_fiscal_revisions', 'billing_fiscal_revision_acts')):
            raise RuntimeError('Apply reviewed fiscal correction migration before enabling fiscal cycle')
    if settings.LIVE_CANCEL_ENABLED:
        from app.services.production_cancellation import assert_schema
        assert_schema(engine)
    if settings.CIMA_DELIVERY_ENABLED:
        from sqlalchemy import inspect
        if not inspect(engine).has_table('cima_delivery_events'):
            raise RuntimeError('Apply the reviewed CIMA delivery migration before activation')
    if settings.CIMA_DELIVERY_POLICY_ENABLED:
        from sqlalchemy import inspect
        if any(not inspect(engine).has_table(name) for name in (
                'cima_delivery_policies','cima_delivery_origins','cima_delivery_journal','cima_delivery_exceptions',
                'cima_delivery_creation_keys','cima_delivery_bindings',
                'cima_delivery_recovery','cima_delivery_recovery_scan','cima_delivery_recovery_attempts')):
            raise RuntimeError('Apply the reviewed CIMA policy migration before activation')
    if settings.SAT_TRACKING_AUTOPOLL and engine.dialect.name != 'sqlite':
        from sqlalchemy import inspect
        if not inspect(engine).has_table('sat_tracking_jobs'):
            raise RuntimeError('Apply reviewed SAT tracking migration before enabling periodic reads')
    # Crear tablas en modo dev (SQLite). En producción usar Alembic.
    if engine.dialect.name == 'sqlite':
        Base.metadata.create_all(bind=engine)

    # Seed del primer usuario admin si no existe ninguno
    _seed_initial_admin()

    await document_queue.start(settings.DOCUMENT_QUEUE_WORKERS)
    if settings.SYNC_OUTBOUND_AUTOPOLL:
        await outbound_delivery_worker.start()
    await sat_tracking_worker.start()

    task = None
    if settings.ALERTS_AUTOPOLL:
        task = asyncio.create_task(_autopoll_loop())

    yield

    if task:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    await sat_tracking_worker.stop()
    await document_queue.stop()
    if settings.SYNC_OUTBOUND_AUTOPOLL:
        await outbound_delivery_worker.stop()


app = FastAPI(
    title="Digestor Fiscal",
    description="API de ingestión, sync y telemetría de CSFs del SAT.",
    version=settings.SERVICE_VERSION,
    lifespan=lifespan,
)
app.add_middleware(FiscalMaintenanceMiddleware, enabled=FISCAL_MAINTENANCE)
app.add_middleware(BodyLimitMiddleware)

app.include_router(auth_router.router)
app.include_router(developer_portal.router)
app.include_router(health.router)
app.include_router(audit_v1.router)
app.include_router(backups.router)
app.include_router(billing_v1.router)
app.include_router(production_cancellation_v1.router)
app.include_router(commercial_v1.router)
app.include_router(invoice_numbering_v1.router)
app.include_router(payments_v1.router)
app.include_router(cancellations_v1.router)
app.include_router(sat_tracking_v1.router)
app.include_router(cima_delivery_v1.router)
app.include_router(fiscal_revisions_v1.router)
app.include_router(csf.router)
app.include_router(documents_v1.router)
app.include_router(metrics_v1.router)
app.include_router(upload.router)
app.include_router(sync.router)
app.include_router(sync_v1.router)
app.include_router(telemetry_router.router)
app.include_router(receptor_validate.router)
app.include_router(sat_catalogs_v1.router)

