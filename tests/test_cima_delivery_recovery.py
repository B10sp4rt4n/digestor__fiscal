"""Fault injection on the journal: committed audit intents remain recoverable."""
import base64
import hashlib
import json
from datetime import datetime,timezone
from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy import text

from test_cima_policy import db,origin,xml
from app.services import cima_policy,cima_recovery
from test_billing_stamp_integration import db as billing_db,seed,CTX
from test_cima_policy import ROOT,binding_body
from app.api.routers import commercial_v1 as api
from app.models.user import User
from app.models.commercial import BillingDraft
from app.schemas.commercial import CommercialOrigin
from app.services import cima_binding


def make_audit(db,kind='invoice',draft='future',event_id=None,company='source'):
    event_id=event_id or str(uuid4());subject='subject-'+draft if kind!='invoice' else draft
    table,col=cima_recovery.SOURCES[kind]
    db.execute(text(f'''CREATE TABLE IF NOT EXISTS {table}
        (id TEXT PRIMARY KEY,company_id TEXT,{col} TEXT,sequence INTEGER,payload TEXT,content_hash TEXT)'''))
    raw=xml(str(uuid4()),kind='P' if kind=='rep' else 'I')
    if kind=='cancellation':
        folio=str(uuid4());raw=xml(folio)
        cima_policy.capture(db,company,draft,base64.b64encode(raw).decode(),'invoice:'+draft)
        row=SimpleNamespace(company_id=company,draft_id=draft,id=subject,status='cancelled',
            document_uuid=folio,document_hash=hashlib.sha256(raw).hexdigest(),checked_at=datetime(2026,11,1,tzinfo=timezone.utc))
        intent=cima_recovery.cancellation_intent(row)
    else:
        intent=cima_recovery.document_intent(company,draft,base64.b64encode(raw).decode(),
            {'invoice':'invoice:','rep':'rep:','revision':'revision:'}[kind]+subject,
            revision_id=subject if kind=='revision' else None)
    data={'event_id':event_id,'tenant_id':company,'sequence':1,'previous_hash':None,
          'delivery_intent':intent,'evidence_refs':{'result_xml_sha256':hashlib.sha256(raw).hexdigest()}}
    if kind in ('invoice','rep'):
        data.update(subject={'entity_id':subject},state_after={'stamp_status':'stamped'} if kind=='invoice' else 'stamped',
                    source_refs=['billing_draft:'+draft])
    elif kind=='revision':data.update(revision_id=subject,draft_id=draft,after='stamped',result_sha256=hashlib.sha256(raw).hexdigest())
    else:data.update(cancellation_id=subject,draft_id=draft,state_after='cancelled')
    payload=cima_policy.canonical(data)
    db.execute(text(f'''INSERT INTO {table}(id,company_id,{col},sequence,payload,content_hash)
        VALUES(:id,:company,:subject,1,:payload,:hash)'''),{'id':event_id,'company':company,'subject':subject,
        'payload':payload,'hash':hashlib.sha256(payload.encode()).hexdigest()})
    db.commit()
    return event_id,payload


def fail_journal(db,selective=False):
    condition=" WHEN NEW.source_reference='invoice:future'" if selective else ''
    db.execute(text('CREATE TRIGGER broken_journal BEFORE INSERT ON cima_delivery_journal'+condition+
        " BEGIN SELECT RAISE(ABORT,'synthetic failure with private detail'); END"));db.commit()


def due(db):
    db.execute(text("UPDATE cima_delivery_recovery SET next_at='2000-01-01'"));db.commit()


@pytest.mark.parametrize('kind',['invoice','rep','revision','cancellation'])
def test_committed_intents_of_all_document_types_materialize_without_network(db,monkeypatch,kind):
    monkeypatch.setattr('requests.sessions.Session.request',lambda *a,**k:pytest.fail('No fiscal or network call allowed'))
    origin(db);event,payload=make_audit(db,kind)
    summary=cima_recovery.drain(db,'source');db.commit()
    assert summary=={'materialized':1}
    table,_=cima_recovery.SOURCES[kind]
    assert db.execute(text(f'SELECT payload FROM {table} WHERE id=:id'),{'id':event}).scalar()==payload
    count=db.execute(text('SELECT count(*) FROM cima_delivery_journal')).scalar()
    cima_recovery.drain(db,'source');db.commit()
    assert db.execute(text('SELECT count(*) FROM cima_delivery_journal')).scalar()==count
    assert db.execute(text('SELECT count(*) FROM cima_delivery_recovery_attempts')).scalar()==1


