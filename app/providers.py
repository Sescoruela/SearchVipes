"""
FILE: app/providers.py

Define el protocolo (interfaz) de proveedor de datos y la implementación
concreta para Google Places API (New).

Desacoplamiento:
  - Cualquier proveedor nuevo implementa `RestaurantProvider` y se registra
    en el diccionario PROVIDERS al final del archivo.
  - main.py obtiene el proveedor activo con `get_active_provider()`.

Manejo de errores:
  - Timeout         → lanza ProviderTimeoutError
  - Rate limit (429)→ lanza ProviderRateLimitError
  - Sin resultados  → devuelve lista vacía
  - Otros HTTP      → lanza ProviderError genérico
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional

import httpx

from app.settings import settings

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────
# Excepciones propias
# ──────────────────────────────────────────────────────────

class ProviderError(Exception):
    """Error genérico del proveedor externo."""


class ProviderTimeoutError(ProviderError):
    """El proveedor no respondió a tiempo."""


class ProviderRateLimitError(ProviderError):
    """Se superó el límite de peticiones del proveedor."""


# ──────────────────────────────────────────────────────────
# Parámetros de búsqueda normalizados
# ──────────────────────────────────────────────────────────

class SearchParams:
    """Contenedor de parámetros de búsqueda, independiente del proveedor."""

    def __init__(
        self,
        lat: float,
        lng: float,
        radius_m: int = 2500,
        query: Optional[str] = None,
        price_level: Optional[int] = None,
        vibe: Optional[str] = None,
        open_now: bool = False,
    ) -> None:
        self.lat = lat
        self.lng = lng
        self.radius_m = radius_m
        self.query = query
        self.price_level = price_level
        self.vibe = vibe
        self.open_now = open_now


# ──────────────────────────────────────────────────────────
# Interfaz / Protocolo abstracto
# ──────────────────────────────────────────────────────────

class RestaurantProvider(ABC):
    """Interfaz que todos los proveedores deben implementar."""

    @abstractmethod
    async def search_restaurants(self, params: SearchParams) -> List[Dict[str, Any]]:
        """
        Realiza la búsqueda y devuelve una lista de items **crudos** (dict),
        tal como los devuelve la API.  La normalización ocurre en formatter.py.
        """
        ...


# ──────────────────────────────────────────────────────────
# Implementación: Google Places API (Text Search / Nearby)
# ──────────────────────────────────────────────────────────

class GooglePlacesProvider(RestaurantProvider):
    """
    Proveedor basado en la Google Places API (New) — endpoint Nearby Search.
    Docs: https://developers.google.com/maps/documentation/places/web-service/nearby-search
    """

    BASE_URL = "https://places.googleapis.com/v1/places:searchNearby"

    # Campos que pedimos a la API (field mask) — controlamos coste de la llamada
    FIELD_MASK = (
        "places.id,"
        "places.displayName,"
        "places.rating,"
        "places.userRatingCount,"
        "places.priceLevel,"
        "places.formattedAddress,"
        "places.types,"
        "places.photos,"
        "places.location,"
        "places.regularOpeningHours,"
        "places.editorialSummary,"
        "places.reviews"
    )

    def __init__(self) -> None:
        self._api_key = settings.GOOGLE_PLACES_API_KEY
        self._timeout = settings.HTTP_TIMEOUT_SECONDS

    def _build_body(self, params: SearchParams) -> Dict[str, Any]:
        """Construye el cuerpo JSON de la petición a Google Places (New)."""

        # Texto de búsqueda: combina query + vibe para mejor relevancia
        included_types = ["restaurant"]
        text_query_parts: List[str] = []
        if params.query:
            text_query_parts.append(params.query)
        if params.vibe:
            text_query_parts.append(params.vibe)

        body: Dict[str, Any] = {
            "locationRestriction": {
                "circle": {
                    "center": {
                        "latitude": params.lat,
                        "longitude": params.lng,
                    },
                    "radius": float(params.radius_m),
                }
            },
            "includedTypes": included_types,
            "maxResultCount": 20,  # pedimos más para luego filtrar/rankear
            "rankPreference": "DISTANCE",
            "languageCode": "es",
        }

        # Filtro de precio si se especificó
        if params.price_level is not None:
            body["priceLevels"] = [self._map_price_level(params.price_level)]

        # Filtro "open now"
        if params.open_now:
            body["openNow"] = True

        return body

    @staticmethod
    def _map_price_level(level: int) -> str:
        """Convierte price_level numérico (1-4) al enum de Google."""
        mapping = {
            1: "PRICE_LEVEL_INEXPENSIVE",
            2: "PRICE_LEVEL_MODERATE",
            3: "PRICE_LEVEL_EXPENSIVE",
            4: "PRICE_LEVEL_VERY_EXPENSIVE",
        }
        return mapping.get(level, "PRICE_LEVEL_MODERATE")

    async def search_restaurants(self, params: SearchParams) -> List[Dict[str, Any]]:
        headers = {
            "Content-Type": "application/json",
            "X-Goog-Api-Key": self._api_key,
            "X-Goog-FieldMask": self.FIELD_MASK,
        }
        body = self._build_body(params)

        logger.debug("GooglePlacesProvider → body: %s", body)

        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(
                    self.BASE_URL,
                    json=body,
                    headers=headers,
                )
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError(
                f"Google Places no respondió en {self._timeout}s"
            ) from exc
        except httpx.RequestError as exc:
            raise ProviderError(f"Error de red al llamar a Google Places: {exc}") from exc

        if response.status_code == 429:
            raise ProviderRateLimitError("Rate limit superado en Google Places API")

        if response.status_code != 200:
            raise ProviderError(
                f"Google Places devolvió {response.status_code}: {response.text[:200]}"
            )

        data = response.json()
        places: List[Dict[str, Any]] = data.get("places", [])

        # Filtramos por query en tipos si se especificó (filtro secundario ligero)
        if params.query:
            keyword = params.query.lower()
            filtered = [
                p for p in places
                if keyword in " ".join(p.get("types", [])).lower()
                or keyword in (p.get("displayName", {}).get("text", "") or "").lower()
            ]
            # Si el filtro deja muy pocos, devolvemos todos igualmente
            places = filtered if len(filtered) >= 3 else places

        logger.info("GooglePlacesProvider → %d lugares encontrados", len(places))
        return places


# ──────────────────────────────────────────────────────────
# Registro de proveedores disponibles
# ──────────────────────────────────────────────────────────

PROVIDERS: Dict[str, type[RestaurantProvider]] = {
    "google": GooglePlacesProvider,
    # "serpapi": SerpApiProvider,  # se añadiría aquí
}


def get_active_provider() -> RestaurantProvider:
    """
    Devuelve una instancia del proveedor activo según settings.PROVIDER.
    Lanza ValueError si el proveedor configurado no existe.
    """
    key = settings.PROVIDER.lower()
    cls = PROVIDERS.get(key)
    if cls is None:
        raise ValueError(
            f"Proveedor '{key}' no está registrado. "
            f"Opciones disponibles: {list(PROVIDERS.keys())}"
        )
    return cls()
