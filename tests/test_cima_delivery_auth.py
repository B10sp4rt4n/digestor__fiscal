from datetime import datetime,timedelta,timezone
from uuid import uuid4

import pytest
from fastapi import HTTPException,Request
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import ValidationError

from app.core import auth
from app.core.config import settings
from app.api.routers.cima_delivery_v1 import Receipt


def test_delivery_service_principal_cannot_read_generic_fiscal_endpoints(monkeypatch):
    monkeypatch.setattr(settings,'AUTH_CONNECTOR','jwt')
    monkeypatch.setattr(settings,'CIMA_DELIVERY_USERNAME','cima-reader')
    ctx=auth.SecurityContext('company-a','cima-reader','viewer')
    monkeypatch.setattr(auth,'_context_from_jwt',lambda _:ctx)
    monkeypatch.setattr(auth,'_active_user_context',lambda current, db: current)
    credentials=HTTPAuthorizationCredentials(scheme='Bearer',credentials='synthetic')
    denied=Request({'type':'http','path':'/v1/billing/drafts','headers':[]})
    with pytest.raises(HTTPException) as error:auth.get_security_context(denied,credentials)
    assert error.value.status_code==403
    allowed=Request({'type':'http','path':'/v1/cima/deliveries/poll','headers':[]})
    assert auth.get_security_context(allowed,credentials)==ctx
    ctx.user_id='normal-viewer'
    assert auth.get_security_context(denied,credentials)==ctx


@pytest.mark.parametrize('observed',[datetime(2026,1,1),datetime.now(timezone.utc)+timedelta(days=1)])
def test_receipt_rejects_naive_or_future_observation(observed):
    with pytest.raises(ValidationError):
        Receipt(event_id=uuid4(),payload_sha256='a'*64,receipt_id=uuid4(),company_id=uuid4(),
                document_uuid=uuid4(),received_at=observed,result='imported')
