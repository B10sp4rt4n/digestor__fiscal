"""Opt-in, company-bound XML exports with durable receiver acknowledgements.

Only the dedicated viewer can poll/ack. No stamping or payment mutation occurs.
"""
import base64
import hashlib
import json
from datetime import datetime, timezone
from uuid import UUID, uuid5, NAMESPACE_URL

from fastapi import HTTPException
from lxml import etree
from sqlalchemy import text, bindparam, inspect

from app.core.config import settings
from app.models.user import User

NS={'c':'http://www.sat.gob.mx/cfd/4','t':'http://www.sat.gob.mx/TimbreFiscalDigital'}


def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False)


def authorize(db,ctx,*,readonly=False):
    if not settings.CIMA_DELIVERY_ENABLED:
        raise HTTPException(404,'CIMA delivery is not enabled')
    if settings.AUTH_CONNECTOR!='jwt' or ctx.role!='viewer' or ctx.user_id!=settings.CIMA_DELIVERY_USERNAME or ctx.tenant_id!=settings.CIMA_DELIVERY_COMPANY_ID:
        raise HTTPException(403,'CIMA delivery scope denied')
    query=db.query(User).filter_by(username=ctx.user_id,tenant_id=ctx.tenant_id,is_active=True,role='viewer')
    if not readonly:
        query=query.with_for_update(read=True)
    user=query.one_or_none()
    if user is None:
        raise HTTPException(403,'CIMA delivery principal is not active')
    if not settings.CIMA_DELIVERY_EMITTER_RFC or not settings.CIMA_DELIVERY_TARGET_COMPANY_ID:
        raise HTTPException(503,'CIMA delivery scope is incomplete')


def xml_identity(encoded):
    try:
        raw=base64.b64decode(encoded,validate=True)
        if not raw or len(raw)>2*1024*1024:raise ValueError()
        root=etree.fromstring(raw,etree.XMLParser(resolve_entities=False,no_network=True,load_dtd=False))
        if root.getroottree().docinfo.doctype or root.tag!='{'+NS['c']+'}Comprobante':raise ValueError()
        emitter=root.find('c:Emisor',NS);stamp=root.find('c:Complemento/t:TimbreFiscalDigital',NS)
        kind=root.get('TipoDeComprobante')
        if emitter is None or stamp is None or kind not in ('I','P'):raise ValueError()
        return {'uuid':str(UUID(stamp.get('UUID'))),'kind':kind,'rfc':emitter.get('Rfc','').upper(),'xml_sha256':hashlib.sha256(raw).hexdigest()}
    except Exception:
        raise ValueError('invalid_export_xml') from None


def cancellation_observation(db,company,identity):
    row=db.execute(text('''SELECT checked_at FROM billing_cancellations
        WHERE company_id=:company AND document_uuid=:uuid AND document_hash=:hash
        AND status='cancelled' AND checked_at IS NOT NULL'''),
        {'company':company,'uuid':identity['uuid'],'hash':identity['xml_sha256']}).first()
    if row:
        observed=row[0]
        return (observed.replace(tzinfo=timezone.utc) if observed.tzinfo is None else observed).isoformat()
    # The original production pilot predates billing_cancellations. Read its
    # immutable audit chain as well; never issue another fiscal request here.
    if inspect(db.bind).has_table('billing_live_cancel_requests'):
        from app.services import production_cancellation as live
        item=db.execute(live.intents.select().where(
            live.intents.c.company_id==company,live.intents.c.uuid==identity['uuid'])).mappings().first()
        if item and item['state']=='cancelled' and item['xml_sha256']==identity['xml_sha256']:
            events,_=live.history(db,item)
            if not events:raise HTTPException(409,'CIMA cancellation observation lacks audit evidence')
            return json.loads(events[-1]['payload'])['recorded_at']
    return None


