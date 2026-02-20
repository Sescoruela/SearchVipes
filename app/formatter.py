"""
FILE: app/formatter.py

Normaliza la respuesta cruda de cualquier proveedor al formato interno
`RestaurantResult` (definido en schemas.py).

Separación de responsabilidades:
  - providers.py  → devuelve items crudos (dict de la API)
  - formatter.py  → transforma crudo → RestaurantResult sin score
  - scoring.py    → calcula y ordena por score

Cada proveedor tiene su propia función `_format_<proveedor>`, de modo que
añadir SerpApi sólo requiere agregar `_format_serpapi` y registrarla en
FORMATTER_MAP.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from app.schemas import RestaurantResult
from app.settings import settings

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────
# Helpers internos
# ──────────────────────────────────────────────────────────

def _safe_float(value: Any, default: Optional[float] = None) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _safe_int(value: Any, default: Optional[int] = None) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _google_price_level(raw: Optional[str]) -> Optional[int]:
    """
    Convierte el enum de precio de Google Places (New) a entero 1-4.
    Valores posibles: PRICE_LEVEL_INEXPENSIVE(1), MODERATE(2),
                      EXPENSIVE(3), VERY_EXPENSIVE(4).
    """
    mapping = {
        "PRICE_LEVEL_FREE": 0,
        "PRICE_LEVEL_INEXPENSIVE": 1,
        "PRICE_LEVEL_MODERATE": 2,
        "PRICE_LEVEL_EXPENSIVE": 3,
        "PRICE_LEVEL_VERY_EXPENSIVE": 4,
    }
    return mapping.get(raw or "") if raw else None


def _google_photo_url(photos: List[Dict[str, Any]]) -> Optional[str]:
    """Extrae la URL de la primera foto disponible usando la API de fotos de Google."""
    if not photos:
        return None
    # Formato Google Places API (New): referencia de recurso
    name = photos[0].get("name", "")
    if not name:
        return None
    api_key = settings.GOOGLE_PLACES_API_KEY
    # Endpoint público de foto
    return (
        f"https://places.googleapis.com/v1/{name}/media"
        f"?maxWidthPx=400&key={api_key}"
    )


# ──────────────────────────────────────────────────────────
# Formateador Google Places (New)
# ──────────────────────────────────────────────────────────

def _format_google(raw: Dict[str, Any]) -> Optional[RestaurantResult]:
    """
    Convierte un lugar crudo de Google Places API (New) a RestaurantResult.
    Devuelve None si el item no tiene los campos mínimos.
    """
    place_id: str = raw.get("id", "")
    if not place_id:
        logger.debug("Item sin place_id — descartado")
        return None

    display_name: str = (raw.get("displayName") or {}).get("text", "")
    if not display_name:
        return None

    # Coordenadas del lugar (para calcular distancia en scoring.py)
    location = raw.get("location", {})
    place_lat = _safe_float(location.get("latitude"))
    place_lng = _safe_float(location.get("longitude"))

    # Categorías/tipos — filtramos los muy genéricos de Google
    _skip_types = {
        "establishment", "point_of_interest", "food",
        "geocode", "premise", "locality", "political",
    }
    categories = [
        t.replace("_", " ") for t in raw.get("types", [])
        if t not in _skip_types
    ]

    # Texto "why" heurístico (editorial summary o vacío — LLM lo sobrescribe)
    why_text: Optional[str] = None
    editorial = raw.get("editorialSummary") or {}
    if editorial.get("text"):
        why_text = editorial["text"]

    result = RestaurantResult(
        id=f"google:{place_id}",
        name=display_name,
        rating=_safe_float(raw.get("rating")),
        reviews_count=_safe_int(raw.get("userRatingCount")),
        price_level=_google_price_level(raw.get("priceLevel")),
        distance_m=None,                 # se calculará en scoring.py
        address=raw.get("formattedAddress"),
        categories=categories,
        photo_url=_google_photo_url(raw.get("photos", [])),
        score=0.0,                        # se calculará en scoring.py
        why=why_text,
        highlights=None,
        downsides=None,
    )

    # Adjuntamos coordenadas del lugar como atributos extra (no en schema)
    # para que scoring.py pueda calcular la distancia sin re-llamar a la API.
    result.__dict__["_lat"] = place_lat
    result.__dict__["_lng"] = place_lng
    # También guardamos reseñas crudas para el LLM
    result.__dict__["_raw_reviews"] = _extract_google_reviews(raw)

    return result


def _extract_google_reviews(raw: Dict[str, Any]) -> List[str]:
    """Extrae hasta 10 textos de reseñas del lugar (para el contexto LLM)."""
    reviews = raw.get("reviews") or []
    texts: List[str] = []
    for review in reviews[:10]:
        text = (review.get("text") or {}).get("text", "").strip()
        if text:
            texts.append(text)
    return texts


# ──────────────────────────────────────────────────────────
# Registro de formateadores por proveedor
# ──────────────────────────────────────────────────────────

FORMATTER_MAP = {
    "google": _format_google,
    # "serpapi": _format_serpapi,
}


# ──────────────────────────────────────────────────────────
# Función pública
# ──────────────────────────────────────────────────────────

def format_results(
    raw_items: List[Dict[str, Any]],
    provider: str = "google",
) -> List[RestaurantResult]:
    """
    Normaliza una lista de items crudos al formato interno.

    Args:
        raw_items:  Lista de dicts devuelta por el proveedor.
        provider:   Nombre del proveedor ("google", "serpapi"…).

    Returns:
        Lista de RestaurantResult, sin score (se asigna en scoring.py).
        Los items que no se puedan normalizar se descartan silenciosamente.
    """
    formatter_fn = FORMATTER_MAP.get(provider)
    if formatter_fn is None:
        logger.error("No hay formateador para el proveedor '%s'", provider)
        return []

    results: List[RestaurantResult] = []
    for raw in raw_items:
        try:
            item = formatter_fn(raw)
            if item is not None:
                results.append(item)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Error formateando item — descartado: %s", exc)

    logger.info("formatter → %d/%d items normalizados", len(results), len(raw_items))
    return results
