"""Authorize an emitter against server-owned policy before calling the PAC."""
import base64
from lxml import etree
from fastapi import HTTPException

from app.core.config import settings
from app.core.fiscal_sandbox import ppd_transport_is_sandbox


def authorize_emitter(ctx, emitter_rfc, company_id=None):
    company = company_id or ctx.tenant_id
    if company != ctx.tenant_id and ctx.role != "superadmin":
        raise HTTPException(403, "La empresa está fuera de tu alcance fiscal.")
    # Preserve isolated offline/sandbox flows. A mislabeled production transport
    # never gains this exception.
    if ppd_transport_is_sandbox():
        return
    allowed = {r.strip().upper() for r in settings.FISCAL_EMITTER_AUTHORIZATIONS.get(company, [])}
    # Reuse the existing server-configured company/emitter pair for the current
    # Cotiza/CIMA integration; no historical draft is treated as authorization.
    if company == settings.CIMA_DELIVERY_COMPANY_ID and settings.CIMA_DELIVERY_EMITTER_RFC:
        allowed.add(settings.CIMA_DELIVERY_EMITTER_RFC.strip().upper())
    if not emitter_rfc or emitter_rfc.strip().upper() not in allowed:
        raise HTTPException(403, "El RFC emisor no está autorizado para esta empresa.")


def emitter_from_xml(encoded):
    try:
        raw = base64.b64decode(encoded, validate=True)
        if len(raw) > 5 * 1024 * 1024:
            raise HTTPException(413, "El XML supera el tamaño permitido.")
        root = etree.fromstring(raw, etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False))
        if root.tag != "{http://www.sat.gob.mx/cfd/4}Comprobante" or root.getroottree().docinfo.doctype:
            raise ValueError()
        emitters = root.findall("{http://www.sat.gob.mx/cfd/4}Emisor")
        if len(emitters) != 1 or not emitters[0].get("Rfc"):
            raise ValueError()
        return emitters[0].get("Rfc")
    except (ValueError, TypeError, etree.XMLSyntaxError):
        raise HTTPException(422, "Se requiere un XML CFDI 4.0 válido con un solo emisor.") from None
