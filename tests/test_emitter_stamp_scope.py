"""Authorized production stamp remains usable; foreign RFC never reaches PAC."""
from unittest.mock import Mock
import pytest
from fastapi import HTTPException

from test_billing_stamp_integration import db, seed, CTX, STAMPED_XML
from app.api.routers import commercial_v1 as api


@pytest.fixture(autouse=True)
def production_emitter(monkeypatch):
    monkeypatch.setattr(api.settings, "AUTH_CONNECTOR", "jwt")
    monkeypatch.setattr(api.settings, "TIMBRACFDI_ENV", "production")
    monkeypatch.setattr(api.settings, "FISCAL_EMITTER_AUTHORIZATIONS", {CTX.tenant_id: ["EKU9003173C9"]})


def test_existing_authorized_invoice_still_stamps_and_can_be_read(db, monkeypatch):
    seed(db)
    pac = Mock(return_value={"ok": True, "status_code": 200, "provider_response": {"Codigo": 0, "Xml": STAMPED_XML}})
    monkeypatch.setattr(api.timbracfdi_client, "timbra_cfdi", pac)
    response = api.stamp_billing_draft("synthetic-draft", api.BillingDraftStampRequest(), None, CTX, db)
    assert response.ok
    assert api.get_billing_draft_stamp_result("synthetic-draft", None, CTX, db)["stamp_status"] == "stamped"
    assert pac.call_count == 1


def test_other_emitter_does_not_reserve_or_change_the_draft(db, monkeypatch):
    invoice = seed(db, emitter_rfc="BBB010101BBB")
    pac = Mock(side_effect=AssertionError("PAC must not receive a foreign emitter"))
    monkeypatch.setattr(api.timbracfdi_client, "timbra_cfdi", pac)
    with pytest.raises(HTTPException) as error:
        api.stamp_billing_draft("synthetic-draft", api.BillingDraftStampRequest(), None, CTX, db)
    assert error.value.status_code == 403
    db.refresh(invoice)
    assert invoice.stamp_status == "not_sent" and invoice.stamped_at is None
    pac.assert_not_called()
