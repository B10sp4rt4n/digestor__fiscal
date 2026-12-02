"""Undiscovered fiscal audit evaluation is read-only and shares recovery rules."""
import hashlib
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from test_cima_policy import db,origin
from test_cima_delivery_recovery import make_audit
from app.services import cima_policy,cima_recovery,cima_shadow

CTX=SimpleNamespace(tenant_id='source')


def preview(db,kind='invoice',**kwargs):
    return cima_shadow.preview(db,CTX,kind,**kwargs)


def forbid_mutations(db,monkeypatch):
    db.execute(text('PRAGMA query_only = ON'))
    def forbidden(*args,**kwargs):
        pytest.fail('Shadow attempted a mutation or external call')
    monkeypatch.setattr(db,'commit',forbidden)
    monkeypatch.setattr(cima_recovery,'drain',forbidden)
    monkeypatch.setattr(cima_recovery,'discover',forbidden)
    monkeypatch.setattr(cima_policy,'persist',forbidden)
    monkeypatch.setattr('requests.sessions.Session.request',forbidden)


@pytest.mark.parametrize('kind',['invoice','rep','revision','cancellation'])
def test_all_fiscal_kinds_are_evaluated_before_discovery_without_writes(db,monkeypatch,kind):
    origin(db);event,_=make_audit(db,kind)
    assert db.execute(text('SELECT count(*) FROM cima_delivery_recovery')).scalar()==0
    forbid_mutations(db,monkeypatch)
    result=preview(db,kind)
    assert result['coverage']=='page_evaluated' and result['has_more'] is False
    candidate=result['candidates'][0]
    assert candidate['audit_id']==event and candidate['state']=='eligible'
    assert candidate['document_kind']==('P' if kind=='rep' else 'I')
    assert candidate['action']==('cancellation' if kind=='cancellation' else 'document')
    assert candidate['proposal_id']=='proposal-new'
    assert 'xml_base64' not in json.dumps(result) and 'event_payload' not in json.dumps(result)
    assert db.execute(text('SELECT count(*) FROM cima_delivery_recovery')).scalar()==0
    assert db.execute(text('SELECT count(*) FROM cima_delivery_events')).scalar()==0


def rewrite(db,event,mutate):
    raw=db.execute(text('SELECT payload FROM billing_fiscal_acts WHERE id=:id'),{'id':event}).scalar()
    data=json.loads(raw);mutate(data);raw=cima_policy.canonical(data)
    db.execute(text('UPDATE billing_fiscal_acts SET payload=:payload,content_hash=:hash WHERE id=:id'),
        {'id':event,'payload':raw,'hash':hashlib.sha256(raw.encode()).hexdigest()});db.commit()


@pytest.mark.parametrize('environment,state,reason',[
    ('sandbox','excluded','nonproduction_document'),('unverified','review','environment_unverified')])
def test_original_environment_controls_eligibility(db,environment,state,reason):
    origin(db);event,_=make_audit(db)
    rewrite(db,event,lambda data:data['delivery_intent'].update(environment=environment))
    item=preview(db)['candidates'][0]
    assert (item['state'],item['reason'])==(state,reason)


@pytest.mark.parametrize('binding,reason',[(True,'commercial_origin_missing'),(False,'commercial_binding_unconfirmed')])
def test_missing_commercial_evidence_is_review_without_exception_insert(db,binding,reason):
    if not binding:origin(db,confirmed=False)
    make_audit(db)
    candidate=preview(db)['candidates'][0]
    assert candidate['state']=='review' and candidate['reason']==reason
    assert db.execute(text('SELECT count(*) FROM cima_delivery_exceptions')).scalar()==0


def test_integrity_conflict_is_visible_without_rewriting_evidence(db):
    origin(db);event,raw=make_audit(db)
    db.execute(text('UPDATE billing_fiscal_acts SET payload=:raw WHERE id=:id'),{'raw':raw+' ','id':event});db.commit()
    assert preview(db)['candidates'][0]['reason']=='audit_integrity_conflict'
    assert db.execute(text('SELECT count(*) FROM cima_delivery_journal')).scalar()==0


def test_preview_and_materialization_have_identical_event_identity(db):
    origin(db);make_audit(db)
    candidate=preview(db)['candidates'][0]
    cima_recovery.drain(db,'source');db.commit()
    stored=db.execute(text('SELECT event_id,payload_sha256 FROM cima_delivery_journal')).first()
    assert tuple(stored)==(candidate['event_id'],candidate['payload_sha256'])
    item=preview(db)['candidates'][0]
    assert item['state']=='prepared' and item['eligible'] is False
    event=cima_policy.poll(db,CTX)['events'][0]
    db.execute(text('UPDATE cima_delivery_events SET acknowledgement_json=:ack WHERE event_id=:event'),
               {'ack':'{}','event':event['event_id']});db.commit()
    assert preview(db)['candidates'][0]['state']=='acknowledged'


