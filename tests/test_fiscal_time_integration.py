"""Cruces sintéticos de la zona con CFDI y REP; no se contacta al PAC."""
import json
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock
from xml.etree import ElementTree as ET

import pytest
from fastapi import HTTPException
from app.api.routers import commercial_v1
from app.services import fiscal_time, payment_receipts
from app.services import timbracfdi_client
from app.services.fiscal_acts import digest
from test_fiscal_rules import draft
from test_billing_stamp_integration import CTX, db, block_network


@pytest.mark.parametrize('cp,expected', [
    ('11000', '2026-12-04T19:49:13'), ('22000', '2026-12-04T17:49:13'),
    ('32690', '2026-12-04T18:49:13'), ('32880', '2026-12-04T19:49:13'),
    ('77000', '2026-12-04T20:49:13'),
])
def test_new_invoice_uses_expedition_zone_and_leaves_zip_unchanged(monkeypatch, cp, expected):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 5, 1, 49, 13, tzinfo=timezone.utc).astimezone(tz)
    monkeypatch.setattr(fiscal_time, 'datetime', Clock)
    root = ET.fromstring(commercial_v1._build_cfdi_xml(draft(place_of_issue=cp)))
    assert root.get('LugarExpedicion') == cp
    assert root.get('Fecha') == expected


def test_unknown_expedition_cannot_generate_an_invoice():
    with pytest.raises(HTTPException) as error:
        commercial_v1._build_cfdi_xml(draft(place_of_issue='31001'))
    assert error.value.status_code == 422
    assert 'zona' in str(error.value.detail)


def test_unknown_zone_never_reserves_or_calls_the_provider(db, monkeypatch):
    value = draft(place_of_issue='31001')
    value.id = 'synthetic-draft'
    value.company_id = CTX.tenant_id
    for item in value.items: item.company_id = CTX.tenant_id
    db.add(value); db.commit()
    called = []
    monkeypatch.setattr(commercial_v1.timbracfdi_client, 'timbra_cfdi', lambda **kw: called.append(kw))
    with pytest.raises(HTTPException) as error:
        commercial_v1.stamp_billing_draft(value.id, commercial_v1.BillingDraftStampRequest(), None, CTX, db)
    assert error.value.status_code == 422 and 'zona' in str(error.value.detail)
    assert not called and value.stamp_status == 'not_sent'


def test_serialized_preparation_time_uses_creation_instant_and_expedition_zone():
    value = draft(place_of_issue='22000', created_at=datetime(2026, 12, 5, 1, 49, 13))
    response = commercial_v1._serialize_draft(value)
    assert response.place_of_issue_timezone == 'America/Tijuana'
    assert response.prepared_at_local == '2026-12-04T17:49:13'


def test_existing_payment_snapshot_keeps_legacy_evidence_but_detects_tampering():
    current = {'place': '32690', 'issued_at': '2026-12-05T01:49:13+00:00', 'uuid': 'synthetic'}
    old = {**current, 'issued_at': '2026-12-05T00:49:13+00:00'}
    assert payment_receipts._snapshot_matches(old, current)
    assert not payment_receipts._snapshot_matches({**old, 'uuid': 'changed'}, current)
    assert not payment_receipts._snapshot_matches({**old, 'issued_at': '2026-12-04T23:49:13+00:00'}, current)


def test_new_payment_receipt_uses_expedition_zone_for_both_dates():
    snapshot = {'place': '32690', 'uuid': '11111111-2222-4333-8444-555555555555',
        'emitter': {'Rfc':'AAA010101AAA', 'Nombre':'EMISOR', 'RegimenFiscal':'601'},
        'customer': {'Rfc':'BBB010101BBB', 'Nombre':'RECEPTOR', 'DomicilioFiscalReceptor':'01000', 'RegimenFiscalReceptor':'601'}}
    declaration = json.dumps({'invoice_snapshot': snapshot})
    payment = SimpleNamespace(declaration=declaration, declaration_hash=digest(declaration), id='synthetic',
        paid_at=datetime(2026, 12, 5, 0, 49, 13), amount=Decimal('58'), tax_base=Decimal('50'),
        tax_amount=Decimal('8'), payment_form='03', reference='TEST', sequence=1,
        balance_before=Decimal('116'), balance_after=Decimal('58'))
    root = ET.fromstring(payment_receipts.build_xml(payment, now=datetime(2026, 12, 5, 1, 49, 13, tzinfo=timezone.utc)))
    pago = root.find('c:Complemento/p:Pagos/p:Pago', payment_receipts.NS)
    assert root.get('Fecha') == '2026-12-04T18:49:13'
    assert pago.get('FechaPago') == '2026-12-04T17:49:13'


@pytest.mark.parametrize('environment,url', [
    ('production', 'https://timbracfdi33.mx'),
    ('sandbox', 'https://timbracfdi33.mx'),
    ('invalid', 'https://pruebas.timbracfdi33.mx'),
])
def test_rfc_probe_cannot_send_synthetic_cfdi_to_production(monkeypatch, environment, url):
    monkeypatch.setattr(timbracfdi_client.settings, 'TIMBRACFDI_ENV', environment)
    monkeypatch.setattr(timbracfdi_client.settings, 'TIMBRACFDI_USE_SOAP', False)
    monkeypatch.setattr(timbracfdi_client.settings, 'TIMBRACFDI_SANDBOX_BASE_URL', url)
    monkeypatch.setattr(timbracfdi_client.settings, 'TIMBRACFDI_PRODUCTION_BASE_URL', url)
    provider = Mock(); monkeypatch.setattr(timbracfdi_client, 'timbra_cfdi', provider)
    monkeypatch.setattr(timbracfdi_client, 'is_configured', lambda: True)
    result = timbracfdi_client.validate_rfc_via_pac('AAA010101AAA', 'SINTETICO', '01000', '601')
    assert result['pac_available'] is False
    provider.assert_not_called()
