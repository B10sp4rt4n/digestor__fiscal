"""Synthetic local policy/outbox tests; no PAC, bank or production connections."""
import base64
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.schemas.commercial import CommercialOrigin
from app.schemas.commercial import ConfirmCommercialBinding
from app.models.user import User
from app.services import cima_binding
from app.services import cima_policy as service

ROOT = Path(__file__).resolve().parents[1]


def xml(uuid, kind='I', replaces=None, rfc='AAA010101AAA'):
    relation = f'<c:CfdiRelacionados TipoRelacion="04"><c:CfdiRelacionado UUID="{replaces}"/></c:CfdiRelacionados>' if replaces else ''
    return (f'<c:Comprobante xmlns:c="http://www.sat.gob.mx/cfd/4" xmlns:t="http://www.sat.gob.mx/TimbreFiscalDigital" TipoDeComprobante="{kind}">'
        f'{relation}<c:Emisor Rfc="{rfc}"/><c:Receptor Rfc="BBB010101BBB"/>'
        f'<c:Complemento><t:TimbreFiscalDigital UUID="{uuid}"/></c:Complemento></c:Comprobante>').encode()


def encoded(raw):
    return base64.b64encode(raw).decode()


@pytest.fixture
def db(monkeypatch):
    engine = create_engine('sqlite:///:memory:')
    User.__table__.create(engine)
    with engine.begin() as c:
        # SQLite proves business/outbox behavior, not PostgreSQL locks or SQL compatibility.
        for name in ('cima_delivery_policy.sql', 'cima_delivery_bindings.sql', 'cima_delivery_events.sql','cima_delivery_recovery.sql'):
            sql = (ROOT/'migrations'/name).read_text()
            sql = '\n'.join(line for line in sql.splitlines() if not line.lstrip().startswith('--'))
            sql = sql.replace('sequence BIGSERIAL UNIQUE NOT NULL,', 'sequence INTEGER PRIMARY KEY AUTOINCREMENT,')
            sql = sql.replace('PRIMARY KEY(company_id,source_reference)', 'UNIQUE(company_id,source_reference)')
            sql = sql.replace('PRIMARY KEY(company_id,event_id)', 'UNIQUE(company_id,event_id)')
            sql = sql.replace("CHECK(payload_sha256 ~ '^[a-f0-9]{64}$')", 'CHECK(length(payload_sha256)=64)')
            sql = sql.replace('DEFAULT now()', 'DEFAULT CURRENT_TIMESTAMP')
            for statement in sql.split(';'):
                if statement.strip(): c.execute(text(statement))
        c.execute(text('''INSERT INTO cima_delivery_policies VALUES
            ('source','v1','cotiza','00000000-0000-0000-0000-000000000001','AAA010101AAA',
             'issuer',true,'2020-01-01','2099-01-01')'''))
    monkeypatch.setattr(settings, 'CIMA_DELIVERY_POLICY_ENABLED', True)
    monkeypatch.setattr(settings, 'AUTH_CONNECTOR', 'jwt')
    monkeypatch.setattr(settings, 'AUTH_ALLOW_ANONYMOUS', False)
    monkeypatch.setattr(settings, 'CIMA_DELIVERY_POLICY_SHADOW', False)
    monkeypatch.setattr(settings, 'TIMBRACFDI_ENV', 'production')
    monkeypatch.setattr(settings, 'CIMA_DELIVERY_TARGET_COMPANY_ID', '00000000-0000-0000-0000-000000000001')
    monkeypatch.setattr(settings, 'CIMA_DELIVERY_EMITTER_RFC', 'AAA010101AAA')
    with Session(engine) as session:
        session.add(User(username='issuer',tenant_id='source',role='operator',is_active=True,hashed_password='synthetic'))
        session.commit()
        yield session
    engine.dispose()


def binding_body(draft='future', **changes):
    event={'version':1,'type':'invoice_preparation_saved','tenantId':'cotiza','proposalId':'proposal-new',
        'draftId':draft,'input':{'itemsFingerprint':'a'*64},'emitter':{'rfc':'AAA010101AAA'},'actorUserId':'seller'}
    event.update(changes)
    raw=service.canonical(event);digest=hashlib.sha256(raw.encode()).hexdigest()
    return ConfirmCommercialBinding(event_id='ipr_'+digest,event_sha256=digest,event_payload=raw)


