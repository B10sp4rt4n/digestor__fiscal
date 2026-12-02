from datetime import datetime,timezone
from uuid import UUID
from fastapi import APIRouter,Depends
from pydantic import BaseModel,ConfigDict,Field,field_validator
from sqlalchemy.orm import Session
from app.core.auth import SecurityContext,role_guard
from app.db.session import get_db
from app.services import cima_delivery

router=APIRouter(prefix='/v1/cima/deliveries',tags=['cima-delivery'])

class Receipt(BaseModel):
    model_config=ConfigDict(extra='forbid')
    event_id:UUID
    payload_sha256:str=Field(pattern='^[a-f0-9]{64}$')
    receipt_id:UUID
    company_id:UUID
    document_uuid:UUID
    received_at:datetime
    result:str=Field(pattern='^(imported|already_present|cancelled)$')

    @field_validator('received_at')
    @classmethod
    def observed_time(cls,value):
        if value.tzinfo is None or value>datetime.now(timezone.utc):
            raise ValueError('A past, timezone-aware receipt time is required')
        return value

@router.post('/poll')
def poll(body:dict | None=None,ctx:SecurityContext=Depends(role_guard('viewer')),db:Session=Depends(get_db)):
    if cima_delivery.settings.CIMA_DELIVERY_POLICY_ENABLED:
        cima_delivery.authorize(db,ctx,readonly=cima_delivery.settings.CIMA_DELIVERY_POLICY_SHADOW)
        from app.services.cima_policy import poll as policy_poll
        cursor=(body or {}).get('cursor',0)
        if type(cursor) is not int or cursor<0 or cursor>9223372036854775807:
            from fastapi import HTTPException
            raise HTTPException(422,'invalid_delivery_cursor')
        return policy_poll(db,ctx,after=cursor)
    return cima_delivery.poll(db,ctx)

@router.post('/ack')
def ack(body:Receipt,ctx:SecurityContext=Depends(role_guard('viewer')),db:Session=Depends(get_db)):
    return cima_delivery.acknowledge(db,ctx,body.model_dump(mode='json'))


class ShadowAuditPage(BaseModel):
    model_config=ConfigDict(extra='forbid')
    audit_kind: str = Field(pattern='^(invoice|rep|revision|cancellation)$')
    after: str = Field(default='',max_length=200)
    limit: int = Field(default=25,ge=1,le=25,strict=True)


@router.post('/shadow-audits')
def shadow_audits(body:ShadowAuditPage,ctx:SecurityContext=Depends(role_guard('viewer')),db:Session=Depends(get_db)):
    if db.bind.dialect.name=='postgresql':
        from sqlalchemy import text
        if not db.in_transaction():
            db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY'))
        elif db.execute(text('SHOW transaction_read_only')).scalar()!='on':
            from fastapi import HTTPException
            raise HTTPException(503,'shadow_requires_readonly_transaction')
    cima_delivery.authorize(db,ctx,readonly=True)
    from app.services.cima_shadow import preview
    return preview(db,ctx,body.audit_kind,after=body.after,limit=body.limit)