def poll(db,ctx):
    authorize(db,ctx)
    if settings.CIMA_DELIVERY_POLICY_ENABLED:
        from app.services.cima_policy import poll as policy_poll
        return policy_poll(db, ctx)
    try:
        allowed=json.loads(settings.CIMA_DELIVERY_DRAFT_IDS)
    except (ValueError,TypeError):
        allowed=None
    if not isinstance(allowed,list) or not allowed or len(allowed)>50 or any(not isinstance(item,str) for item in allowed):
        raise HTTPException(503,'CIMA pilot document scope is incomplete')
    # Snapshot source rows first. A changed cancellation creates another stable
    # event; a previously staged event is never rewritten by a later poll.
    source=db.execute(text('''SELECT d.id AS draft_id,d.stamped_xml_base64 AS xml_base64
        FROM billing_draft d WHERE d.company_id=:company AND d.emitter_rfc=:rfc
          AND d.id IN :allowed AND d.stamped_xml_base64 IS NOT NULL
        UNION ALL SELECT p.draft_id,r.xml_base64 FROM billing_payment_receipts r
        JOIN billing_payments p ON p.company_id=r.company_id AND p.id=r.payment_id
        JOIN billing_draft d ON d.company_id=p.company_id AND d.id=p.draft_id
        WHERE r.company_id=:company AND d.emitter_rfc=:rfc AND d.id IN :allowed
        AND r.xml_base64 IS NOT NULL LIMIT 501''').bindparams(bindparam('allowed',expanding=True)),
        {'company':ctx.tenant_id,'rfc':settings.CIMA_DELIVERY_EMITTER_RFC,'allowed':allowed}).mappings().all()
    if len(source)>500:raise HTTPException(503,'CIMA source requires pagination')
    for row in source:
        identity=xml_identity(row['xml_base64'])
        if identity['rfc']!=settings.CIMA_DELIVERY_EMITTER_RFC:raise HTTPException(409,'CIMA emitter conflict')
        observed=cancellation_observation(db,ctx.tenant_id,identity)
        payload={'schema':'cdc-cfdi/1','source_company_id':ctx.tenant_id,
                 'target_company_id':settings.CIMA_DELIVERY_TARGET_COMPANY_ID,
                 'emitter_rfc':identity['rfc'],'document_uuid':identity['uuid'],
                 'document_kind':identity['kind'],'draft_id':row['draft_id'],
                 'xml_sha256':identity['xml_sha256'],'xml_base64':row['xml_base64'],
                 'cancellation_confirmed':observed is not None,
                 'cancellation_checked_at':observed}
        serialized=canonical(payload);digest=hashlib.sha256(serialized.encode()).hexdigest()
        event_id=str(uuid5(NAMESPACE_URL,'cdc-cfdi/1:'+ctx.tenant_id+':'+digest))
        db.execute(text('''INSERT INTO cima_delivery_events
            (company_id,event_id,document_uuid,payload_sha256,payload_json)
            VALUES (:company,:event,:uuid,:hash,:payload)
            ON CONFLICT(company_id,event_id) DO NOTHING'''),
            {'company':ctx.tenant_id,'event':event_id,'uuid':identity['uuid'],'hash':digest,'payload':serialized})
    events=db.execute(text('''SELECT event_id,payload_sha256,payload_json
        FROM cima_delivery_events WHERE company_id=:company AND acknowledgement_json IS NULL
        AND payload_json::jsonb->>'target_company_id'=:target
        AND payload_json::jsonb->>'emitter_rfc'=:rfc
        AND payload_json::jsonb->>'draft_id' IN :allowed
        ORDER BY sequence LIMIT 5''').bindparams(bindparam('allowed',expanding=True)),
        {'company':ctx.tenant_id,'target':settings.CIMA_DELIVERY_TARGET_COMPANY_ID,
         'rfc':settings.CIMA_DELIVERY_EMITTER_RFC,'allowed':allowed}).mappings().all()
    result=[];size=0
    for row in events:
        size+=len(row['payload_json'].encode())
        if size>7_000_000:break
        result.append({'event_id':str(row['event_id']),'payload_sha256':row['payload_sha256'],'payload':json.loads(row['payload_json'])})
    db.commit()
    return {'schema':'cdc-deliveries/1','events':result}


def acknowledge(db,ctx,receipt):
    authorize(db,ctx)
    row=db.execute(text('''SELECT payload_sha256,acknowledgement_json,document_uuid,payload_json FROM cima_delivery_events
        WHERE company_id=:company AND event_id=:event FOR UPDATE'''),
        {'company':ctx.tenant_id,'event':receipt['event_id']}).first()
    if not row:raise HTTPException(404,'CIMA delivery not found')
    payload=json.loads(row[3])
    if payload.get('schema')=='cdc-cfdi/2':
        if not settings.CIMA_DELIVERY_POLICY_ENABLED:
            raise HTTPException(403,'CIMA policy delivery disabled')
        from app.services.cima_policy import policy
        active=policy(db,ctx.tenant_id,payload['policy_version'])
        if (payload['target_company_id']!=active['target_company_id'] or
                payload['commercial_origin']['cotiza_tenant_id']!=active['cotiza_tenant_id']):
            raise HTTPException(403,'CIMA policy mapping changed')
    if row[0]!=receipt['payload_sha256'] or receipt['company_id']!=settings.CIMA_DELIVERY_TARGET_COMPANY_ID or str(row[2])!=receipt['document_uuid']:
        raise HTTPException(409,'CIMA acknowledgement identity conflict')
    serialized=canonical(receipt)
    if row[1] and row[1]!=serialized:raise HTTPException(409,'CIMA acknowledgement conflict')
    db.execute(text('''UPDATE cima_delivery_events SET acknowledgement_json=:receipt,
        acknowledged_at=COALESCE(acknowledged_at,CURRENT_TIMESTAMP)
        WHERE company_id=:company AND event_id=:event'''),
        {'receipt':serialized,'company':ctx.tenant_id,'event':receipt['event_id']})
    db.commit()
    return {'acknowledged':True,'event_id':receipt['event_id']}