def test_journal_failure_and_lost_worker_response_keep_original_audit_and_retry_identity(db):
    origin(db);event,payload=make_audit(db);fail_journal(db)
    assert cima_recovery.drain(db,'source')=={'retry':1};db.commit()
    assert db.execute(text('SELECT payload FROM billing_fiscal_acts WHERE id=:id'),{'id':event}).scalar()==payload
    assert db.execute(text('SELECT last_error FROM cima_delivery_recovery')).scalar()=='delivery_materialization_failed'
    db.execute(text('DROP TRIGGER broken_journal'));db.commit();due(db)
    assert cima_recovery.drain(db,'source')=={'materialized':1};db.commit()
    first=db.execute(text('SELECT event_id,payload_sha256 FROM cima_delivery_journal')).first()
    # The worker loses its response after commit. Another cycle does not create an event.
    cima_recovery.drain(db,'source');db.commit()
    assert db.execute(text('SELECT event_id,payload_sha256 FROM cima_delivery_journal')).all()==[first]
    attempts=db.execute(text('SELECT attempt,outcome,error_code FROM cima_delivery_recovery_attempts ORDER BY attempt')).all()
    assert attempts==[(1,'retry','delivery_materialization_failed'),(2,'materialized',None)]


def test_one_failed_item_does_not_rollback_another_document(db):
    origin(db);make_audit(db);origin(db,draft='other');make_audit(db,draft='other');fail_journal(db,selective=True)
    assert cima_recovery.drain(db,'source')=={'retry':1,'materialized':1};db.commit()
    assert db.execute(text('SELECT source_reference FROM cima_delivery_journal')).scalar()=='invoice:other'


def test_retry_exhaustion_is_visible_and_authorized_requeue_keeps_attempt_history(db):
    origin(db);event,_=make_audit(db);fail_journal(db)
    for _ in range(5):due(db);cima_recovery.drain(db,'source');db.commit()
    assert db.execute(text('SELECT state,attempts FROM cima_delivery_recovery')).first()==('review',5)
    with pytest.raises(HTTPException):
        cima_recovery.retry_review(db,SimpleNamespace(tenant_id='source',user_id='intruder',role='operator'),'invoice',event)
    db.rollback();db.execute(text('DROP TRIGGER broken_journal'));db.commit()
    ctx=SimpleNamespace(tenant_id='source',user_id='issuer',role='operator')
    assert cima_recovery.retry_review(db,ctx,'invoice',event)['requeued'];db.commit()
    assert cima_recovery.drain(db,'source')=={'materialized':1};db.commit()
    assert db.execute(text('SELECT count(*) FROM cima_delivery_recovery_attempts')).scalar()==6


def test_audit_tampering_blocks_recovery_without_rewriting_the_record(db):
    origin(db);event,payload=make_audit(db)
    cima_recovery.discover(db,'source');db.commit()
    db.execute(text('UPDATE billing_fiscal_acts SET payload=:payload WHERE id=:id'),{'id':event,'payload':payload+' '});db.commit()
    assert cima_recovery.drain(db,'source')=={'retry':1};db.commit()
    assert db.execute(text('SELECT last_error FROM cima_delivery_recovery')).scalar()=='audit_integrity_conflict'
    assert db.execute(text('SELECT count(*) FROM cima_delivery_journal')).scalar()==0


@pytest.mark.parametrize('original,current,expected',[('sandbox','production','retry'),('production','sandbox','materialized')])
def test_recovery_uses_the_audited_environment_not_current_configuration(db,monkeypatch,original,current,expected):
    origin(db);monkeypatch.setattr(cima_policy.settings,'TIMBRACFDI_ENV',original)
    make_audit(db);monkeypatch.setattr(cima_policy.settings,'TIMBRACFDI_ENV',current)
    assert cima_recovery.drain(db,'source')=={expected:1};db.commit()


def test_late_commit_before_the_scan_cursor_is_found_on_next_lap(db):
    origin(db);make_audit(db,event_id='z');cima_recovery.drain(db,'source');db.commit()
    origin(db,draft='other');make_audit(db,draft='other',event_id='a')
    cima_recovery.drain(db,'source');db.commit()  # Exhaust current lap and reset cursor.
    assert cima_recovery.drain(db,'source')=={'materialized':2};db.commit()


def test_company_scope_never_discovers_another_tenants_audit(db):
    origin(db);make_audit(db,company='other-company')
    assert cima_recovery.drain(db,'source')=={}
    assert db.execute(text('SELECT count(*) FROM cima_delivery_recovery')).scalar()==0


