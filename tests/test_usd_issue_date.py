"""El tipo de cambio no cruza el día local sin confirmación; sin PAC real."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import Mock
from xml.etree import ElementTree as ET

import pytest
from fastapi import HTTPException
from app.api.routers import commercial_v1 as api
from app.services import fiscal_time
from test_billing_stamp_integration import CTX, db, block_network
from test_fiscal_rules import draft


def usd_draft(db):
    value = draft(currency='USD', exchange_rate=Decimal('19.7268'), place_of_issue='11000')
    value.id = 'usd-synthetic'; value.company_id = CTX.tenant_id
    for item in value.items: item.company_id = CTX.tenant_id
    db.add(value); db.commit()
    return value


def test_xml_uses_same_local_date_as_confirmed_rate(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 5, 5, 30, tzinfo=timezone.utc).astimezone(tz)
    monkeypatch.setattr(fiscal_time, 'datetime', Clock)
    value = draft(currency='USD', exchange_rate=Decimal('19.7268'), place_of_issue='22000')
    root = ET.fromstring(api._build_cfdi_xml(value, expected_issue_date=date(2026, 12, 4)))
    assert root.get('Fecha') == '2026-12-04T21:30:00'
    with pytest.raises(HTTPException) as error:
        api._build_cfdi_xml(value, expected_issue_date=date(2026, 12, 5))
    assert error.value.status_code == 422
    assert error.value.detail['error_code'] == 'LOCAL_ISSUE_DATE_CHANGED'


@pytest.mark.parametrize('expected', [None, date(2026, 12, 5)])
def test_unconfirmed_or_wrong_rate_day_never_reserves_or_calls_pac(db, monkeypatch, expected):
    value = usd_draft(db)
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 5, 1, 49, 13, tzinfo=timezone.utc).astimezone(tz)
    monkeypatch.setattr(fiscal_time, 'datetime', Clock)
    provider = Mock(); monkeypatch.setattr(api.timbracfdi_client, 'timbra_cfdi', provider)
    with pytest.raises(HTTPException) as error:
        api.stamp_billing_draft(value.id, api.BillingDraftStampRequest(expected_issue_date=expected), None, CTX, db)
    assert error.value.status_code == 422
    if expected is not None:
        assert error.value.detail['error_code'] == 'LOCAL_ISSUE_DATE_CHANGED'
    assert value.stamp_status == 'not_sent'
    provider.assert_not_called()


def test_midnight_after_reservation_releases_without_pac(db, monkeypatch):
    value = usd_draft(db)
    zone = timezone(timedelta(hours=-6))
    instants = iter([datetime(2026, 12, 4, 23, 59, 59, tzinfo=zone), datetime(2026, 12, 5, 0, 0, 0, tzinfo=zone)])
    monkeypatch.setattr(fiscal_time, 'local_time', lambda cp, instant=None: next(instants))
    monkeypatch.setattr(api.sat_catalog, 'validate_pairs', lambda rows: {'valid':True, 'catalog':{'sourceSha256':'synthetic'}})
    provider = Mock(); monkeypatch.setattr(api.timbracfdi_client, 'timbra_cfdi', provider)
    with pytest.raises(HTTPException) as error:
        api.stamp_billing_draft(value.id, api.BillingDraftStampRequest(expected_issue_date=date(2026, 12, 4)), None, CTX, db)
    assert error.value.status_code == 422
    assert error.value.detail['error_code'] == 'LOCAL_ISSUE_DATE_CHANGED'
    db.refresh(value)
    assert value.stamp_status == 'not_sent'
    provider.assert_not_called()
