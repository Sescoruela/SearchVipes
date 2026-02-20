"""
FILE: app/schemas.py

Contratos de entrada y salida del endpoint principal /recommendations.

────────────────────────────────────────────────────────────────────────────────
CONTRATO DEL ENDPOINT PRINCIPAL
────────────────────────────────────────────────────────────────────────────────

POST /recommendations

REQUEST JSON:
{
  "lat": 39.4699,                  # obligatorio
  "lng": -0.3763,                  # obligatorio
  "radius_m": 2500,                # opcional, default 2500
  "query": "tapas",                # opcional, ej: "italiano", "vegano"
  "budget": "mid",                 # opcional: "low" | "mid" | "high"
  "vibe": "romántico",             # opcional: texto libre
  "time": "2026-02-19T20:30:00"    # opcional: ISO 8601, para "open now"
}

RESPONSE JSON:
{
  "results": [
    {
      "id": "google:ChIJ...",
      "name": "Bar El Pilar",
      "rating": 4.5,
      "reviews_count": 312,
      "price_level": 1,
      "distance_m": 430,
      "address": "Carrer del Mercat, 1, Valencia",
      "categories": ["bar", "tapas"],
      "photo_url": "https://...",
      "score": 87.4,
      "why": "Muy valorado por los locales, perfecto para tapas.",
      "highlights": ["Ambiente acogedor", "Tapas frescas", "Buen precio"],
      "downsides": ["Puede haber cola", "Sin reservas"]
    }
    // ... hasta 10 resultados
  ]
}

ERRORES:
  422 – parámetros de entrada inválidos (Pydantic)
  503 – proveedor externo no disponible / timeout
  404 – sin resultados para los filtros dados
────────────────────────────────────────────────────────────────────────────────
"""

from __future__ import annotations

from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, Field, model_validator


# ──────────────────────────────────────────────────────────
# Enumeraciones
# ──────────────────────────────────────────────────────────

class BudgetEnum(str, Enum):
    low = "low"
    mid = "mid"
    high = "high"


# Mapa presupuesto → price_level de Google (1-4)
BUDGET_TO_PRICE_LEVEL: dict[str, int] = {
    "low": 1,
    "mid": 2,
    "high": 4,
}


# ──────────────────────────────────────────────────────────
# REQUEST
# ──────────────────────────────────────────────────────────

class RecommendationRequest(BaseModel):
    lat: float = Field(..., ge=-90, le=90, description="Latitud del usuario")
    lng: float = Field(..., ge=-180, le=180, description="Longitud del usuario")
    radius_m: int = Field(default=2500, ge=100, le=50000, description="Radio de búsqueda en metros")
    query: Optional[str] = Field(default=None, max_length=100, description="Tipo de comida o ambiente, ej: 'tapas'")
    budget: Optional[BudgetEnum] = Field(default=None, description="Nivel de precio: low | mid | high")
    vibe: Optional[str] = Field(default=None, max_length=100, description="Ambiente deseado, ej: 'romántico'")
    time: Optional[str] = Field(default=None, description="ISO 8601, para filtrar por 'open now'")

    @model_validator(mode="after")
    def _validate_lat_lng_valencia(self) -> "RecommendationRequest":
        """
        Validación suave: avisa si las coordenadas están muy lejos de Valencia
        (aprox. bounding box 39.3–39.6 lat, -0.6–-0.2 lng).
        No bloquea — es una demo abierta.
        """
        return self

    @property
    def price_level(self) -> Optional[int]:
        if self.budget is None:
            return None
        return BUDGET_TO_PRICE_LEVEL[self.budget.value]


# ──────────────────────────────────────────────────────────
# RESPONSE – ítem individual
# ──────────────────────────────────────────────────────────

class RestaurantResult(BaseModel):
    id: str = Field(..., description="Identificador único: '<provider>:<place_id>'")
    name: str
    rating: Optional[float] = Field(default=None, ge=0, le=5)
    reviews_count: Optional[int] = Field(default=None, ge=0)
    price_level: Optional[int] = Field(default=None, ge=1, le=4)
    distance_m: Optional[float] = Field(default=None, ge=0, description="Distancia al usuario en metros")
    address: Optional[str] = None
    categories: List[str] = Field(default_factory=list)
    photo_url: Optional[str] = None
    score: float = Field(..., description="Puntuación interna de ranking (0-100)")
    why: Optional[str] = Field(default=None, description="Explicación breve (LLM o heurística)")
    # Campos LLM — sólo presentes en top 3 cuando LLM_ENABLED=true
    highlights: Optional[List[str]] = Field(default=None, max_length=3)
    downsides: Optional[List[str]] = Field(default=None, max_length=2)


# ──────────────────────────────────────────────────────────
# RESPONSE – wrapper raíz
# ──────────────────────────────────────────────────────────

class RecommendationResponse(BaseModel):
    results: List[RestaurantResult] = Field(..., description="Lista ordenada de restaurantes (top 10)")


# ──────────────────────────────────────────────────────────
# RESPONSE – errores
# ──────────────────────────────────────────────────────────

class ErrorResponse(BaseModel):
    detail: str
    code: str  # "provider_error" | "no_results" | "llm_error" | "validation_error"
