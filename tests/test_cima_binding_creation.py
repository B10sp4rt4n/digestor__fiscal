"""Lost HTTP creation response: retry the real route without creating a new draft."""
import pytest
from fastapi import HTTPException
from sqlalchemy import text

from test_billing_stamp_integration import db as billing_db, CTX
from app.api.routers import commercial_v1 as api
from app.core.config import settings
from app.models.commercial import BillingDraft
from app.models.fiscal_act import FiscalAct
from app.models.user import User
from app.schemas.commercial import BillingDraftCreateRequest,CommercialOrigin
from test_cima_policy import ROOT,binding_body


@pytest.fixture
def prepared(billing_db,monkeypatch):
    db=billing_db
    User.__table__.create(db.bind)
    for filename in ('cima_delivery_policy.sql','cima_delivery_bindings.sql','cima_delivery_recovery.sql'):
        raw=(ROOT/'migrations'/filename).read_text()
        raw='\n'.join(line for line in raw.splitlines() if not line.lstrip().startswith('--'))
        raw=raw.replace('sequence BIGSERIAL UNIQUE NOT NULL,','sequence INTEGER PRIMARY KEY AUTOINCREMENT,')
        raw=raw.replace('PRIMARY KEY(company_id,source_reference)','UNIQUE(company_id,source_reference)')
        for statement in raw.split(';'):
            if statement.strip():db.execute(text(statement))
    db.execute(text('''INSERT INTO cima_delivery_policies VALUES
        (:company,'v1','cotiza','target','AAA010101AAA',:issuer,true,'2020-01-01','2099-01-01')'''),
        {'company':CTX.tenant_id,'issuer':CTX.user_id})
    db.add(User(username=CTX.user_id,tenant_id=CTX.tenant_id,role='operator',is_active=True,hashed_password='synthetic'))
    db.commit()
    monkeypatch.setattr(settings,'AUTH_CONNECTOR','jwt')
    monkeypatch.setattr(settings,'AUTH_ALLOW_ANONYMOUS',False)
    monkeypatch.setattr(settings,'CIMA_DELIVERY_POLICY_ENABLED',True)
    monkeypatch.setattr(settings,'FISCAL_NUMBERING_ENABLED',False)
    monkeypatch.setattr('requests.sessions.Session.request',lambda *a,**k:pytest.fail('Network forbidden'))
    body=BillingDraftCreateRequest(emitter_rfc='AAA010101AAA',commercial_origin=CommercialOrigin(
        cotiza_tenant_id='cotiza',proposal_id='proposal-new',revision_fingerprint='a'*64))
    return db,body


def test_lost_creation_response_reuses_one_draft_and_one_fiscal_audit(prepared):
    db,body=prepared
    first=api.create_billing_draft(body,CTX,db)
    # The first response disappears after its commit. Repeat the same HTTP payload.
    again=api.create_billing_draft(body,CTX,db)
    assert first.id==again.id
    assert db.query(BillingDraft).count()==1
    assert db.query(FiscalAct).count()==1
    assert db.execute(text('SELECT count(*) FROM cima_delivery_creation_keys')).scalar()==1


def test_changed_request_gets_another_draft_without_overwriting_the_first(prepared):
    db,body=prepared
    first=api.create_billing_draft(body,CTX,db)
    second=api.create_billing_draft(body.model_copy(update={'notes':'different request'}),CTX,db)
    assert first.id!=second.id and db.query(BillingDraft).count()==2


def test_edited_remote_draft_cannot_be_returned_as_the_original_request(prepared):
    db,body=prepared;first=api.create_billing_draft(body,CTX,db)
    draft=db.query(BillingDraft).filter_by(id=first.id).one();draft.currency='USD';db.commit()
    with pytest.raises(HTTPException):api.create_billing_draft(body,CTX,db)
    assert db.query(BillingDraft).count()==1


def test_confirmation_route_returns_same_receipt_without_emitting(prepared):
    db,body=prepared;draft=api.create_billing_draft(body,CTX,db)
    evidence=binding_body(draft.id)
    first=api.confirm_commercial_origin(draft.id,evidence,CTX,db)
    assert api.confirm_commercial_origin(draft.id,evidence,CTX,db)==first
    assert db.query(BillingDraft).one().stamp_status=='not_sent'
