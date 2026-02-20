"""
FILE: app/scoring.py

Calcula la distancia (Haversine) y el score de ranking para cada
RestaurantResult, y devuelve la lista ordenada (top N).

Fórmula del score (0-100):
  score = w_rating    * rating_norm          (0-5 → 0-1, peso 0.45)
        + w_reviews   * log_reviews_norm     (log10, peso 0.20)
        + w_distance  * distance_penalty     (inverso normalizado, peso 0.25)
        + w_query     * category_match       (0 o 1, peso 0.10)

  Todos los componentes se escalan a [0, 1] antes de ponderar.
  El score final se multiplica por 100 y se redondea a 1 decimal.
"""

from __future__ import annotations

import math
import logging
from typing import List, Optional

from app.schemas import RestaurantResult

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────
# Constantes de ponderación
# ──────────────────────────────────────────────────────────

W_RATING: float = 0.45
W_REVIEWS: float = 0.20
W_DISTANCE: float = 0.25
W_QUERY: float = 0.10

# Número de reseñas que representa "muchas" (para normalizar el log)
MAX_LOG_REVIEWS: float = math.log10(5000)

# Distancia máxima que penaliza completamente (en metros)
MAX_DISTANCE_M: float = 5000.0


# ──────────────────────────────────────────────────────────
# Haversine
# ──────────────────────────────────────────────────────────

def haversine(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """
    Calcula la distancia en metros entre dos puntos geográficos
    usando la fórmula de Haversine.

    Args:
        lat1, lng1: Coordenadas del punto de referencia (usuario).
        lat2, lng2: Coordenadas del restaurante.

    Returns:
        Distancia en metros (float).
    """
    R = 6_371_000  # Radio de la Tierra en metros

    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)

    a = (
        math.sin(dphi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    )
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))

    return R * c


# ──────────────────────────────────────────────────────────
# Componentes del score
# ──────────────────────────────────────────────────────────

def _rating_component(rating: Optional[float]) -> float:
    """Normaliza rating (0-5) a [0, 1]. Sin rating → 0.5 (neutro)."""
    if rating is None:
        return 0.5
    return max(0.0, min(rating / 5.0, 1.0))


def _reviews_component(reviews: Optional[int]) -> float:
    """
    Normaliza el logaritmo de reseñas a [0, 1].
    Un restaurante con 5 000 reseñas → 1.0.
    Sin reseñas → 0.0.
    """
    if not reviews or reviews <= 0:
        return 0.0
    log_val = math.log10(max(reviews, 1))
    return min(log_val / MAX_LOG_REVIEWS, 1.0)


def _distance_component(distance_m: Optional[float]) -> float:
    """
    Penaliza por distancia: a 0 m → 1.0 (máximo); a MAX_DISTANCE_M → 0.0.
    Sin distancia conocida → 0.5 (neutro).
    """
    if distance_m is None:
        return 0.5
    penalty = max(0.0, 1.0 - distance_m / MAX_DISTANCE_M)
    return penalty


def _query_match_component(categories: List[str], query: Optional[str]) -> float:
    """
    Devuelve 1.0 si el query (texto libre) aparece en alguna categoría
    o en el nombre del resultado; 0.0 si no hay coincidencia o no hay query.
    """
    if not query:
        return 0.5  # neutro: no penaliza ni beneficia
    keyword = query.strip().lower()
    for cat in categories:
        if keyword in cat.lower():
            return 1.0
    return 0.0


# ──────────────────────────────────────────────────────────
# Función principal
# ──────────────────────────────────────────────────────────

def compute_scores_and_rank(
    results: List[RestaurantResult],
    user_lat: float,
    user_lng: float,
    query: Optional[str] = None,
    top_n: int = 10,
) -> List[RestaurantResult]:
    """
    Para cada RestaurantResult:
      1. Calcula distance_m con Haversine (si tenemos coordenadas del lugar).
      2. Calcula el score compuesto.
      3. Ordena por score descendente.
      4. Devuelve los top_n primeros.

    Args:
        results:   Lista de RestaurantResult normalizados (score=0.0).
        user_lat:  Latitud del usuario.
        user_lng:  Longitud del usuario.
        query:     Texto del filtro de búsqueda (puede ser None).
        top_n:     Número máximo de resultados a devolver.

    Returns:
        Lista ordenada por score desc, truncada a top_n.
    """
    for item in results:
        # 1. Calcular distancia
        place_lat: Optional[float] = item.__dict__.get("_lat")
        place_lng: Optional[float] = item.__dict__.get("_lng")

        if place_lat is not None and place_lng is not None:
            item.distance_m = round(
                haversine(user_lat, user_lng, place_lat, place_lng), 1
            )
        else:
            item.distance_m = None

        # 2. Calcular componentes
        c_rating = _rating_component(item.rating)
        c_reviews = _reviews_component(item.reviews_count)
        c_distance = _distance_component(item.distance_m)
        c_query = _query_match_component(item.categories, query)

        # 3. Score ponderado → escala 0-100
        raw_score = (
            W_RATING * c_rating
            + W_REVIEWS * c_reviews
            + W_DISTANCE * c_distance
            + W_QUERY * c_query
        )
        item.score = round(raw_score * 100, 1)

        logger.debug(
            "%s → rating=%.2f reviews=%.2f dist=%.2f query=%.2f → score=%.1f",
            item.name,
            c_rating,
            c_reviews,
            c_distance,
            c_query,
            item.score,
        )

    # 4. Ordenar y truncar
    ranked = sorted(results, key=lambda r: r.score, reverse=True)
    return ranked[:top_n]