def origin(db, draft='future', tenant='cotiza', user='issuer', confirmed=True):
    service.register_origin(db, SimpleNamespace(company_id='source',id=draft,emitter_rfc='AAA010101AAA'),
        SimpleNamespace(tenant_id='source',user_id=user),
        CommercialOrigin(cotiza_tenant_id=tenant,proposal_id='proposal-new',revision_fingerprint='a'*64))
    if confirmed:
        cima_binding.confirm(db,SimpleNamespace(tenant_id='source',user_id='issuer',role='operator'),draft,binding_body(draft))


def capture(db, draft='future', uuid=None, reference=None, kind='I', replaces=None):
    uuid = uuid or str(uuid4())
    reference = reference or 'invoice:'+draft
    service.capture(db, 'source', draft, encoded(xml(uuid,kind,replaces)), reference)
    return uuid


def test_future_invoice_needs_no_draft_allowlist_and_replays_one_event(db):
    origin(db); uuid=capture(db)
    capture(db,uuid=uuid)
    result=service.poll(db,SimpleNamespace(tenant_id='source'))
    assert len(result['events'])==1
    event=result['events'][0]
    assert event['payload']['schema']=='cdc-cfdi/2'
    assert event['payload_sha256']==hashlib.sha256(service.canonical(event['payload']).encode()).hexdigest()
    assert event['payload']['commercial_origin']['proposal_id']=='proposal-new'
    assert service.poll(db,SimpleNamespace(tenant_id='source'))['events']==result['events']


@pytest.mark.parametrize('tenant,user',[('other','issuer'),('cotiza','intruder')])
def test_origin_cannot_select_another_tenant_or_principal(db,tenant,user):
    with pytest.raises(HTTPException):origin(db,tenant=tenant,user=user)
    assert db.execute(text('SELECT count(*) FROM cima_delivery_origins')).scalar()==0


def test_disabled_policy_never_registers_origin(db,monkeypatch):
    monkeypatch.setattr(settings,'CIMA_DELIVERY_POLICY_ENABLED',False)
    with pytest.raises(HTTPException):origin(db)
    capture(db)
    assert db.execute(text('SELECT count(*) FROM cima_delivery_journal')).scalar()==0


def test_missing_origin_is_visible_without_implicit_mapping(db):
    capture(db)
    assert db.execute(text('SELECT code FROM cima_delivery_exceptions')).scalar()=='commercial_origin_missing'
    assert db.execute(text('SELECT count(*) FROM cima_delivery_journal')).scalar()==0


def test_nonproduction_document_is_excluded(db,monkeypatch):
    origin(db);monkeypatch.setattr(settings,'TIMBRACFDI_ENV','sandbox');capture(db)
    assert db.execute(text('SELECT code FROM cima_delivery_exceptions')).scalar()=='nonproduction_document'
    assert db.execute(text('SELECT count(*) FROM cima_delivery_journal')).scalar()==0


def test_source_identity_conflict_does_not_overwrite_journal(db):
    origin(db);capture(db)
    with pytest.raises(HTTPException):capture(db)
    assert db.execute(text('SELECT count(*) FROM cima_delivery_journal')).scalar()==1


def test_document_and_outbox_rollback_together(db):
    origin(db);db.commit();capture(db);db.rollback()
    assert db.execute(text('SELECT count(*) FROM cima_delivery_journal')).scalar()==0


def test_substitution_preserves_original_and_relation(db):
    origin(db);old=capture(db)
    new=capture(db,reference='revision:1',replaces=old)
    events=service.poll(db,SimpleNamespace(tenant_id='source'))['events']
    assert {e['payload']['document_uuid'] for e in events}=={old,new}
    assert events[1]['payload']['replaces_uuids']==[old]
    assert all(not e['payload']['cancellation_confirmed'] for e in events)


def test_cancelled_rep_has_separate_event_and_keeps_original(db):
    origin(db);folio=capture(db,kind='P',reference='rep:1')
    row=SimpleNamespace(id='cancel1',company_id='source',document_uuid=folio,
        document_hash=hashlib.sha256(xml(folio,'P')).hexdigest(),status='cancelled',
        checked_at=datetime(2026,11,1,tzinfo=timezone.utc))
    service.capture_cancellation(db,row);service.capture_cancellation(db,row)
    events=service.poll(db,SimpleNamespace(tenant_id='source'))['events']
    assert len(events)==2
    assert events[0]['payload']['cancellation_confirmed'] is False
    assert events[1]['payload']['cancellation_confirmed'] is True
    assert events[0]['payload']['xml_base64']==events[1]['payload']['xml_base64']


def test_pending_or_unknown_cancel_does_not_change_document(db):
    origin(db);capture(db)
    service.capture_cancellation(db,SimpleNamespace(status='requested'))
    assert db.execute(text('SELECT count(*) FROM cima_delivery_journal')).scalar()==1


