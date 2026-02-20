"""
FILE: app/main.py

Punto de entrada de la aplicación FastAPI.
Define el endpoint principal POST /recommendations que orquesta todo el flujo:

  1. Valida la request (Pydantic → schemas.py)
  2. Construye SearchParams y obtiene el proveedor activo (providers.py)
  3. Llama al proveedor → items crudos
  4. Normaliza con formatter.py → RestaurantResult[]
  5. Calcula distancia + score + ordena top 10 (scoring.py)
  6. (Si LLM_ENABLED) Enriquece top 3 con explicaciones LLM (llm.py)
  7. Devuelve RecommendationResponse

Manejo de errores HTTP:
  503 → ProviderTimeoutError / ProviderRateLimitError / ProviderError
  404 → lista vacía después del scoring
  422 → validación Pydantic (automático por FastAPI)
"""

from __future__ import annotations

import logging

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.formatter import format_results
from app.llm import enrich_top3_with_llm
from app.providers import (
    ProviderError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    SearchParams,
    get_active_provider,
)
from app.schemas import (
    ErrorResponse,
    RecommendationRequest,
    RecommendationResponse,
)
from app.scoring import compute_scores_and_rank
from app.settings import settings

# ──────────────────────────────────────────────────────────
# Logging
# ──────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────
# App FastAPI
# ──────────────────────────────────────────────────────────
app = FastAPI(
    title="Recomendador de Restaurantes Valencia — MVP",
    description=(
        "API de recomendaciones de restaurantes en Valencia. "
        "Orquesta Google Places API, scoring propio y explicaciones LLM."
    ),
    version="0.1.0",
    docs_url="/docs",
    redoc_url="/redoc",
)

# CORS abierto para la demo (ajustar origins en producción)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


# ──────────────────────────────────────────────────────────
# Manejadores de error globales
# ──────────────────────────────────────────────────────────

@app.exception_handler(ProviderTimeoutError)
async def provider_timeout_handler(request: Request, exc: ProviderTimeoutError) -> JSONResponse:
    logger.error("ProviderTimeoutError: %s", exc)
    return JSONResponse(
        status_code=503,
        content=ErrorResponse(
            detail=str(exc),
            code="provider_timeout",
        ).model_dump(),
    )


@app.exception_handler(ProviderRateLimitError)
async def provider_rate_limit_handler(request: Request, exc: ProviderRateLimitError) -> JSONResponse:
    logger.error("ProviderRateLimitError: %s", exc)
    return JSONResponse(
        status_code=503,
        content=ErrorResponse(
            detail=str(exc),
            code="provider_rate_limit",
        ).model_dump(),
    )


@app.exception_handler(ProviderError)
async def provider_error_handler(request: Request, exc: ProviderError) -> JSONResponse:
    logger.error("ProviderError: %s", exc)
    return JSONResponse(
        status_code=503,
        content=ErrorResponse(
            detail=str(exc),
            code="provider_error",
        ).model_dump(),
    )


# ──────────────────────────────────────────────────────────
# Health check
# ──────────────────────────────────────────────────────────

@app.get("/health", tags=["utilidades"])
async def health_check() -> dict:
    return {
        "status": "ok",
        "provider": settings.PROVIDER,
        "llm_enabled": settings.LLM_ENABLED,
    }


# ──────────────────────────────────────────────────────────
# Endpoint principal
# ──────────────────────────────────────────────────────────

@app.post(
    "/recommendations",
    response_model=RecommendationResponse,
    responses={
        200: {"description": "Lista de restaurantes recomendados (top 10)"},
        404: {"model": ErrorResponse, "description": "Sin resultados para los filtros dados"},
        422: {"description": "Parámetros de entrada inválidos"},
        503: {"model": ErrorResponse, "description": "Proveedor externo no disponible"},
    },
    tags=["recomendaciones"],
    summary="Obtener recomendaciones de restaurantes",
)
async def get_recommendations(body: RecommendationRequest) -> RecommendationResponse:
    """
    Devuelve hasta 10 restaurantes ordenados por score.

    - **lat / lng**: posición del usuario (obligatorio).
    - **radius_m**: radio de búsqueda en metros (default 2500).
    - **query**: tipo de comida o cocina, ej. "tapas", "italiano".
    - **budget**: nivel de precio — low | mid | high.
    - **vibe**: ambiente deseado, texto libre — "romántico", "tranquilo"…
    - **time**: ISO 8601 — si se proporciona y el proveedor lo soporta,
      filtra por establecimientos abiertos en ese momento.
    """

    logger.info(
        "POST /recommendations | lat=%.4f lng=%.4f radius=%d query='%s' budget=%s vibe='%s'",
        body.lat,
        body.lng,
        body.radius_m,
        body.query or "",
        body.budget or "",
        body.vibe or "",
    )

    # 1. Construir parámetros normalizados para el proveedor
    open_now = bool(body.time)  # si se pasa time, pedimos "open now" como proxy
    search_params = SearchParams(
        lat=body.lat,
        lng=body.lng,
        radius_m=body.radius_m,
        query=body.query,
        price_level=body.price_level,
        vibe=body.vibe,
        open_now=open_now,
    )

    # 2. Obtener proveedor activo y buscar (puede lanzar ProviderError*)
    provider = get_active_provider()
    raw_items = await provider.search_restaurants(search_params)

    logger.info("Proveedor devolvió %d items crudos", len(raw_items))

    # 3. Normalizar
    normalized = format_results(raw_items, provider=settings.PROVIDER)

    # 4. Scoring + ranking → top 10
    ranked = compute_scores_and_rank(
        results=normalized,
        user_lat=body.lat,
        user_lng=body.lng,
        query=body.query,
        top_n=settings.MAX_RESULTS,
    )

    # 5. Sin resultados → 404
    if not ranked:
        raise HTTPException(
            status_code=404,
            detail=ErrorResponse(
                detail="No se encontraron restaurantes para los filtros indicados.",
                code="no_results",
            ).model_dump(),
        )

    # 6. Enriquecer top 3 con LLM (degradación elegante si falla)
    ranked = await enrich_top3_with_llm(ranked)

    logger.info("Devolviendo %d resultados", len(ranked))
    return RecommendationResponse(results=ranked)
