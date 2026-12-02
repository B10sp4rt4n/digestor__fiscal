"""Future-only company policy and post-commit delivery materialization.

No PAC/SAT/network calls. The existing v1 pilot remains independently usable.
"""
import base64
import hashlib
import json
from datetime import datetime, timezone
from uuid import UUID, uuid5, NAMESPACE_URL

from fastapi import HTTPException
from lxml import etree
from sqlalchemy import text

from app.core.config import settings


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


def enabled():
    return settings.CIMA_DELIVERY_POLICY_ENABLED


def timestamp(value):
    result = datetime.fromisoformat(str(value)) if not isinstance(value, datetime) else value
    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)  # DB stores UTC
    return result


def policy(db, company, version=None):
    rows = db.execute(text('''SELECT * FROM cima_delivery_policies
        WHERE company_id=:company AND enabled=true
        AND effective_at<=CURRENT_TIMESTAMP AND expires_at>CURRENT_TIMESTAMP'''),
        {'company': company}).mappings().all()
    if version is not None:
        rows = [r for r in rows if r['version'] == version]
    if len(rows) != 1:
        raise HTTPException(403, 'cima_policy_unavailable_or_ambiguous')
    return rows[0]


def register_origin(db, draft, ctx, origin):
    if origin is None:
        return
    if not enabled():
        raise HTTPException(503, 'cima_policy_not_enabled')
    p = policy(db, draft.company_id)
    if (ctx.tenant_id != draft.company_id or ctx.user_id != p['issuer_username']
            or origin.cotiza_tenant_id != p['cotiza_tenant_id']
            or draft.emitter_rfc != p['emitter_rfc']):
        raise HTTPException(403, 'cima_commercial_origin_outside_scope')
    db.execute(text('''INSERT INTO cima_delivery_origins
        (company_id,draft_id,policy_version,origin_json) VALUES(:company,:draft,:version,:origin)'''),
        {'company': draft.company_id, 'draft': draft.id, 'version': p['version'],
         'origin': canonical(origin.model_dump())})


def exception(db, company, reference, code):
    db.execute(text('''INSERT INTO cima_delivery_exceptions(company_id,source_reference,code)
        VALUES(:company,:reference,:code) ON CONFLICT DO NOTHING'''),
        {'company': company, 'reference': reference, 'code': code})


def capture(db, company, draft_id, encoded, reference, *, revision_id=None, captured_environment=None, preview=False):
    """Materialize an already committed fiscal intent into the delivery journal."""
    if not enabled():
        return 'delivery_disabled'
    origin = db.execute(text('''SELECT * FROM cima_delivery_origins
        WHERE company_id=:company AND draft_id=:draft'''), {'company': company, 'draft': draft_id}).mappings().first()
    if not origin:
        if not preview: exception(db, company, reference, 'commercial_origin_missing')
        return 'commercial_origin_missing'
    binding = db.execute(text('''SELECT event_id,event_sha256,event_payload FROM cima_delivery_bindings
        WHERE company_id=:company AND draft_id=:draft ORDER BY confirmed_at,event_id LIMIT 1'''),
        {'company':company,'draft':draft_id}).mappings().first()
    if not binding:
        if not preview: exception(db, company, reference, 'commercial_binding_unconfirmed')
        return 'commercial_binding_unconfirmed'
    try:
        p = policy(db, company, origin['policy_version'])
    except HTTPException:
        if not preview: exception(db, company, reference, 'policy_unavailable')
        return 'policy_unavailable'
    if (captured_environment if captured_environment is not None else settings.timbracfdi_environment) != 'production':
        if not preview: exception(db, company, reference, 'nonproduction_document')
        return 'nonproduction_document'
    from app.services.cima_delivery import xml_identity
    identity = xml_identity(encoded)
    if identity['rfc'] != p['emitter_rfc']:
        raise HTTPException(409, 'cima_emitter_conflict')
    raw = base64.b64decode(encoded, validate=True)
    root = etree.fromstring(raw, etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False))
    ns = {'c': 'http://www.sat.gob.mx/cfd/4'}
    receiver = root.find('c:Receptor', ns)
    if receiver is None or not receiver.get('Rfc'):
        raise HTTPException(409, 'cima_receiver_missing')
    replacements = sorted({str(UUID(n.get('UUID'))) for n in root.findall(
        'c:CfdiRelacionados[@TipoRelacion="04"]/c:CfdiRelacionado', ns)})
    if identity['uuid'] in replacements:
        raise HTTPException(409, 'cima_self_replacement')
    payload = dict(schema='cdc-cfdi/2', source_company_id=company,
        target_company_id=p['target_company_id'], emitter_rfc=identity['rfc'],
        document_uuid=identity['uuid'], document_kind=identity['kind'], draft_id=draft_id,
        xml_sha256=identity['xml_sha256'], xml_base64=encoded,
        cancellation_confirmed=False, cancellation_checked_at=None,
        policy_version=p['version'], environment='production',
        commercial_origin=json.loads(origin['origin_json']), revision_id=revision_id,
        commercial_binding=dict(binding),
        replaces_uuids=replacements, source_reference=reference,
        receiver_rfc=receiver.get('Rfc').upper())
    if preview:
        return payload
    persist(db, company, reference, payload)
    return 'captured'