def test_scope_pagination_and_late_commits_are_explicit(db):
    origin(db);make_audit(db,event_id='m')
    origin(db,draft='second');make_audit(db,draft='second',event_id='z')
    make_audit(db,company='foreign',draft='foreign',event_id='x')
    first=preview(db,limit=1)
    assert first['has_more'] and first['next_cursor']=='m'
    second=preview(db,limit=1,after=first['next_cursor'])
    assert second['has_more'] is False and second['next_cursor']=='z'
    origin(db,draft='late');make_audit(db,draft='late',event_id='a')
    assert preview(db,after='z')['candidates']==[]
    assert preview(db)['candidates'][0]['audit_id']=='a'
    assert len(preview(db)['candidates'])==3


def test_missing_source_and_nonfinal_audits_do_not_imply_no_pending(db):
    assert preview(db)['coverage']=='source_unavailable'
    origin(db);event,_=make_audit(db)
    rewrite(db,event,lambda data:data.update(state_after={'stamp_status':'processing'},delivery_intent=None))
    assert preview(db)['candidates'][0]['reason']=='invalid_fiscal_intent'


def test_disabled_or_mismatched_policy_blocks_preview(db,monkeypatch):
    monkeypatch.setattr(cima_policy.settings,'CIMA_DELIVERY_POLICY_ENABLED',False)
    with pytest.raises(HTTPException):preview(db)
    monkeypatch.setattr(cima_policy.settings,'CIMA_DELIVERY_POLICY_ENABLED',True)
    monkeypatch.setattr(cima_policy.settings,'CIMA_DELIVERY_TARGET_COMPANY_ID','foreign')
    with pytest.raises(HTTPException):preview(db)


def test_source_reference_collision_requires_review(db):
    origin(db);make_audit(db)
    cima_recovery.drain(db,'source');db.commit()
    db.execute(text("UPDATE cima_delivery_journal SET payload_sha256=:hash"),{'hash':'0'*64});db.commit()
    item=preview(db)['candidates'][0]
    assert item['state']=='review' and item['reason']=='cima_source_reference_conflict'


def test_substitution_preserves_explicit_relation_without_cancelling_original(db):
    import base64
    from uuid import uuid4
    from test_cima_policy import xml
    origin(db);event,_=make_audit(db)
    old=str(uuid4());new=str(uuid4());raw=xml(new,replaces=old)
    def substitute(data):
        encoded=base64.b64encode(raw).decode()
        data['delivery_intent'].update(xml_base64=encoded,encoded_sha256=hashlib.sha256(encoded.encode()).hexdigest())
        data['evidence_refs']['result_xml_sha256']=hashlib.sha256(raw).hexdigest()
    rewrite(db,event,substitute)
    candidate=preview(db)['candidates'][0]
    assert candidate['state']=='eligible' and candidate['replaces_uuids']==[old]
    assert candidate['document_uuid']==new and candidate['action']=='document'
    assert db.execute(text('SELECT count(*) FROM cima_delivery_journal')).scalar()==0


def test_cancellation_missing_original_is_a_dependency_not_an_implicit_import(db):
    origin(db);make_audit(db,'cancellation')
    db.execute(text('DELETE FROM cima_delivery_journal'));db.commit()
    item=preview(db,'cancellation')['candidates'][0]
    assert item['state']=='review' and item['reason']=='original_document_not_captured'


def test_original_xml_hash_conflict_blocks_preview(db):
    origin(db);event,_=make_audit(db)
    rewrite(db,event,lambda data:data['delivery_intent'].update(encoded_sha256='0'*64))
    assert preview(db)['candidates'][0]['reason']=='intent_xml_hash_mismatch'


@pytest.mark.parametrize('kwargs',[{'kind':'unknown'},{'limit':0},{'limit':True},{'limit':26},{'after':'a'*201}])
def test_invalid_pages_fail_before_scanning(db,kwargs):
    with pytest.raises(HTTPException):
        cima_shadow.preview(db,CTX,**{'kind':'invoice',**kwargs})


def test_same_document_uuid_with_different_content_is_not_a_new_copy(db):
    origin(db);make_audit(db)
    cima_recovery.drain(db,'source');db.commit()
    db.execute(text("UPDATE cima_delivery_journal SET source_reference='invoice:another',xml_sha256=:hash"),{'hash':'0'*64})
    db.commit()
    candidate=preview(db)['candidates'][0]
    assert candidate['state']=='review' and candidate['reason']=='document_uuid_content_conflict'
