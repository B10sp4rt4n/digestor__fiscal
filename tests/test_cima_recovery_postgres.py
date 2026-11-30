"""Real native locks and SQL failure recovery, disposable loopback PostgreSQL only."""
import base64
import hashlib
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from test_cima_binding_postgres import binding_pg
from test_cima_policy import ROOT,xml,binding_body
from test_billing_stamp_integration import CTX,pg_engine
from app.api.routers import commercial_v1 as api
from app.models.commercial import BillingDraft
from app.services import fiscal_acts,cima_recovery,cima_policy


@pytest.fixture
def recovery_pg(binding_pg,monkeypatch):
    engine,body=binding_pg
    with engine.begin() as conn:
        for statement in (ROOT/'migrations/cima_delivery_recovery.sql').read_text().split(';'):
            if statement.strip():conn.execute(text(statement))
    monkeypatch.setattr(cima_policy.settings,'TIMBRACFDI_ENV','production')
    with Session(engine) as db:
        draft_id=api.create_billing_draft(body,CTX,db).id
        api.confirm_commercial_origin(draft_id,binding_body(draft_id),CTX,db)
        draft=db.query(BillingDraft).filter_by(id=draft_id).one()
        before=fiscal_acts.state(draft);draft.stamp_status='processing'
        fiscal_acts.append(db,draft,CTX,'stamp_reserved',before)
        fiscal_acts.append(db,draft,CTX,'request_prepared',fiscal_acts.state(draft));db.commit()
        before=fiscal_acts.state(draft)
        raw=xml(str(uuid4()));draft.stamped_xml_base64=base64.b64encode(raw).decode()
        draft.stamp_status=draft.status='stamped';draft.stamped_at=datetime.now()
        fiscal_acts.append(db,draft,CTX,'stamp_confirmed',before,{'result_xml_sha256':hashlib.sha256(raw).hexdigest()});db.commit()
    return engine,draft_id


def test_two_recovery_connections_materialize_one_event_and_attempt(recovery_pg):
    engine,_=recovery_pg;barrier=Barrier(2)
    def run():
        with Session(engine) as db:
            barrier.wait(timeout=10)
            cima_recovery.drain(db,CTX.tenant_id);db.commit()
    with ThreadPoolExecutor(max_workers=2) as executor:list(executor.map(lambda _:run(),range(2)))
    with engine.connect() as conn:
        assert conn.execute(text('SELECT count(*) FROM cima_delivery_journal')).scalar()==1
        assert conn.execute(text('SELECT count(*) FROM cima_delivery_recovery_attempts')).scalar()==1


def test_native_sql_error_rolls_back_only_materialization_not_the_confirmed_invoice(recovery_pg):
    engine,draft=recovery_pg
    with engine.begin() as conn:conn.execute(text('ALTER TABLE cima_delivery_journal ADD CONSTRAINT synthetic_fail CHECK(false)'))
    with Session(engine) as db:
        assert cima_recovery.drain(db,CTX.tenant_id)=={'retry':1};db.commit()
        assert db.query(BillingDraft).filter_by(id=draft).one().stamp_status=='stamped'
    with engine.begin() as conn:
        conn.execute(text('ALTER TABLE cima_delivery_journal DROP CONSTRAINT synthetic_fail'))
        conn.execute(text("UPDATE cima_delivery_recovery SET next_at=now()-interval '1 minute'"))
    with Session(engine) as db:
        assert cima_recovery.drain(db,CTX.tenant_id)=={'materialized':1};db.commit()


def test_shadow_route_reads_undiscovered_audit_in_native_readonly_transaction(recovery_pg,monkeypatch):
    from app.api.routers.cima_delivery_v1 import shadow_audits,ShadowAuditPage
    from app.core.auth import SecurityContext
    from app.models.user import User
    from app.services import cima_shadow
    engine,draft=recovery_pg
    for key,value in {'CIMA_DELIVERY_ENABLED':True,'CIMA_DELIVERY_USERNAME':'shadow-reader',
        'CIMA_DELIVERY_COMPANY_ID':CTX.tenant_id,'CIMA_DELIVERY_TARGET_COMPANY_ID':'target',
        'CIMA_DELIVERY_EMITTER_RFC':'AAA010101AAA'}.items():monkeypatch.setattr(cima_policy.settings,key,value)
    with Session(engine) as db:
        for statement in (ROOT/'migrations/cima_delivery_events.sql').read_text().split(';'):
            if statement.strip():db.execute(text(statement))
        db.add(User(username='shadow-reader',tenant_id=CTX.tenant_id,role='viewer',is_active=True,hashed_password='synthetic'))
        db.commit()
    with Session(engine) as db:
        result=shadow_audits(ShadowAuditPage(audit_kind='invoice'),
            SecurityContext(tenant_id=CTX.tenant_id,user_id='shadow-reader',role='viewer'),db)
        assert db.execute(text('SHOW transaction_read_only')).scalar()=='on'
        assert db.execute(text('SHOW transaction_isolation')).scalar()=='repeatable read'
        eligible=[row for row in result['candidates'] if row['state']=='eligible']
        assert len(eligible)==1 and eligible[0]['subject_id']==draft
        predicted=eligible[0]
        for table in ('cima_delivery_journal','cima_delivery_events','cima_delivery_recovery',
                      'cima_delivery_recovery_scan','cima_delivery_recovery_attempts','cima_delivery_exceptions'):
            assert db.execute(text(f'SELECT count(*) FROM {table}')).scalar()==0
        db.rollback()
    with Session(engine) as db:
        cima_recovery.drain(db,CTX.tenant_id);db.commit()
        actual=db.execute(text('SELECT event_id,payload_sha256 FROM cima_delivery_journal')).first()
        assert (str(actual[0]),actual[1])==(predicted['event_id'],predicted['payload_sha256'])
        observed=cima_shadow.preview(db,CTX,'invoice')['candidates']
        assert next(row for row in observed if row['audit_id']==predicted['audit_id'])['state']=='prepared'
