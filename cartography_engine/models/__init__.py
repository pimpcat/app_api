"""Modelos Pydantic de request/response del Cartography Engine."""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class GenerateMapRequest(BaseModel):
    template_id: str = Field(..., min_length=1, description="ID de plantilla JSON")
    params: dict[str, Any] = Field(default_factory=dict)
    paper: Optional[
        Literal[
            "letter",
            "a4",
            "plotter_90x60",
            "plotter_90x70",
            "plotter_90x120",
            "dcarta_42x28",
        ]
    ] = Field(
        default=None, description="Si se omite, usa layout de plantilla / preset"
    )
    orientation: Optional[Literal["portrait", "landscape"]] = Field(
        default=None, description="Si se omite, usa layout de plantilla / preset"
    )
    format: Literal["pdf", "svg", "geopdf"] = "pdf"


class HealthResponse(BaseModel):
    engine: str
    version: str
    enabled: bool
    status: str = "available"
    schema_version: Optional[str] = None
    contracts_version: Optional[str] = None
    datasource_registry_version: Optional[str] = None
    registry_phase: Optional[str] = None
    official_products: list[dict[str, Any]] = Field(default_factory=list)
    contracts: Optional[dict[str, Any]] = None
    metrics: Optional[dict[str, Any]] = None
    datasources: Optional[dict[str, Any]] = None
    templates: list[str] = Field(default_factory=list)
    templates_count: int = 0
    logos_count: int = 0
    branding_updated_at: Optional[str] = None
    formats: list[str] = Field(default_factory=list)
    capabilities: list[str] = Field(default_factory=list)
    cartography_db: Optional[dict[str, Any]] = None


class QgisSymbolRequest(BaseModel):
    xml: str = Field(..., min_length=1, description="Fragmento XML de símbolo QGIS")


class ProductDraftBody(BaseModel):
    template: dict[str, Any] = Field(..., description="JSON de plantilla (Schema v1)")
    template_id: Optional[str] = Field(
        default=None, description="Variante (p.ej. plano_localidad_urbana)"
    )
    comment: Optional[str] = Field(default=None, max_length=500)


class ProductValidateBody(BaseModel):
    template: Optional[dict[str, Any]] = Field(
        default=None, description="Si omite, valida el draft guardado o active"
    )
    template_id: Optional[str] = None


class ProductPreviewBody(BaseModel):
    template_id: Optional[str] = None
    params: dict[str, Any] = Field(default_factory=dict)
    format: Literal["pdf", "svg", "geopdf"] = "pdf"
    paper: Optional[str] = None
    orientation: Optional[Literal["portrait", "landscape"]] = None
    # Si se envía template, previewa ese JSON sin guardar draft
    template: Optional[dict[str, Any]] = None


class ProductPublishBody(BaseModel):
    template_id: Optional[str] = None
    comment: Optional[str] = Field(default=None, max_length=500)


class ProductRestoreBody(BaseModel):
    template_id: Optional[str] = None
    comment: Optional[str] = Field(default=None, max_length=500)
    as_draft: bool = Field(
        default=False,
        description="Si true, restore solo a draft (no publica)",
    )


class ProductRestoreFactoryBody(BaseModel):
    template_id: Optional[str] = None
    comment: Optional[str] = Field(default=None, max_length=500)
    as_draft: bool = Field(
        default=True,
        description="Por defecto solo draft; false publica el canónico como active",
    )


class CustomCloneBody(BaseModel):
    template_id: Optional[str] = None
    name: Optional[str] = Field(default=None, max_length=200)
    custom_id: Optional[str] = Field(
        default=None,
        max_length=64,
        description="Opcional; debe empezar por custom_",
    )


class CustomDraftBody(BaseModel):
    template: dict[str, Any] = Field(..., description="JSON plantilla custom")
    comment: Optional[str] = Field(default=None, max_length=500)


class CustomPreviewBody(BaseModel):
    params: dict[str, Any] = Field(default_factory=dict)
    format: Literal["pdf", "svg", "geopdf"] = "pdf"
    paper: Optional[str] = None
    orientation: Optional[Literal["portrait", "landscape"]] = None
    prefer_draft: bool = Field(
        default=True, description="True = draft si existe; False = active custom"
    )
    template: Optional[dict[str, Any]] = None


class CustomPublishBody(BaseModel):
    comment: Optional[str] = Field(default=None, max_length=500)


class InstanceOverrideBody(BaseModel):
    label: Optional[str] = Field(default=None, max_length=120)
    disabled_sources: list[str] = Field(default_factory=list)
    table_aliases: dict[str, str] = Field(default_factory=dict)


class DatasourceRegisterBody(BaseModel):
    source_id: str = Field(..., min_length=3, max_length=80, description="aux.ayuntamientos")
    label: Optional[str] = Field(default=None, max_length=200)
    backend: Optional[str] = Field(default=None, max_length=40)
    geom_kind: Optional[str] = Field(default="auto", max_length=20)
    notes: Optional[str] = Field(default=None, max_length=500)
    enabled: bool = True
    verify: bool = Field(
        default=False,
        description="Si true, comprueba que la tabla exista en BD cartography",
    )


class DatasourceUpdateBody(BaseModel):
    label: Optional[str] = Field(default=None, max_length=200)
    enabled: Optional[bool] = None
    geom_kind: Optional[str] = Field(default=None, max_length=20)
    notes: Optional[str] = Field(default=None, max_length=500)


class CartographyError(Exception):
    """Error de dominio del engine (mapeable a HTTP)."""

    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
