import base64

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile

from app.core.auth import SecurityContext, role_guard, enforce_tenant_scope
from app.core.emitter_scope import authorize_emitter, emitter_from_xml
from app.core.upload_limits import read_upload
from app.core.config import settings
from app.schemas.billing import (
    BillingProviderProxyResponse,
    BillingProviderStatusResponse,
    RegistraEmisorRequest,
    TimbradoDemoRequest,
    TimbradoRequest,
)
from app.services import timbracfdi_client
from app.services.timbracfdi_client import TimbraCFDIConfigurationError

router = APIRouter(prefix="/v1/billing", tags=["billing-v1"])


@router.get(
    "/provider/status",
    response_model=BillingProviderStatusResponse,
    summary="Verificar conexión con proveedor de timbrado",
    description="Confirma si TimbraCFDI está configurado, muestra el entorno activo (`sandbox` o `production`) y, si `probe=true`, intenta una llamada real al proveedor activo.",
)
def get_billing_provider_status(
    probe: bool = Query(default=True, description="Si true, intenta una llamada real al sandbox del proveedor."),
    ctx: SecurityContext = Depends(role_guard("operator", "admin", "superadmin")),
):
    configured = timbracfdi_client.is_configured()
    token_present = bool(settings.timbracfdi_active_token)

    response = BillingProviderStatusResponse(
        environment=settings.timbracfdi_environment,
        configured=configured,
        base_url=settings.timbracfdi_active_base_url,
        token_present=token_present,
        sandbox_configured=settings.timbracfdi_sandbox_configured,
        production_configured=settings.timbracfdi_production_configured,
        ready_for_live=settings.timbracfdi_production_configured,
        demo_enabled=settings.TIMBRACFDI_DEMO_ENABLED,
        probe_attempted=probe and configured,
    )

    if not probe or not configured:
        return response

    try:
        result = timbracfdi_client.ping()
    except TimbraCFDIConfigurationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        response.reachable = False
        response.auth_accepted = False
        response.provider_response = {"error": str(exc)}
        return response

    response.reachable = True
    response.auth_accepted = result["status_code"] != 401
    response.remote_status_code = result["status_code"]
    response.provider_response = result["provider_response"]
    return response


@router.post(
    "/timbracfdi/timbra",
    response_model=BillingProviderProxyResponse,
    summary="Timbrar CFDI enviando XML en Base64",
    description="Usa este endpoint cuando ya tengas tu XML CFDI armado y solo quieras enviarlo al PAC de pruebas.",
)
def timbra_cfdi(
    body: TimbradoRequest,
    ctx: SecurityContext = Depends(role_guard("superadmin")),
    company_id: str | None = Query(default=None),
):
    authorize_emitter(ctx, emitter_from_xml(body.xml_base64), enforce_tenant_scope(ctx, company_id))
    try:
        result = timbracfdi_client.timbra_cfdi(body.xml_base64, body.id_comprobante)
    except TimbraCFDIConfigurationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"No fue posible conectar con TimbraCFDI: {exc}") from exc

    return BillingProviderProxyResponse(
        ok=result["ok"],
        remote_status_code=result["status_code"],
        provider_response=result["provider_response"],
    )


@router.post(
    "/timbracfdi/timbra-demo",
    response_model=BillingProviderProxyResponse,
    summary="Timbrado demo sandbox listo para Swagger",
    description="Genera internamente un CFDI demo válido para pruebas y lo timbra en TimbraCFDI. Úsalo en sandbox; cuando pases a productivo, puedes deshabilitarlo con `TIMBRACFDI_DEMO_ENABLED=0`.",
)
def timbra_demo_cfdi(
    body: TimbradoDemoRequest,
    ctx: SecurityContext = Depends(role_guard("operator", "admin", "superadmin")),
):
    try:
        result = timbracfdi_client.timbra_demo_cfdi(body.folio, body.id_comprobante)
    except TimbraCFDIConfigurationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"No fue posible ejecutar el demo de timbrado: {exc}") from exc

    return BillingProviderProxyResponse(
        ok=result["ok"],
        remote_status_code=result["status_code"],
        provider_response=result["provider_response"],
    )