def persist(db, company, reference, payload):
    serialized = canonical(payload)
    digest = hashlib.sha256(serialized.encode()).hexdigest()
    event = str(uuid5(NAMESPACE_URL, 'cdc-cfdi/2:' + company + ':' + digest))
    prior = db.execute(text('''SELECT payload_sha256 FROM cima_delivery_journal
        WHERE company_id=:company AND source_reference=:reference'''),
        {'company': company, 'reference': reference}).scalar()
    if prior and prior != digest:
        raise HTTPException(409, 'cima_source_reference_conflict')
    db.execute(text('''INSERT INTO cima_delivery_journal
        (company_id,source_reference,document_uuid,xml_sha256,payload_json,event_id,payload_sha256)
        VALUES(:company,:reference,:uuid,:xml_hash,:payload,:event,:hash) ON CONFLICT DO NOTHING'''),
        {'company': company, 'reference': reference, 'uuid': payload['document_uuid'],
         'xml_hash': payload['xml_sha256'], 'payload': serialized, 'event': event, 'hash': digest})
    # Concurrent writers may have raced the precheck. Never swallow a mismatch.
    stored=db.execute(text('''SELECT payload_sha256 FROM cima_delivery_journal
        WHERE company_id=:company AND source_reference=:reference'''),
        {'company':company,'reference':reference}).scalar()
    if stored!=digest:
        raise HTTPException(409,'cima_source_reference_conflict')


def capture_cancellation(db, row, *, preview=False):
    if not enabled() or row.status != 'cancelled':
        return 'cancellation_not_confirmed'
    reference = 'cancellation:' + row.id
    prior = db.execute(text('''SELECT payload_json FROM cima_delivery_journal
        WHERE company_id=:company AND document_uuid=:uuid AND xml_sha256=:hash
        ORDER BY sequence LIMIT 1'''),
        {'company': row.company_id, 'uuid': row.document_uuid.lower(), 'hash': row.document_hash}).scalar()
    if not prior:
        if not preview: exception(db, row.company_id, reference, 'original_document_not_captured')
        return 'original_document_not_captured'
    if not row.checked_at:
        raise HTTPException(409, 'cima_cancellation_time_missing')
    reference += ':' + timestamp(row.checked_at).isoformat()
    payload = json.loads(prior)
    payload.update(cancellation_confirmed=True,
        cancellation_checked_at=timestamp(row.checked_at).isoformat(), source_reference=reference)
    if preview:
        return payload
    persist(db, row.company_id, reference, payload)
    return 'captured'