def test_revoked_policy_stops_poll_without_losing_journal(db):
    origin(db);capture(db)
    db.execute(text('UPDATE cima_delivery_policies SET enabled=false'));db.commit()
    with pytest.raises(HTTPException):service.poll(db,SimpleNamespace(tenant_id='source'))
    assert db.execute(text('SELECT count(*) FROM cima_delivery_journal')).scalar()==1


def test_pagination_passes_500_documents_without_allowlist_or_starvation(db):
    origin(db)
    for i in range(503):capture(db,reference='invoice:'+str(i))
    db.commit();cursor=0;seen=set()
    while True:
        result=service.poll(db,SimpleNamespace(tenant_id='source'),after=cursor)
        if not result['next_cursor']:break
        assert len(result['events'])<=5
        for event in result['events']:
            assert event['event_id'] not in seen
            seen.add(event['event_id'])
        cursor=result['next_cursor']
    assert len(seen)==503
    assert service.poll(db,SimpleNamespace(tenant_id='source'),after=cursor)['next_cursor']==0


def test_acknowledged_events_leave_pending_feed(db):
    origin(db);capture(db)
    event=service.poll(db,SimpleNamespace(tenant_id='source'))['events'][0]
    db.execute(text('UPDATE cima_delivery_events SET acknowledgement_json=:ack WHERE event_id=:event'),
        {'ack':'{}','event':event['event_id']});db.commit()
    assert service.poll(db,SimpleNamespace(tenant_id='source'))['events']==[]


def test_shadow_evaluates_without_delivering_or_acknowledging(db,monkeypatch):
    origin(db);capture(db)
    monkeypatch.setattr(settings,'CIMA_DELIVERY_POLICY_SHADOW',True)
    result=service.poll(db,SimpleNamespace(tenant_id='source'))
    assert result['mode']=='shadow' and result['events']==[] and result['captured_documents']==1
    assert result['candidates'][0]['eligible'] is True
    assert result['candidates'][0]['reasons'] == ['captured_under_current_policy']
    assert db.execute(text('SELECT count(*) FROM cima_delivery_events')).scalar()==0


def test_shadow_is_read_only_and_explains_ack_and_mapping(db, monkeypatch):
    origin(db); capture(db)
    event = service.poll(db, SimpleNamespace(tenant_id='source'))['events'][0]
    db.execute(text('UPDATE cima_delivery_events SET acknowledgement_json=:ack WHERE event_id=:event'),
               {'ack':'{}','event':event['event_id']})
    db.commit()
    monkeypatch.setattr(settings, 'CIMA_DELIVERY_POLICY_SHADOW', True)
    from app.services import cima_recovery
    def forbidden(*args, **kwargs):
        raise AssertionError('Shadow attempted mutation or recovery')
    monkeypatch.setattr(cima_recovery, 'drain', forbidden)
    monkeypatch.setattr(db, 'commit', forbidden)
    db.execute(text('PRAGMA query_only = ON'))
    result = service.poll(db, SimpleNamespace(tenant_id='source'))
    assert result['events'] == []
    assert result['candidates'][0]['eligible'] is False
    assert result['candidates'][0]['reasons'] == ['already_acknowledged']
    assert 'xml_base64' not in str(result) and 'event_payload' not in str(result)
    assert service.poll(db, SimpleNamespace(tenant_id='source'), after=result['next_cursor'])['candidates'] == []


def test_shadow_mapping_changes_exclude_and_scope_is_explicit(db, monkeypatch):
    origin(db); capture(db); db.commit()
    db.execute(text("UPDATE cima_delivery_policies SET cotiza_tenant_id='different'")); db.commit()
    monkeypatch.setattr(settings, 'CIMA_DELIVERY_POLICY_SHADOW', True)
    result = service.poll(db, SimpleNamespace(tenant_id='source'))
    assert result['candidates'][0]['reasons'] == ['cotiza_tenant_changed']
    assert result['candidates'][0]['eligible'] is False
    assert 'unprocessed_audits_not_evaluated' in result['scope']
    assert db.execute(text('SELECT count(*) FROM cima_delivery_events')).scalar() == 0


def test_shadow_current_policy_eligible_and_other_tenant_hidden(db, monkeypatch):
    origin(db); capture(db); db.commit()
    db.execute(text("UPDATE cima_delivery_journal SET company_id='other'")); db.commit()
    monkeypatch.setattr(settings, 'CIMA_DELIVERY_POLICY_SHADOW', True)
    result = service.poll(db, SimpleNamespace(tenant_id='source'))
    assert result['candidates'] == [] and result['captured_documents'] == 0