@pytest.fixture
def issued_setup(billing_db,monkeypatch):
    db=billing_db
    monkeypatch.setattr(api.settings, 'FISCAL_EMITTER_AUTHORIZATIONS', {CTX.tenant_id: ['EKU9003173C9']})
    User.__table__.create(db.connection())
    for name in ('cima_delivery_policy.sql','cima_delivery_bindings.sql','cima_delivery_recovery.sql'):
        sql=(ROOT/'migrations'/name).read_text()
        sql='\n'.join(line for line in sql.splitlines() if not line.lstrip().startswith('--'))
        sql=sql.replace('sequence BIGSERIAL UNIQUE NOT NULL,','sequence INTEGER PRIMARY KEY AUTOINCREMENT,')
        sql=sql.replace('PRIMARY KEY(company_id,source_reference)','UNIQUE(company_id,source_reference)')
        for statement in sql.split(';'):
            if statement.strip():db.execute(text(statement))
    invoice=seed(db)
    db.execute(text('''INSERT INTO cima_delivery_policies VALUES(:company,'v1','cotiza','target',
        :rfc,:issuer,true,'2020-01-01','2099-01-01')'''),
        {'company':CTX.tenant_id,'issuer':CTX.user_id,'rfc':invoice.emitter_rfc})
    db.add(User(username=CTX.user_id,tenant_id=CTX.tenant_id,role='operator',is_active=True,hashed_password='synthetic'))
    db.commit()
    for key,value in {'AUTH_CONNECTOR':'jwt','AUTH_ALLOW_ANONYMOUS':False,
        'CIMA_DELIVERY_POLICY_ENABLED':True,'TIMBRACFDI_ENV':'production','FISCAL_NUMBERING_ENABLED':False}.items():
        monkeypatch.setattr(cima_policy.settings,key,value)
    cima_policy.register_origin(db,invoice,CTX,CommercialOrigin(cotiza_tenant_id='cotiza',
        proposal_id='proposal-new',revision_fingerprint='a'*64))
    cima_binding.confirm(db,CTX,invoice.id,binding_body(invoice.id,emitter={'rfc':invoice.emitter_rfc}));db.commit()
    folio=str(uuid4())
    xml=api._build_cfdi_xml(invoice).replace('</cfdi:Comprobante>',
        '<cfdi:Complemento xmlns:t="http://www.sat.gob.mx/TimbreFiscalDigital">'
        f'<t:TimbreFiscalDigital UUID="{folio}"/></cfdi:Complemento></cfdi:Comprobante>')
    pac=Mock(return_value={'ok':True,'status_code':200,'provider_response':{'Codigo':0,'Xml':xml}})
    monkeypatch.setattr(api.timbracfdi_client,'timbra_cfdi',pac)
    monkeypatch.setattr('requests.sessions.Session.request',lambda *a,**k:pytest.fail('External network forbidden'))
    return db,invoice.id,folio,pac


def test_confirmed_stamp_survives_a_broken_journal_then_delivers_without_reissuing(issued_setup):
    db,draft,folio,pac=issued_setup
    fail_journal(db)
    assert api.stamp_billing_draft(draft,api.BillingDraftStampRequest(),None,CTX,db).ok
    assert db.query(BillingDraft).filter_by(id=draft).one().stamp_status=='stamped'
    assert cima_recovery.drain(db,CTX.tenant_id)=={'retry':1};db.commit()
    db.expire_all()
    invoice=db.query(BillingDraft).filter_by(id=draft).one()
    assert invoice.stamp_status=='stamped'
    assert api.timbracfdi_client.extract_stamp_uuid(base64.b64decode(invoice.stamped_xml_base64).decode())==folio
    db.execute(text('DROP TRIGGER broken_journal'));db.commit();due(db)
    assert cima_recovery.drain(db,CTX.tenant_id)=={'materialized':1};db.commit()
    assert db.execute(text('SELECT document_uuid FROM cima_delivery_journal')).scalar()==folio
    with pytest.raises(HTTPException):api.stamp_billing_draft(draft,api.BillingDraftStampRequest(),None,CTX,db)
    assert pac.call_count==1


def test_failure_of_the_fiscal_commit_itself_stays_protected_and_does_not_claim_delivery(issued_setup):
    db,draft,_,pac=issued_setup
    db.execute(text('''CREATE TRIGGER fail_confirmation BEFORE INSERT ON billing_fiscal_acts
        WHEN json_extract(NEW.payload,'$.action_or_state')='fiscal.stamp_confirmed'
        BEGIN SELECT RAISE(ABORT,'synthetic fiscal commit failure'); END'''));db.commit()
    with pytest.raises(IntegrityError):api.stamp_billing_draft(draft,api.BillingDraftStampRequest(),None,CTX,db)
    db.rollback()
    invoice=db.query(BillingDraft).filter_by(id=draft).one()
    assert invoice.stamp_status=='processing' and not invoice.stamped_xml_base64
    with pytest.raises(HTTPException):api.stamp_billing_draft(draft,api.BillingDraftStampRequest(),None,CTX,db)
    assert pac.call_count==1
    assert cima_recovery.drain(db,CTX.tenant_id)=={}


@pytest.mark.parametrize('original,current,expected',[('production','sandbox','materialized'),('sandbox','production','retry')])
def test_transport_environment_is_recorded_before_the_provider_response(issued_setup,monkeypatch,original,current,expected):
    db,draft,_,pac=issued_setup
    monkeypatch.setattr(cima_policy.settings,'TIMBRACFDI_ENV',original)
    response=pac.return_value
    def changed_configuration(**kwargs):
        monkeypatch.setattr(cima_policy.settings,'TIMBRACFDI_ENV',current)
        return response
    pac.side_effect=changed_configuration
    assert api.stamp_billing_draft(draft,api.BillingDraftStampRequest(),None,CTX,db).ok
    assert cima_recovery.drain(db,CTX.tenant_id)=={expected:1};db.commit()
    assert pac.call_count==1