def shadow_preview(db, ctx, p, limit=5, after=0):
    """Read-only preview of captured events, never discovery or recovery execution.

    This is a bounded journal page, not a census of unprocessed fiscal audits.
    Do not return XML or the raw commercial evidence to the consumer.
    """
    rows = db.execute(text('''SELECT j.sequence,j.event_id,j.payload_sha256,j.payload_json,
        e.acknowledgement_json FROM cima_delivery_journal j
        LEFT JOIN cima_delivery_events e ON e.company_id=j.company_id AND e.event_id=j.event_id
        WHERE j.company_id=:company AND j.sequence>:after
        ORDER BY j.sequence LIMIT :limit'''),
        {'company':ctx.tenant_id,'after':after,'limit':limit}).mappings().all()
    candidates=[]
    for row in rows:
        payload=json.loads(row['payload_json'])
        reasons=[]
        if row['acknowledgement_json'] is not None: reasons.append('already_acknowledged')
        if payload['target_company_id'] != p['target_company_id']: reasons.append('target_company_changed')
        if payload['policy_version'] != p['version']: reasons.append('policy_version_changed')
        if payload['commercial_origin']['cotiza_tenant_id'] != p['cotiza_tenant_id']: reasons.append('cotiza_tenant_changed')
        candidates.append({'sequence':row['sequence'],'event_id':str(row['event_id']),
            'payload_sha256':row['payload_sha256'],'document_uuid':payload['document_uuid'],
            'document_kind':payload['document_kind'],
            'action':'cancellation' if payload['cancellation_confirmed'] else 'document',
            'eligible':not reasons,'reasons':reasons or ['captured_under_current_policy'],
            'replaces_uuids':payload['replaces_uuids']})
    count=db.execute(text('SELECT count(*) FROM cima_delivery_journal WHERE company_id=:company'),
                     {'company':ctx.tenant_id}).scalar()
    recovery=db.execute(text('''SELECT state,count(*) AS count FROM cima_delivery_recovery
        WHERE company_id=:company GROUP BY state ORDER BY state'''),
        {'company':ctx.tenant_id}).mappings().all()
    return {'schema':'cdc-deliveries/1','events':[], 'next_cursor':rows[-1]['sequence'] if rows else 0,
        'mode':'shadow','captured_documents':count,'candidates':candidates,
        'recovery_states':[dict(row) for row in recovery],
        'scope':'captured_journal_page; unprocessed_audits_not_evaluated'}


def poll(db, ctx, limit=5, after=0):
    """Journal is the durable discovery cursor. No full-table draft scan."""
    p = policy(db, ctx.tenant_id)
    if (p['target_company_id'] != settings.CIMA_DELIVERY_TARGET_COMPANY_ID
            or p['emitter_rfc'] != settings.CIMA_DELIVERY_EMITTER_RFC):
        raise HTTPException(403, 'cima_policy_transport_mismatch')
    if settings.CIMA_DELIVERY_POLICY_SHADOW:
        return shadow_preview(db,ctx,p,limit,after)
    from app.services.cima_recovery import drain
    recovery=drain(db,ctx.tenant_id)
    rows = db.execute(text('''SELECT j.sequence,j.event_id,j.payload_sha256,j.payload_json
        FROM cima_delivery_journal j LEFT JOIN cima_delivery_events e
        ON e.company_id=j.company_id AND e.event_id=j.event_id
        WHERE j.company_id=:company AND j.sequence>:after
        AND e.acknowledgement_json IS NULL ORDER BY j.sequence LIMIT :limit'''),
        {'company': ctx.tenant_id, 'after': after, 'limit': limit}).mappings().all()
    events, size = [], 0
    for row in rows:
        payload = json.loads(row['payload_json'])
        # A changed mapping never silently reroutes queued events.
        if (payload['target_company_id'] != p['target_company_id']
                or payload['policy_version'] != p['version']
                or payload['commercial_origin']['cotiza_tenant_id'] != p['cotiza_tenant_id']):
            continue
        size += len(row['payload_json'].encode())
        if size > 7_000_000:
            break
        db.execute(text('''INSERT INTO cima_delivery_events
            (company_id,event_id,document_uuid,payload_sha256,payload_json)
            VALUES(:company,:event,:uuid,:hash,:payload) ON CONFLICT DO NOTHING'''),
            {'company': ctx.tenant_id, 'event': str(row['event_id']), 'uuid': payload['document_uuid'],
             'hash': row['payload_sha256'], 'payload': row['payload_json']})
        events.append({'event_id': str(row['event_id']), 'payload_sha256': row['payload_sha256'], 'payload': payload})
    db.commit()
    return {'schema': 'cdc-deliveries/1', 'events': events,
            'next_cursor': rows[-1]['sequence'] if rows else 0,'recovery':recovery}
