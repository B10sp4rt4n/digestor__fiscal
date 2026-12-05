"""Materialize committed fiscal intents. Never contacts or invokes a PAC/SAT/bank.

Confirmation writes only its existing immutable audit. Polling discovers that
audit after commit, so a broken delivery journal cannot undo a confirmed stamp.
"""
import hashlib
import base64
import json
import re
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace

from sqlalchemy import inspect, text
from fastapi import HTTPException
from app.core.config import settings

SOURCES = {
    'invoice': ('billing_fiscal_acts', 'draft_id'),
    'rep': ('billing_payment_acts', 'payment_id'),
    'revision': ('billing_fiscal_revision_acts', 'revision_id'),
    'cancellation': ('billing_cancellation_acts', 'cancellation_id'),
}


class RecoveryError(ValueError):
    pass


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


def audited_environment(rows, action):
    for row in reversed(rows):
        data=json.loads(row.payload)
        if data.get('action_or_state',data.get('action'))==action:
            return data.get('delivery_environment','unverified')
    return 'unverified'


def document_intent(company, draft, encoded, reference, revision_id=None, environment=None):
    if not settings.CIMA_DELIVERY_POLICY_ENABLED:
        return None
    return {'schema':'cdc-fiscal-intent/1','kind':'document','company_id':company,
            'draft_id':draft,'xml_base64':encoded,
            'encoded_sha256':hashlib.sha256(encoded.encode()).hexdigest(),
            'source_reference':reference,'revision_id':revision_id,
            'environment':environment if environment is not None else settings.timbracfdi_environment}


def cancellation_intent(row, environment=None):
    if not settings.CIMA_DELIVERY_POLICY_ENABLED or row.status != 'cancelled':
        return None
    return {'schema':'cdc-fiscal-intent/1','kind':'cancellation','company_id':row.company_id,
            'draft_id':row.draft_id,'cancellation_id':row.id,'document_uuid':row.document_uuid,
            'document_hash':row.document_hash,
            'checked_at':row.checked_at.isoformat() if row.checked_at else None,
            'environment':environment if environment is not None else settings.timbracfdi_environment}


def discover(db, company, page_size=25):
    """Bounded cyclic scan. Late commits with earlier UUIDs are found next lap."""
    for kind,(table,subject) in SOURCES.items():
        if not inspect(db.connection()).has_table(table):
            continue
        cursor=db.execute(text('''SELECT last_id FROM cima_delivery_recovery_scan
            WHERE company_id=:company AND audit_kind=:kind'''),{'company':company,'kind':kind}).scalar() or ''
        # Identifiers come only from SOURCES, never from a request or payload.
        rows=db.execute(text(f'''SELECT id,{subject} AS subject_id,content_hash
            FROM {table} WHERE company_id=:company AND id>:cursor
            AND payload LIKE :marker ORDER BY id LIMIT :limit'''),
            {'company':company,'cursor':cursor,'marker':'%"delivery_intent"%','limit':page_size}).mappings().all()
        for row in rows:
            values={'company':company,'kind':kind,'id':row['id'],'subject':row['subject_id'],'hash':row['content_hash']}
            db.execute(text('''INSERT INTO cima_delivery_recovery
                (company_id,audit_kind,audit_id,subject_id,audit_sha256)
                VALUES(:company,:kind,:id,:subject,:hash) ON CONFLICT DO NOTHING'''),values)
            db.execute(text('''UPDATE cima_delivery_recovery SET state='review',last_error='audit_identity_conflict'
                WHERE company_id=:company AND audit_kind=:kind AND audit_id=:id
                AND (audit_sha256<>:hash OR subject_id<>:subject)'''),values)
        db.execute(text('''INSERT INTO cima_delivery_recovery_scan(company_id,audit_kind,last_id)
            VALUES(:company,:kind,:cursor) ON CONFLICT(company_id,audit_kind)
            DO UPDATE SET last_id=EXCLUDED.last_id'''),
            {'company':company,'kind':kind,'cursor':rows[-1]['id'] if rows else ''})


