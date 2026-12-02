"""USD invoices and MXN deposits at separate rates; no external calls."""
import base64
from decimal import Decimal
from xml.etree import ElementTree as ET
from unittest.mock import Mock
import pytest
from fastapi import HTTPException
from test_fiscal_rules import draft
from test_payment_cycle import db, no_network, body, accepted
from test_billing_stamp_integration import CTX
from app.api.routers import commercial_v1 as commercial, payments_v1 as api
from app.services import payment_receipts as svc, fiscal_acts
from app.services.payment_currency import usd_application
from app.services.rep_validation import validate

def seed_usd(db):
    from datetime import datetime, timedelta, timezone
    value = draft(currency='USD', exchange_rate=Decimal('19.726800'), payment_method='PPD', payment_form='99')
    value.id = 'usd-invoice'; value.company_id = CTX.tenant_id; value.items[0].company_id = CTX.tenant_id
    root = ET.fromstring(commercial._build_cfdi_xml(value))
    root.set('Fecha', (datetime.now(timezone.utc)-timedelta(days=3)).astimezone(svc.LOCAL).strftime('%Y-%m-%dT%H:%M:%S'))
    ET.SubElement(ET.SubElement(root,'{'+svc.CFDI+'}Complemento'),'{http://www.sat.gob.mx/TimbreFiscalDigital}TimbreFiscalDigital',{'UUID':'11111111-2222-4333-8444-555555555555'})
    value.stamped_xml_base64 = base64.b64encode(ET.tostring(root)).decode()
    value.status = value.stamp_status = 'stamped'
    db.add(value); db.commit(); return value

def test_usd_xml_keeps_amounts_and_rate_is_integrity_bound():
    value = draft(currency='USD', exchange_rate=Decimal('19.726800'))
    root = ET.fromstring(commercial._build_cfdi_xml(value))
    assert root.get('Moneda') == 'USD' and root.get('TipoCambio') == '19.726800'
    assert root.get('SubTotal') == '100.00' and root.get('Total') == '116.00'
    original = fiscal_acts.draft_digest(value); value.exchange_rate = Decimal('20.000000')
    assert fiscal_acts.draft_digest(value) != original

def test_mxn_deposits_at_different_rates_close_usd_balance_with_valid_rep(db, monkeypatch):
    value = seed_usd(db); pac = Mock(side_effect=accepted); monkeypatch.setattr(api.pac, 'timbra_cfdi', pac)
    a = api.register_payment(value.id, body('1160.00', 'deposit-a', exchange_rate='20'), CTX, db)
    assert a['amount'] == '58.00' and a['received_amount'] == '1160.00'
    preliminary = api.prepare_receipt(value.id, a['id'], CTX, db)
    xml = base64.b64decode(preliminary['xml_base64']).decode(); assert validate(xml)['valid']
    root = ET.fromstring(xml); pago = root.find('c:Complemento/p:Pagos/p:Pago', svc.NS)
    doc = pago.find('p:DoctoRelacionado', svc.NS)
    assert pago.get('MonedaP') == 'MXN' and pago.get('Monto') == '1160.00'
    assert doc.get('MonedaDR') == 'USD' and doc.get('EquivalenciaDR') == '0.0500000000'
    assert doc.get('ImpPagado') == '58.00' and doc.get('ImpSaldoInsoluto') == '58.00'
    assert api.stamp_receipt(value.id, a['id'], CTX, db)['ok']
    b = api.register_payment(value.id, body('1218.00', 'deposit-b', exchange_rate='21'), CTX, db)
    assert b['amount'] == '58.00' and api.stamp_receipt(value.id, b['id'], CTX, db)['ok']
    summary = api.list_payments(value.id, CTX, db)
    assert summary['currency'] == 'USD' and summary['balance'] == '0.00' and summary['fiscal_complete']
    assert pac.call_count == 2

def test_usd_deposit_requires_own_rate_and_retries_bind_rate(db):
    value = seed_usd(db)
    with pytest.raises(HTTPException): api.register_payment(value.id, body('1160.00'), CTX, db)
    request = body('1160.00', 'same-deposit', exchange_rate='20')
    a = api.register_payment(value.id, request, CTX, db)
    assert api.register_payment(value.id, request, CTX, db)['id'] == a['id']
    with pytest.raises(HTTPException): api.register_payment(value.id, request.model_copy(update={'exchange_rate':Decimal(21)}), CTX, db)
    with pytest.raises(HTTPException): api.register_payment(value.id, body('5000.00', exchange_rate='20'), CTX, db)

@pytest.mark.parametrize('received,rate', [('100.00','19.6533'), ('0.20','20'), ('12345.67','19.7268')])
def test_equivalence_keeps_cent_application(received,rate):
    result = usd_application(received,rate)
    assert (Decimal(received)*Decimal(result['equivalence_dr'])).quantize(Decimal('.01')) == Decimal(result['amount'])