@router.post(
    "/timbracfdi/registra-emisor-files",
    response_model=BillingProviderProxyResponse,
    summary="Registrar emisor subiendo .cer y .key desde Swagger",
    description="Sube el archivo `.cer`, el archivo `.key` y la contraseña. La API los convierte a Base64 y llama al PAC automáticamente. **Usa certificados CSD, no FIEL**.",
)
async def registra_emisor_files(
    rfc_emisor: str = Form(..., description="RFC del emisor a registrar en el PAC."),
    contrasena: str = Form(..., description="Contraseña de la llave privada (`.key`)."),
    cer_file: UploadFile = File(..., description="Archivo `.cer` del emisor."),
    key_file: UploadFile = File(..., description="Archivo `.key` del emisor."),
    ctx: SecurityContext = Depends(role_guard("admin", "superadmin")),
    company_id: str | None = Query(default=None),
):
    authorize_emitter(ctx, rfc_emisor, enforce_tenant_scope(ctx, company_id))
    cer_name = (cer_file.filename or "").lower()
    key_name = (key_file.filename or "").lower()
    if not cer_name.endswith(".cer"):
        raise HTTPException(status_code=400, detail="`cer_file` debe ser un archivo .cer")
    if not key_name.endswith(".key"):
        raise HTTPException(status_code=400, detail="`key_file` debe ser un archivo .key")

    cer_bytes = await read_upload(cer_file, settings.UPLOAD_MAX_CSD_BYTES)
    key_bytes = await read_upload(key_file, settings.UPLOAD_MAX_CSD_BYTES)
    if not cer_bytes or not key_bytes:
        raise HTTPException(status_code=400, detail="Los archivos `.cer` y `.key` no pueden venir vacíos.")

    try:
        result = timbracfdi_client.registra_emisor(
            rfc_emisor=rfc_emisor,
            base64_cer=base64.b64encode(cer_bytes).decode("ascii"),
            base64_key=base64.b64encode(key_bytes).decode("ascii"),
            contrasena=contrasena,
        )
    except TimbraCFDIConfigurationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"No fue posible registrar el emisor en TimbraCFDI: {exc}") from exc

    return BillingProviderProxyResponse(
        ok=result["ok"],
        remote_status_code=result["status_code"],
        provider_response=result["provider_response"],
    )


@router.post(
    "/timbracfdi/registra-emisor",
    response_model=BillingProviderProxyResponse,
    summary="Registrar emisor ante el PAC de pruebas",
    description="Registra o actualiza el emisor usando RFC, certificado `.cer`, llave `.key` y contraseña en Base64. **Usa certificados CSD, no FIEL**.",
)
def registra_emisor(
    body: RegistraEmisorRequest,
    ctx: SecurityContext = Depends(role_guard("admin", "superadmin")),
    company_id: str | None = Query(default=None),
):
    authorize_emitter(ctx, body.rfc_emisor, enforce_tenant_scope(ctx, company_id))
    try:
        certificates = [base64.b64decode(value, validate=True) for value in (body.base64_cer, body.base64_key)]
    except (ValueError, TypeError):
        raise HTTPException(422, "El certificado y la llave deben ser Base64 válido.") from None
    if any(len(value) > settings.UPLOAD_MAX_CSD_BYTES for value in certificates):
        raise HTTPException(413, "El certificado o la llave supera el tamaño permitido.")
    try:
        result = timbracfdi_client.registra_emisor(
            rfc_emisor=body.rfc_emisor,
            base64_cer=body.base64_cer,
            base64_key=body.base64_key,
            contrasena=body.contrasena,
        )
    except TimbraCFDIConfigurationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"No fue posible conectar con TimbraCFDI: {exc}") from exc

    return BillingProviderProxyResponse(
        ok=result["ok"],
        remote_status_code=result["status_code"],
        provider_response=result["provider_response"],
    )