def verified_intent(db, item):
    kind=item['audit_kind'];table,subject=SOURCES[kind]
    target=db.execute(text(f'''SELECT sequence FROM {table}
        WHERE company_id=:company AND id=:id AND {subject}=:subject'''),
        {'company':item['company_id'],'id':item['audit_id'],'subject':item['subject_id']}).scalar()
    if not target:
        raise RecoveryError('audit_missing')
    rows=db.execute(text(f'''SELECT id,sequence,payload,content_hash FROM {table}
        WHERE company_id=:company AND {subject}=:subject AND sequence<=:sequence ORDER BY sequence'''),
        {'company':item['company_id'],'subject':item['subject_id'],'sequence':target}).mappings().all()
    previous=None;last=None
    for sequence,row in enumerate(rows,1):
        value=json.loads(row['payload'])
        declared_subject=(value.get('subject') or {}).get('entity_id') if kind in ('invoice','rep') else value.get(subject)
        if (row['sequence']!=sequence or value.get('sequence')!=sequence
                or hashlib.sha256(row['payload'].encode()).hexdigest()!=row['content_hash']
                or canonical(value)!=row['payload'] or value.get('previous_hash')!=previous
                or value.get('event_id')!=row['id'] or value.get('tenant_id')!=item['company_id']
                or declared_subject!=item['subject_id']):
            raise RecoveryError('audit_integrity_conflict')
        previous=row['content_hash'];last=value
    if not rows or rows[-1]['id']!=item['audit_id'] or previous!=item['audit_sha256']:
        raise RecoveryError('audit_identity_conflict')
    after=last.get('after') if kind=='revision' else last.get('state_after')
    confirmed=after.get('stamp_status')=='stamped' if kind=='invoice' and isinstance(after,dict) else (
        after==('cancelled' if kind=='cancellation' else 'stamped'))
    intent=last.get('delivery_intent')
    if (not confirmed or not isinstance(intent,dict) or intent.get('schema')!='cdc-fiscal-intent/1'
            or intent.get('company_id')!=item['company_id']):
        raise RecoveryError('invalid_fiscal_intent')
    draft=last['subject']['entity_id'] if kind=='invoice' else (
        intent.get('draft_id') if kind=='rep' else last.get('draft_id'))
    if intent.get('draft_id')!=draft:
        raise RecoveryError('intent_subject_conflict')
    if kind=='rep' and 'billing_draft:'+str(draft) not in last.get('source_refs',[]):
        raise RecoveryError('intent_subject_conflict')
    expected=('cancellation' if kind=='cancellation' else 'document')
    if intent.get('kind')!=expected:
        raise RecoveryError('intent_kind_conflict')
    if kind!='cancellation' and intent.get('source_reference')!={
            'invoice':'invoice:','rep':'rep:','revision':'revision:'}[kind]+item['subject_id']:
        raise RecoveryError('intent_source_reference_conflict')
    if kind=='revision' and intent.get('revision_id')!=item['subject_id']:
        raise RecoveryError('intent_revision_conflict')
    return intent,last


def materialize(db,item,*,preview=False):
    from app.services import cima_policy
    intent,audit=verified_intent(db,item)
    if intent['environment']!='production':
        raise RecoveryError('environment_unverified' if intent['environment']=='unverified' else 'nonproduction_document')
    if intent['kind']=='document':
        if hashlib.sha256(intent['xml_base64'].encode()).hexdigest()!=intent['encoded_sha256']:
            raise RecoveryError('intent_xml_hash_mismatch')
        raw=base64.b64decode(intent['xml_base64'],validate=True)
        expected=audit.get('result_sha256') if item['audit_kind']=='revision' else audit.get('evidence_refs',{}).get('result_xml_sha256')
        if not expected or hashlib.sha256(raw).hexdigest()!=expected:
            raise RecoveryError('fiscal_result_hash_mismatch')
        fiscal_enabled=settings.CIMA_DELIVERY_FISCAL_ONLY_ENABLED
        result=cima_policy.capture(db,item['company_id'],intent['draft_id'],intent['xml_base64'],
            intent['source_reference'],revision_id=intent.get('revision_id'),captured_environment=intent['environment'],
            preview=preview or fiscal_enabled)
        if fiscal_enabled and result in ('commercial_origin_missing', 'commercial_binding_unconfirmed'):
            proof={'audit_kind':item['audit_kind'],'audit_id':item['audit_id'],'audit_sha256':item['audit_sha256']}
            result=cima_policy.capture_fiscal(db,item['company_id'],intent['draft_id'],intent['xml_base64'],
                intent['source_reference'],proof,revision_id=intent.get('revision_id'),
                captured_environment=intent['environment'],preview=preview)
        elif fiscal_enabled and isinstance(result,dict) and not preview:
            result=cima_policy.capture(db,item['company_id'],intent['draft_id'],intent['xml_base64'],
                intent['source_reference'],revision_id=intent.get('revision_id'),
                captured_environment=intent['environment'],preview=False)
    else:
        checked=datetime.fromisoformat(intent['checked_at'])
        if checked.tzinfo is None:checked=checked.replace(tzinfo=timezone.utc)
        if checked>datetime.now(timezone.utc):raise RecoveryError('invalid_cancellation_time')
        result=cima_policy.capture_cancellation(db,SimpleNamespace(id=intent['cancellation_id'],
            company_id=item['company_id'],document_uuid=intent['document_uuid'],
            document_hash=intent['document_hash'],checked_at=checked,status='cancelled'),preview=preview,
            fiscal_proof={'audit_kind':item['audit_kind'],'audit_id':item['audit_id'],'audit_sha256':item['audit_sha256']})
    if preview and isinstance(result,dict):
        return result
    if result!='captured':
        raise RecoveryError(result or 'document_not_eligible')


