"""Fiscal transport is independent of optional commercial provenance."""
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from test_cima_policy import db, origin
from test_cima_delivery_recovery import make_audit
from app.core.config import settings
from app.services import cima_policy, cima_recovery, cima_shadow


def test_verified_invoice_without_origin_is_delivered_once(db, monkeypatch):
    monkeypatch.setattr(settings, 'CIMA_DELIVERY_FISCAL_ONLY_ENABLED', True)
    audit_id, audit = make_audit(db)
    candidate = cima_shadow.preview(db, SimpleNamespace(tenant_id='source'), 'invoice')['candidates'][0]
    assert candidate['state'] == 'eligible'
    assert candidate['origin_type'] == 'fiscal_only'
    assert candidate['proposal_id'] is None
    assert cima_recovery.drain(db, 'source') == {'materialized': 1}
    db.commit()
    event = cima_policy.poll(db, SimpleNamespace(tenant_id='source'))['events'][0]
    payload = event['payload']
    assert payload['schema'] == 'cdc-cfdi/3'
    assert payload['fiscal_proof']['audit_id'] == audit_id
    assert payload['source_reference'] == 'invoice:future'
    assert 'commercial_origin' not in payload and 'commercial_binding' not in payload
    assert candidate['event_id'] == event['event_id']
    assert db.execute(text('SELECT payload FROM billing_fiscal_acts WHERE id=:id'), {'id':audit_id}).scalar() == audit
    cima_recovery.drain(db, 'source'); db.commit()
    assert db.execute(text('SELECT count(*) FROM cima_delivery_journal')).scalar() == 1


def test_verified_commercial_evidence_remains_preferred(db, monkeypatch):
    monkeypatch.setattr(settings, 'CIMA_DELIVERY_FISCAL_ONLY_ENABLED', True)
    origin(db); make_audit(db)
    cima_recovery.drain(db, 'source'); db.commit()
    event = cima_policy.poll(db, SimpleNamespace(tenant_id='source'))['events'][0]
    assert event['payload']['schema'] == 'cdc-cfdi/2'
    assert event['payload']['commercial_origin']['proposal_id'] == 'proposal-new'


@pytest.mark.parametrize('change,expected', [
    ('audit', 'audit_integrity_conflict'),
    ('xml', 'intent_xml_hash_mismatch'),
    ('environment', 'nonproduction_document'),
])
def test_unverified_fiscal_evidence_never_bypasses_policy(db, monkeypatch, change, expected):
    import hashlib
    monkeypatch.setattr(settings, 'CIMA_DELIVERY_FISCAL_ONLY_ENABLED', True)
    event_id, original = make_audit(db)
    if change == 'audit':
        raw = original + ' '
        db.execute(text('UPDATE billing_fiscal_acts SET payload=:raw WHERE id=:id'), {'raw':raw,'id':event_id})
    else:
        data = json.loads(original)
        if change == 'xml': data['delivery_intent']['encoded_sha256'] = '0' * 64
        else: data['delivery_intent']['environment'] = 'sandbox'
        raw = cima_policy.canonical(data)
        db.execute(text('UPDATE billing_fiscal_acts SET payload=:raw,content_hash=:hash WHERE id=:id'),
                   {'raw':raw,'hash':hashlib.sha256(raw.encode()).hexdigest(),'id':event_id})
    db.commit()
    result = cima_shadow.preview(db, SimpleNamespace(tenant_id='source'), 'invoice')['candidates'][0]
    assert result['reason'] == expected
    assert db.execute(text('SELECT count(*) FROM cima_delivery_journal')).scalar() == 0


def test_unconfirmed_link_does_not_hide_an_audited_invoice(db, monkeypatch):
    monkeypatch.setattr(settings, 'CIMA_DELIVERY_FISCAL_ONLY_ENABLED', True)
    origin(db, confirmed=False); make_audit(db)
    cima_recovery.drain(db, 'source'); db.commit()
    event = cima_policy.poll(db, SimpleNamespace(tenant_id='source'))['events'][0]
    assert event['payload']['schema'] == 'cdc-cfdi/3'
    assert 'commercial_origin' not in event['payload']


@pytest.mark.parametrize('kind,document_kind', [('invoice','I'),('rep','P'),('revision','I')])
def test_fiscal_only_supports_invoice_payment_and_substitution_intents(db, monkeypatch, kind, document_kind):
    monkeypatch.setattr(settings, 'CIMA_DELIVERY_FISCAL_ONLY_ENABLED', True)
    make_audit(db,kind)
    assert cima_recovery.drain(db, 'source') == {'materialized': 1}
    db.commit()
    event = cima_policy.poll(db, SimpleNamespace(tenant_id='source'))['events'][0]
    assert event['payload']['schema'] == 'cdc-cfdi/3'
    assert event['payload']['document_kind'] == document_kind
    assert event['payload']['fiscal_proof']['audit_kind'] == kind


def test_fiscal_only_requires_live_company_policy(db, monkeypatch):
    monkeypatch.setattr(settings, 'CIMA_DELIVERY_FISCAL_ONLY_ENABLED', True)
    make_audit(db)
    db.execute(text('UPDATE cima_delivery_policies SET enabled=false')); db.commit()
    with pytest.raises(Exception):
        cima_policy.poll(db, SimpleNamespace(tenant_id='source'))
    assert db.execute(text('SELECT count(*) FROM cima_delivery_journal')).scalar() == 0
