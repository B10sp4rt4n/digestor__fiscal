"""Service-attested durable Cotiza linkage, separate from fiscal or bank actions."""
import hashlib
import json

from fastapi import HTTPException
from sqlalchemy import text

from app.core.config import settings
from app.models.user import User
from app.services.cima_policy import canonical, enabled, policy


def authorize_issuer(db, ctx, company, origin, version=None):
    if not enabled():
        raise HTTPException(503, 'cima_policy_not_enabled')
    p = policy(db, company, version)
    user = db.query(User).filter_by(username=ctx.user_id, tenant_id=company,
        is_active=True).with_for_update(read=True).one_or_none()
    if (settings.AUTH_CONNECTOR != 'jwt' or settings.AUTH_ALLOW_ANONYMOUS or ctx.tenant_id != company
            or ctx.user_id != p['issuer_username'] or origin['cotiza_tenant_id'] != p['cotiza_tenant_id']
            or not user or user.role not in ('operator', 'admin', 'superadmin')
            or ctx.role not in ('operator', 'admin', 'superadmin')):
        raise HTTPException(403, 'cima_binding_scope_denied')
    return p


def reserve_creation(db, ctx, company, body):
    """Serialize identical requests before creating any draft or fiscal audit act."""
    if body.commercial_origin is None:
        return None, None
    origin = body.commercial_origin.model_dump()
    p = authorize_issuer(db, ctx, company, origin)
    if body.emitter_rfc != p['emitter_rfc']:
        raise HTTPException(403, 'cima_commercial_origin_outside_scope')
    digest = hashlib.sha256(canonical({'company': company, 'policy': p['version'],
        'request': body.model_dump(mode='json', exclude={'company_id'})}).encode()).hexdigest()
    if db.bind.dialect.name == 'postgresql':
        db.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:key,0))'),
                   {'key': 'cima_creation:' + company + ':' + digest})
    draft = db.execute(text('''SELECT draft_id FROM cima_delivery_creation_keys
        WHERE company_id=:company AND request_sha256=:hash'''),
        {'company': company, 'hash': digest}).scalar()
    return digest, draft


def register_creation(db, company, draft, request_hash):
    if request_hash is None:
        return
    db.execute(text('''INSERT INTO cima_delivery_creation_keys
        (company_id,request_sha256,draft_id,draft_sha256) VALUES(:company,:hash,:draft,:content)'''),
        {'company': company, 'hash': request_hash, 'draft': draft.id, 'content': content_digest(draft)})


def content_digest(draft):
    from app.services.fiscal_acts import draft_digest
    class CommercialContent:
        def __getattr__(self, name):
            if name in ('series','folio') and getattr(draft,'numbering_managed',False):
                return None  # The numbering service assigns these after reservation.
            return getattr(draft,name,None)
    return draft_digest(CommercialContent())


def verify_reused_creation(db, company, draft, request_hash):
    stored = db.execute(text('''SELECT draft_sha256 FROM cima_delivery_creation_keys
        WHERE company_id=:company AND request_sha256=:hash AND draft_id=:draft'''),
        {'company': company, 'hash': request_hash, 'draft': draft.id}).scalar()
    if (draft.stamp_status not in ('not_sent', 'rejected') or draft.stamped_xml_base64
            or draft.stamped_at or stored != content_digest(draft)):
        raise HTTPException(409, 'cima_existing_draft_changed_or_issued')


def confirm(db, ctx, draft_id, body):
    """Caller commits. Receipt is replayable; source audit payload is preserved."""
    company = ctx.tenant_id
    row = db.execute(text('''SELECT origin_json,policy_version FROM cima_delivery_origins
        WHERE company_id=:company AND draft_id=:draft'''),
        {'company': company, 'draft': draft_id}).mappings().first()
    if not row:
        raise HTTPException(404, 'cima_origin_not_found')
    origin = json.loads(row['origin_json'])
    p = authorize_issuer(db, ctx, company, origin, row['policy_version'])
    digest = hashlib.sha256(body.event_payload.encode()).hexdigest()
    try:
        event = json.loads(body.event_payload)
        if (digest != body.event_sha256 or body.event_id != 'ipr_' + digest
                or event['version'] != 1 or event['type'] != 'invoice_preparation_saved'
                or event['tenantId'] != origin['cotiza_tenant_id']
                or event['proposalId'] != origin['proposal_id'] or event['draftId'] != draft_id
                or event['input']['itemsFingerprint'] != origin['revision_fingerprint']
                or event['emitter']['rfc'] != p['emitter_rfc'] or not event['actorUserId']):
            raise ValueError()
    except (ValueError, KeyError, TypeError):
        raise HTTPException(409, 'cima_binding_evidence_mismatch') from None
    db.execute(text('''INSERT INTO cima_delivery_bindings
        (company_id,draft_id,event_id,event_sha256,event_payload)
        VALUES(:company,:draft,:event,:hash,:payload) ON CONFLICT DO NOTHING'''),
        {'company': company, 'draft': draft_id, 'event': body.event_id,
         'hash': digest, 'payload': body.event_payload})
    saved = db.execute(text('''SELECT event_sha256,event_payload FROM cima_delivery_bindings
        WHERE company_id=:company AND draft_id=:draft AND event_id=:event'''),
        {'company': company, 'draft': draft_id, 'event': body.event_id}).first()
    if not saved or saved[0] != digest or saved[1] != body.event_payload:
        raise HTTPException(409, 'cima_binding_identity_conflict')
    return {'confirmed': True, 'draft_id': draft_id, 'event_id': body.event_id,
            'event_sha256': digest, 'commercial_origin': origin}


def assert_confirmed(db, company, draft_id):
    """Legacy/manual drafts without a v2 origin retain their existing stamp flow."""
    if not enabled():
        return
    origin = db.execute(text('''SELECT 1 FROM cima_delivery_origins
        WHERE company_id=:company AND draft_id=:draft'''), {'company':company,'draft':draft_id}).first()
    if origin and not db.execute(text('''SELECT 1 FROM cima_delivery_bindings
        WHERE company_id=:company AND draft_id=:draft LIMIT 1'''),
        {'company':company,'draft':draft_id}).first():
        raise HTTPException(409, 'cima_binding_confirmation_pending')
    if origin:
        expected=db.execute(text('''SELECT draft_sha256 FROM cima_delivery_creation_keys
            WHERE company_id=:company AND draft_id=:draft'''),{'company':company,'draft':draft_id}).scalar()
        if expected:
            from app.models.commercial import BillingDraft
            draft=db.query(BillingDraft).filter_by(company_id=company,id=draft_id).one()
            if content_digest(draft)!=expected:
                raise HTTPException(409,'cima_confirmed_draft_changed')