def drain(db,company,limit=25):
    """Caller commits tracking+journal. Each failed item rolls back its savepoint."""
    if not settings.CIMA_DELIVERY_POLICY_ENABLED:
        return {}
    discover(db,company)
    lock=' FOR UPDATE SKIP LOCKED' if db.bind.dialect.name=='postgresql' else ''
    rows=db.execute(text('''SELECT * FROM cima_delivery_recovery WHERE company_id=:company
        AND state IN ('pending','retry') AND next_at<=CURRENT_TIMESTAMP
        ORDER BY CASE audit_kind WHEN 'invoice' THEN 0 WHEN 'rep' THEN 1
        WHEN 'revision' THEN 2 ELSE 3 END,staged_at,audit_id LIMIT :limit'''+lock),
        {'company':company,'limit':limit}).mappings().all()
    for item in rows:
        values={'company':company,'kind':item['audit_kind'],'id':item['audit_id']}
        attempts=item['attempts']+1;outcome='materialized';code=None
        try:
            with db.begin_nested():materialize(db,item)
            db.execute(text('''UPDATE cima_delivery_recovery SET state='materialized',last_error=NULL,attempts=:attempts
                WHERE company_id=:company AND audit_kind=:kind AND audit_id=:id'''),{**values,'attempts':attempts})
        except Exception as error:
            code=(str(error) if isinstance(error,RecoveryError) else error.detail if isinstance(error,HTTPException) else '')
            if not isinstance(code,str) or not re.fullmatch('[a-z_]{1,80}',code):code='delivery_materialization_failed'
            outcome='review' if attempts>=5 else 'retry'
            db.execute(text('''UPDATE cima_delivery_recovery SET state=:state,attempts=:attempts,
                last_error=:error,next_at=:next WHERE company_id=:company AND audit_kind=:kind AND audit_id=:id'''),
                {**values,'state':outcome,'attempts':attempts,'error':code,
                 'next':datetime.now(timezone.utc)+timedelta(minutes=2**min(attempts-1,5))})
        db.execute(text('''INSERT INTO cima_delivery_recovery_attempts
            (company_id,audit_kind,audit_id,attempt,outcome,error_code)
            VALUES(:company,:kind,:id,:attempt,:outcome,:error)'''),
            {**values,'attempt':attempts,'outcome':outcome,'error':code})
    return dict(db.execute(text('''SELECT state,count(*) FROM cima_delivery_recovery
        WHERE company_id=:company GROUP BY state'''),{'company':company}).all())


def retry_review(db,ctx,kind,audit_id):
    from app.services.cima_policy import policy
    from app.services.cima_binding import authorize_issuer
    if not settings.CIMA_DELIVERY_POLICY_ENABLED:raise HTTPException(503,'cima_policy_not_enabled')
    if kind not in SOURCES:raise HTTPException(404,'delivery_recovery_not_found')
    p=policy(db,ctx.tenant_id)
    authorize_issuer(db,ctx,ctx.tenant_id,{'cotiza_tenant_id':p['cotiza_tenant_id']},p['version'])
    lock=' FOR UPDATE' if db.bind.dialect.name=='postgresql' else ''
    item=db.execute(text('''SELECT * FROM cima_delivery_recovery
        WHERE company_id=:company AND audit_kind=:kind AND audit_id=:id'''+lock),
        {'company':ctx.tenant_id,'kind':kind,'id':audit_id}).mappings().first()
    if not item:raise HTTPException(404,'delivery_recovery_not_found')
    try:verified_intent(db,item)  # Requeue never overrides broken fiscal evidence.
    except (RecoveryError,ValueError,KeyError,TypeError):
        raise HTTPException(409,'delivery_fiscal_evidence_unverifiable') from None
    if item['state']=='review':
        db.execute(text('''UPDATE cima_delivery_recovery SET state='pending',next_at=CURRENT_TIMESTAMP
            WHERE company_id=:company AND audit_kind=:kind AND audit_id=:id'''),
            {'company':ctx.tenant_id,'kind':kind,'id':audit_id})
    return {'requeued':item['state']!='materialized','audit_kind':kind,'audit_id':audit_id}
