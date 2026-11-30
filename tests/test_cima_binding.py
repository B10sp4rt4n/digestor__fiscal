"""Durable handshake and idempotent creation, synthetic data and zero PAC calls."""
import hashlib
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from test_cima_policy import db, origin, capture, binding_body, ROOT
from app.services import cima_binding as binding, cima_policy
from app.models.user import User

CTX=SimpleNamespace(tenant_id='source',user_id='issuer',role='operator')


def test_unconfirmed_origin_is_not_eligible_and_cannot_stamp(db):
    origin(db,confirmed=False);capture(db)
    assert db.execute(text('SELECT count(*) FROM cima_delivery_journal')).scalar()==0
    assert db.execute(text('SELECT code FROM cima_delivery_exceptions')).scalar()=='commercial_binding_unconfirmed'
    with pytest.raises(HTTPException) as e:binding.assert_confirmed(db,'source','future')
    assert e.value.detail=='cima_binding_confirmation_pending'


def test_confirmation_survives_lost_response_and_replays_same_receipt(db):
    origin(db,confirmed=False);db.commit()
    first=binding.confirm(db,CTX,'future',binding_body());db.commit()
    second=binding.confirm(db,CTX,'future',binding_body());db.commit()
    assert second==first
    assert db.execute(text('SELECT count(*) FROM cima_delivery_bindings')).scalar()==1
    binding.assert_confirmed(db,'source','future')
    capture(db)
    payload=json.loads(db.execute(text('SELECT payload_json FROM cima_delivery_journal')).scalar())
    assert payload['commercial_binding']['event_id']==first['event_id']


@pytest.mark.parametrize('change',[{'tenantId':'other'},{'proposalId':'other'},{'draftId':'other'},
    {'input':{'itemsFingerprint':'b'*64}},{'emitter':{'rfc':'OTHER'}},{'type':'not_a_saved_link'}])
def test_cannot_confirm_other_company_document_or_revision(db,change):
    origin(db,confirmed=False)
    with pytest.raises(HTTPException):binding.confirm(db,CTX,'future',binding_body(**change))
    assert db.execute(text('SELECT count(*) FROM cima_delivery_bindings')).scalar()==0


def test_corrupt_evidence_does_not_confirm(db):
    origin(db,confirmed=False);body=binding_body()
    body.event_payload+=' '
    with pytest.raises(HTTPException):binding.confirm(db,CTX,'future',body)


def test_revocation_blocks_replay_even_after_a_prior_confirmation(db):
    origin(db)
    user=db.query(User).filter_by(username='issuer').one();user.is_active=False;db.flush()
    with pytest.raises(HTTPException):binding.confirm(db,CTX,'future',binding_body())


def test_binding_rolls_back_if_local_receipt_does_not_commit(db):
    origin(db,confirmed=False);db.commit()
    binding.confirm(db,CTX,'future',binding_body());db.rollback()
    assert db.execute(text('SELECT count(*) FROM cima_delivery_bindings')).scalar()==0


@pytest.mark.parametrize('body_change',[{}, {'notes':'new terms'}])
def test_creation_key_reuses_identical_request_and_separates_changed_input(db,body_change):
    from app.schemas.commercial import BillingDraftCreateRequest,CommercialOrigin
    from app.models.commercial import BillingDraft
    body=BillingDraftCreateRequest(emitter_rfc='AAA010101AAA',commercial_origin=CommercialOrigin(
        cotiza_tenant_id='cotiza',proposal_id='proposal-new',revision_fingerprint='a'*64))
    first,key=binding.reserve_creation(db,CTX,'source',body)
    assert key is None
    origin(db,confirmed=False)
    draft=BillingDraft(id='future',company_id='source',items=[])
    binding.register_creation(db,'source',draft,first);db.commit()
    again=body.model_copy(update=body_change)
    second,existing=binding.reserve_creation(db,CTX,'source',again)
    assert (existing=='future' and second==first) if not body_change else (existing is None and second!=first)


def test_creation_and_origin_are_not_left_behind_on_rollback(db):
    from app.models.commercial import BillingDraft
    origin(db,confirmed=False)
    binding.register_creation(db,'source',BillingDraft(id='future',company_id='source',items=[]),'a'*64)
    db.rollback()
    assert db.execute(text('SELECT count(*) FROM cima_delivery_creation_keys')).scalar()==0
    assert db.execute(text('SELECT count(*) FROM cima_delivery_origins')).scalar()==0


def test_managed_folio_assignment_does_not_change_the_bound_commercial_content(db):
    from app.models.commercial import BillingDraft
    origin(db,confirmed=False)
    draft=BillingDraft(id='future',company_id='source',items=[],numbering_managed=True,
        series='',folio='temporary',stamp_status='not_sent')
    binding.register_creation(db,'source',draft,'a'*64)
    draft.series='AF';draft.folio='111'
    binding.verify_reused_creation(db,'source',draft,'a'*64)
    draft.currency='USD'
    with pytest.raises(HTTPException):binding.verify_reused_creation(db,'source',draft,'a'*64)
