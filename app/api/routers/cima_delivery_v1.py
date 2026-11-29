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
def poll(ctx:SecurityContext=Depends(role_guard('viewer')),db:Session=Depends(get_db)):
    return cima_delivery.poll(db,ctx)

@router.post('/ack')
def ack(body:Receipt,ctx:SecurityContext=Depends(role_guard('viewer')),db:Session=Depends(get_db)):
    return cima_delivery.acknowledge(db,ctx,body.model_dump(mode='json'))
