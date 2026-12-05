"""Read-only, bounded evaluation of fiscal audits, including undiscovered intents.

No recovery discovery, tracking, journal write, delivery, PAC, SAT or bank call.
The payload builder and integrity validator are shared with actual recovery.
"""
import hashlib
import json
import re
from uuid import NAMESPACE_URL, uuid5

from fastapi import HTTPException
from lxml import etree
from sqlalchemy import inspect, text

from app.core.config import settings
from app.services import cima_policy, cima_recovery


def evaluate(db, company, item, policy):
    safe = {'audit_kind':item['audit_kind'], 'audit_id':item['audit_id'],
            'subject_id':item['subject_id'], 'audit_sha256':item['audit_sha256']}
    try:
        payload = cima_recovery.materialize(db, item, preview=True)
        if not cima_policy.matches_policy(payload, policy):
            raise cima_recovery.RecoveryError('current_policy_mapping_mismatch')
        serialized = cima_policy.canonical(payload)
        digest = hashlib.sha256(serialized.encode()).hexdigest()
        event = str(uuid5(NAMESPACE_URL, payload['schema'] + ':' + company + ':' + digest))
        safe.update(document_uuid=payload['document_uuid'],document_kind=payload['document_kind'],
            proposal_id=payload.get('commercial_origin', {}).get('proposal_id'),
            origin_type='fiscal_only' if payload['schema']=='cdc-cfdi/3' else 'commercial',
            source_reference=payload['source_reference'],event_id=event,payload_sha256=digest,
            replaces_uuids=payload['replaces_uuids'],
            action='cancellation' if payload['cancellation_confirmed'] else 'document')
        prior = db.execute(text('''SELECT j.payload_sha256,e.acknowledgement_json
            FROM cima_delivery_journal j LEFT JOIN cima_delivery_events e
            ON e.company_id=j.company_id AND e.event_id=j.event_id
            WHERE j.company_id=:company AND j.source_reference=:reference'''),
            {'company':company,'reference':('fiscal:' if payload['schema']=='cdc-cfdi/3' else '')
                + payload['source_reference']}).mappings().first()
        if prior and prior['payload_sha256'] != digest:
            raise cima_recovery.RecoveryError('cima_source_reference_conflict')
        collision = db.execute(text('''SELECT 1 FROM cima_delivery_journal
            WHERE company_id=:company AND document_uuid=:uuid AND xml_sha256<>:hash LIMIT 1'''),
            {'company':company,'uuid':payload['document_uuid'],'hash':payload['xml_sha256']}).scalar()
        if collision:
            raise cima_recovery.RecoveryError('document_uuid_content_conflict')
        state = 'acknowledged' if prior and prior['acknowledgement_json'] is not None else 'prepared' if prior else 'eligible'
        return {**safe,'state':state,'eligible':state=='eligible',
                'reason':{'eligible':'verified_fiscal_intent_current_policy',
                          'prepared':'already_prepared_not_acknowledged',
                          'acknowledged':'persistent_acknowledgement_present'}[state]}
    except (cima_recovery.RecoveryError, HTTPException, ValueError, KeyError, TypeError, etree.XMLSyntaxError) as error:
        code = error.detail if isinstance(error,HTTPException) else str(error) if isinstance(error,cima_recovery.RecoveryError) else 'fiscal_evidence_unverifiable'
        if not isinstance(code,str) or not re.fullmatch('[a-z_]{1,80}',code):
            code='fiscal_evidence_unverifiable'
        excluded = code in ('delivery_disabled','nonproduction_document','invalid_fiscal_intent')
        return {**safe,'state':'excluded' if excluded else 'review','eligible':False,'reason':code}


def preview(db, ctx, kind, *, after='', limit=25):
    """A page of all audit records for one source, not merely recovery queue rows.

    Invalid/nonfinal/legacy records are explicit exclusions. Pagination has no
    persisted cursor; restart a pass to observe commits preceding the cursor.
    A missing source is unknown coverage, never an empty successful scan.
    """
    if not settings.CIMA_DELIVERY_POLICY_ENABLED:
        raise HTTPException(503,'cima_policy_not_enabled')
    if kind not in cima_recovery.SOURCES or not isinstance(after,str) or len(after)>200 or type(limit) is not int or not 1<=limit<=25:
        raise HTTPException(422,'invalid_shadow_page')
    policy=cima_policy.policy(db,ctx.tenant_id)
    if (policy['target_company_id'] != settings.CIMA_DELIVERY_TARGET_COMPANY_ID
            or policy['emitter_rfc'] != settings.CIMA_DELIVERY_EMITTER_RFC):
        raise HTTPException(403,'cima_policy_transport_mismatch')
    table,subject=cima_recovery.SOURCES[kind]
    if not inspect(db.connection()).has_table(table):
        return {'mode':'shadow','scope':'fiscal_audit_page','audit_kind':kind,
                'coverage':'source_unavailable','candidates':[],'next_cursor':None,'has_more':None}
    rows=db.execute(text(f'''SELECT id,{subject} AS subject_id,content_hash
        FROM {table} WHERE company_id=:company AND id>:after ORDER BY id LIMIT :limit'''),
        {'company':ctx.tenant_id,'after':after,'limit':limit+1}).mappings().all()
    candidates=[evaluate(db,ctx.tenant_id,{'company_id':ctx.tenant_id,'audit_kind':kind,
        'audit_id':row['id'],'subject_id':row['subject_id'],'audit_sha256':row['content_hash']},policy)
        for row in rows[:limit]]
    return {'mode':'shadow','scope':'fiscal_audit_page','audit_kind':kind,'coverage':'page_evaluated',
            'candidates':candidates,'next_cursor':rows[min(limit,len(rows))-1]['id'] if rows else after,
            'has_more':len(rows)>limit,
            'limitations':['No CIMA lookup: acknowledged means a persisted source receipt, not a fresh destination check.',
                           'Cancellation requires original captured evidence; dependencies are not materialized in shadow.',
                           'Restart pagination to find late commits; this page is not a global pending count.']}
