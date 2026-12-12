from typing import Any

from pydantic import BaseModel, Field


class BillingProviderStatusResponse(BaseModel):
    provider: str = "timbracfdi"
    environment: str = "sandbox"
    configured: bool
    base_url: str
    token_present: bool
    sandbox_configured: bool = False
    production_configured: bool = False
    ready_for_live: bool = False
    demo_enabled: bool = True
    probe_attempted: bool = False
    reachable: bool | None = None
    auth_accepted: bool | None = None
    remote_status_code: int | None = None
    provider_response: dict[str, Any] | list[Any] | str | None = None


class TimbradoRequest(BaseModel):
    xml_base64: str = Field(max_length=7 * 1024 * 1024, description="XML CFDI codificado en Base64")
    id_comprobante: str | None = Field(default=None, description="Id interno opcional para soporte")

    model_config = {
        "json_schema_extra": {
            "example": {
                "xml_base64": "PD94bWwgdmVyc2lvbj0iMS4wIiBlbmNvZGluZz0idXRmLTgiPz4uLi4=",
                "id_comprobante": "venta-001"
            }
        }
    }


class TimbradoDemoRequest(BaseModel):
    folio: str | None = Field(default=None, description="Folio opcional para el CFDI demo")
    id_comprobante: str | None = Field(default=None, description="Id interno opcional para soporte")

    model_config = {
        "json_schema_extra": {
            "example": {}
        }
    }


class RegistraEmisorRequest(BaseModel):
    rfc_emisor: str
    base64_cer: str = Field(max_length=2 * 1024 * 1024)
    base64_key: str = Field(max_length=2 * 1024 * 1024)
    contrasena: str

    model_config = {
        "json_schema_extra": {
            "example": {
                "rfc_emisor": "IIA040805DZ4",
                "base64_cer": "BASE64_DEL_CER",
                "base64_key": "BASE64_DEL_KEY",
                "contrasena": "12345678a"
            }
        }
    }


class BillingProviderProxyResponse(BaseModel):
    provider: str = "timbracfdi"
    ok: bool
    remote_status_code: int
    provider_response: dict[str, Any] | list[Any] | str | None = None
