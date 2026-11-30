"""Two real connections. Only the named disposable loopback PostgreSQL is allowed."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from test_billing_stamp_integration import pg_engine, CTX
from test_cima_policy import ROOT,binding_body
from app.api.routers import commercial_v1 as api
from app.core.config import settings
from app.models.user import User
from app.schemas.commercial import BillingDraftCreateRequest,CommercialOrigin


@pytest.fixture
def binding_pg(pg_engine,monkeypatch):
    User.__table__.create(pg_engine)
    with pg_engine.begin() as conn:
        for filename in ('cima_delivery_policy.sql','cima_delivery_bindings.sql'):
            raw=(ROOT/'migrations'/filename).read_text()
            raw='\n'.join(line for line in raw.splitlines() if not line.lstrip().startswith('--'))
            for statement in raw.split(';'):
                if statement.strip():conn.execute(text(statement))
        conn.execute(text('''INSERT INTO cima_delivery_policies VALUES
            (:company,'v1','cotiza','target','AAA010101AAA',:issuer,true,
             now()-interval '1 day',now()+interval '1 day')'''),
            {'company':CTX.tenant_id,'issuer':CTX.user_id})
    with Session(pg_engine) as db:
        db.add(User(username=CTX.user_id,tenant_id=CTX.tenant_id,role='operator',is_active=True,hashed_password='synthetic'))
        db.commit()
    monkeypatch.setattr(settings,'AUTH_CONNECTOR','jwt')
    monkeypatch.setattr(settings,'AUTH_ALLOW_ANONYMOUS',False)
    monkeypatch.setattr(settings,'CIMA_DELIVERY_POLICY_ENABLED',True)
    monkeypatch.setattr(settings,'FISCAL_NUMBERING_ENABLED',False)
    monkeypatch.setattr('requests.sessions.Session.request',lambda *a,**k:pytest.fail('Network forbidden'))
    body=BillingDraftCreateRequest(emitter_rfc='AAA010101AAA',commercial_origin=CommercialOrigin(
        cotiza_tenant_id='cotiza',proposal_id='proposal-new',revision_fingerprint='a'*64))
    return pg_engine,body


def test_two_connections_create_only_one_origin_draft(binding_pg):
    engine,body=binding_pg;barrier=Barrier(2)
    def create():
        with Session(engine) as db:
            barrier.wait(timeout=10)
            return api.create_billing_draft(body,CTX,db).id
    with ThreadPoolExecutor(max_workers=2) as executor:
        ids=list(executor.map(lambda _:create(),range(2)))
    assert ids[0]==ids[1]
    with engine.connect() as conn:
        assert conn.execute(text('SELECT count(*) FROM cima_delivery_origins')).scalar()==1
        assert conn.execute(text('SELECT count(*) FROM cima_delivery_creation_keys')).scalar()==1


def test_concurrent_confirmation_returns_one_stable_receipt(binding_pg):
    engine,body=binding_pg
    with Session(engine) as db:draft=api.create_billing_draft(body,CTX,db).id
    barrier=Barrier(2)
    def confirm():
        with Session(engine) as db:
            barrier.wait(timeout=10)
            return api.confirm_commercial_origin(draft,binding_body(draft),CTX,db)
    with ThreadPoolExecutor(max_workers=2) as executor:
        receipts=list(executor.map(lambda _:confirm(),range(2)))
    assert receipts[0]==receipts[1]
    with engine.connect() as conn:
        assert conn.execute(text('SELECT count(*) FROM cima_delivery_bindings')).scalar()==1
